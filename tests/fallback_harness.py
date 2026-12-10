"""Harness for the `run_council_with_fallback` characterisation tests (#720).

The orchestrator is driven through its public signature. Model calls are faked
at the one function every gateway helper funnels into
(`llm_council.openrouter.query_model_with_status`), far below the orchestrator,
so the tests keep reaching the code however the orchestrator is later broken
up. Nothing in `llm_council.council` is patched.

`run_scenario` returns a transcript: the result plus every side effect an
observer outside the function can see, in order.
"""

import asyncio
import itertools
import json
import random
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import httpx
import pytest

from llm_council import bias_persistence, gateway_adapter, layer_contracts, openrouter, telemetry
from llm_council.observability import external_spend, metrics_adapter
from llm_council.chairman import current_tier
from llm_council.performance import integration as performance_integration
from llm_council.webhooks.dispatcher import WebhookDispatcher
from llm_council.webhooks.event_bridge import EventBridge
from llm_council.webhooks.types import WebhookConfig, WebhookDeliveryResult

MODELS = ["test/alpha", "test/beta", "test/gamma"]

#: How long a scripted "hang" waits to be cancelled before failing the scenario.
HANG_LIMIT = 5.0

#: The configured council and chairman while a scenario runs. Pinned so the
#: recorded transcripts do not change when the packaged model pools are refreshed.
CONFIGURED_MODELS = ["cfg/one", "cfg/two", "cfg/three", "cfg/four"]
CONFIGURED_CHAIRMAN = "cfg/chair"


@pytest.fixture
def pinned_config(tmp_path):
    """Pin council config through the environment, and write files under tmp_path."""
    from llm_council import council_config
    from llm_council.unified_config import reload_config

    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(tmp_path)  # no ./llm_council.yaml, and every relative write lands here
        mp.setenv("LLM_COUNCIL_CONFIG", str(tmp_path / "absent.yaml"))
        mp.setenv("HOME", str(tmp_path))  # no ~/.config/llm-council/llm_council.yaml
        mp.setenv("LLM_COUNCIL_MODELS", ",".join(CONFIGURED_MODELS))
        mp.setenv("LLM_COUNCIL_CHAIRMAN", CONFIGURED_CHAIRMAN)
        # The external-spend span copies this from the caller's environment.
        mp.delenv(external_spend._SESSION_VAR, raising=False)
        reload_config()
        assert council_config._get_council_models() == CONFIGURED_MODELS
        assert council_config._get_chairman_model() == CONFIGURED_CHAIRMAN
        yield tmp_path
    reload_config()


OK_USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.002}

#: prompt opening -> stage, checked in order against the text of a call
_STAGE_MARKERS = (
    ("You are evaluating different responses", "stage2"),
    ("You are the Chairman", "stage3"),  # synthesis, binary and tie-breaker prompts
    ("You are synthesizing multiple AI responses", "quick_synthesis"),
)


def _stage_of(messages: List[Dict[str, Any]]) -> str:
    text = "\n".join(str(m.get("content", "")) for m in messages)
    for marker, stage in _STAGE_MARKERS:
        if marker in text:
            return stage
    return "stage1"


def _labels(n: int) -> List[str]:
    return [f"Response {chr(65 + i)}" for i in range(n)]


def _ranking(order: List[str], scores: Optional[Dict[str, int]] = None) -> str:
    if scores is not None:
        block = json.dumps({"ranking": order, "scores": scores})
        return f"All responses considered.\n\n```json\n{block}\n```"
    lines = "\n".join(f"{i + 1}. {label}" for i, label in enumerate(order))
    return f"All responses considered.\n\nFINAL RANKING:\n{lines}"


def _review(mode: str, reviewer: int, n: int) -> str:
    """What reviewer number `reviewer` says about `n` answers, per mode."""
    labels = _labels(n)
    if mode == "rotate":  # every reviewer prefers a different answer
        k = reviewer % n if n else 0
        return _ranking(labels[k:] + labels[:k])
    if mode == "tie" and n >= 2:  # reviewers split evenly between A and B
        order = labels if reviewer % 2 == 0 else [labels[1], labels[0]] + labels[2:]
        return _ranking(order)
    if mode == "scored_outlier":  # all agree on order; reviewer 0 scores far lower
        value = 2 if reviewer == 0 else 9
        return _ranking(labels, {label: max(value - i, 1) for i, label in enumerate(labels)})
    return _ranking(labels)  # "agree"


#: models answer in this order; one not listed (the triage wildcard) answers last
_ANSWER_ORDER = MODELS + CONFIGURED_MODELS + ["tier/one", "tier/two", CONFIGURED_CHAIRMAN]


def _answer_slot(model: str) -> int:
    return _ANSWER_ORDER.index(model) if model in _ANSWER_ORDER else len(_ANSWER_ORDER)


class FakeGateway:
    """Stands in for the provider. Behaviour per (stage, model) is scripted."""

    def __init__(self, script: Optional[Callable[[str, str], Any]] = None, reviews: str = "agree"):
        self.calls: List[Dict[str, Any]] = []
        self.script = script
        self.reviews = reviews
        self.never = asyncio.Event()  # never set: a call that waits on it hangs
        self.timeline: List[Any] = []  # replaced by the scenario's shared timeline
        self.stage1_ok = 0

    async def __call__(self, model, messages, timeout=120.0, disable_tools=False, *args, **kwargs):
        stage = _stage_of(messages)
        self.timeline.append(["model_call", stage])
        self.calls.append(
            {"stage": stage, "model": model, "timeout": timeout, "disable_tools": disable_tools}
        )
        # Each model answers after its own fixed delay, so answers arrive in a
        # known order. Without this, calls that finish in the same loop tick are
        # started and collected in an arbitrary order (`asyncio.as_completed`
        # iterates a set), and that order decides which model is "Response A".
        await asyncio.sleep(0.004 * _answer_slot(model))
        action = self.script(stage, model) if self.script else None
        if action == "hang":
            # Waits to be cancelled by the orchestrator's deadline. Bounded: if
            # nothing cancels it (a deadline swallowed on the way, as in #779),
            # the scenario fails within seconds; it must never stall the run.
            try:
                await asyncio.wait_for(self.never.wait(), timeout=HANG_LIMIT)
            except asyncio.TimeoutError:
                raise AssertionError(f"{stage} call to {model} was never cancelled") from None
        if isinstance(action, tuple) and action[0] == "slow":
            await asyncio.sleep(action[1])  # answers normally, late
            action = None
        if action == "raise":
            raise RuntimeError(f"boom in {stage}")
        if isinstance(action, dict):
            return action
        if stage == "stage2":
            # Each reviewer ranks every stage-1 answer. Reviewers are numbered by
            # their place in the configured council, so the result is stable.
            reviewer = (
                CONFIGURED_MODELS.index(model)
                if model in CONFIGURED_MODELS
                else sum(map(ord, model))
            )
            content = _review(self.reviews, reviewer, self.stage1_ok)
        elif stage == "stage3":
            content = "The synthesis."
        elif stage == "quick_synthesis":
            content = "The quick synthesis."
        else:
            self.stage1_ok += 1
            content = f"Answer from {model}."
        return {"status": "ok", "content": content, "latency_ms": 7, "usage": dict(OK_USAGE)}


def failed(status: str = "error") -> Dict[str, Any]:
    return {"status": status, "latency_ms": 3, "error": f"{status} from provider"}


class RecordingTelemetry:
    def __init__(self, timeline: List[Any]):
        self.events: List[Dict[str, Any]] = []
        self._timeline = timeline

    def is_enabled(self) -> bool:
        return True

    async def send_event(self, event: Dict[str, Any]) -> None:
        self._timeline.append(["telemetry", event.get("type")])
        self.events.append(event)


def _noting(log: List[str], timeline: List[Any], name: str, cls):
    """Wrap `cls.<name>` so each call is noted, then runs as before."""
    original = getattr(cls, name)

    async def wrapper(self, *args, **kwargs):
        log.append(name)
        timeline.append(["bridge", name])
        return await original(self, *args, **kwargs)

    return wrapper


class _MetricsBackend:
    def __init__(self, log: List[Any], timeline: List[Any]):
        self._log, self._timeline = log, timeline

    def __getattr__(self, method: str):
        def record(*args, **kwargs):
            self._timeline.append(["metric", method])
            self._log.append([method, list(args), kwargs])

        return record


class _MetricsAdapter:
    def __init__(self, log: List[Any], timeline: List[Any]):
        self.backend = _MetricsBackend(log, timeline)


class _Span:
    def __init__(self, name: str, log: List[Any], timeline: List[Any]):
        self._name, self._log, self._timeline = name, log, timeline

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def set_attributes(self, attrs):
        self._timeline.append(["spend_span", self._name])
        self._log.append([self._name, dict(attrs)])


class _Tracer:
    def __init__(self, log: List[Any], timeline: List[Any]):
        self._log, self._timeline = log, timeline

    def start_as_current_span(self, name: str):
        return _Span(name, self._log, self._timeline)


#: bias-record fields that differ on every run
_BIAS_VOLATILE = ("timestamp", "ts", "recorded_at")


def _collapse(timeline: List[Any]) -> List[Any]:
    """Drop immediate repeats: a burst of one kind (four reviewer calls, a batch
    of metrics) is one step in the order of things."""
    out: List[Any] = []
    for item in timeline:
        if not out or out[-1] != item:
            out.append(item)
    return out


def _plain(value: Any) -> Any:
    """Make a value JSON-comparable, dropping nothing."""
    return json.loads(json.dumps(value, default=lambda o: getattr(o, "value", repr(o))))


def _layer_data(data: Dict[str, Any]) -> Dict[str, Any]:
    plain = _plain(data)
    # Triage builds this list from a set; its order is not behaviour.
    if isinstance(plain.get("excluded_models"), list):
        plain["excluded_models"] = sorted(plain["excluded_models"])
    return plain


def _read_jsonl(path: Path, drop=("timestamp", "ts", "recorded_at")) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [{k: v for k, v in row.items() if k not in drop} for row in rows]


async def run_scenario(
    monkeypatch,
    tmp_path: Path,
    *,
    gateway: Optional[FakeGateway] = None,
    with_progress: bool = True,
    with_events: bool = False,
    with_telemetry: bool = False,
    progress_raises: bool = False,
    event_raises: bool = False,
    bridge_fails: Sequence[str] = (),
    with_sinks: bool = False,
    webhook_events: Optional[Sequence[str]] = None,
    **kwargs,
) -> Dict[str, Any]:
    from llm_council.council import run_council_with_fallback

    gateway = gateway or FakeGateway()
    # Every helper in `openrouter` reads this name as a module global. The adapter
    # also binds it under an alias at import, which stage 3 goes through.
    monkeypatch.setattr(openrouter, "query_model_with_status", gateway)
    monkeypatch.setattr(gateway_adapter, "_direct_query_model_with_status", gateway)
    monkeypatch.setattr(gateway_adapter, "USE_GATEWAY_LAYER", False)
    # Determinism: label order, reviewer sampling, ids.
    monkeypatch.setattr(random, "shuffle", lambda seq: None)
    counter = itertools.count(1)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(counter)))

    # A call that escapes the fake must fail loudly, not reach the network.
    def _no_network(*args, **kwargs):
        raise AssertionError("a model call escaped the fake gateway")

    monkeypatch.setattr(httpx.AsyncClient, "send", _no_network)

    # A broken event bridge (webhook transport) must never break a deliberation.
    # Patched on the class where it is defined, so it applies whoever builds it.
    async def _bridge_failure(self, *args, **kwargs):
        raise RuntimeError("event bridge failed")

    for method in bridge_fails:
        monkeypatch.setattr(EventBridge, method, _bridge_failure)

    # One timeline across every channel: the order of side effects relative to
    # each other is behaviour too, and per-channel lists cannot show it.
    timeline: List[Any] = []
    gateway.timeline = timeline

    # Layer events, at the hook `emit_layer_event` calls for each one.
    notify = metrics_adapter._notify_adapters

    def _note_layer_event(event):
        timeline.append(["layer", event.event_type.value])
        return notify(event)

    monkeypatch.setattr(metrics_adapter, "_notify_adapters", _note_layer_event)

    # The performance record, where it is written.
    persist = performance_integration.persist_session_performance_data

    def _note_persist(*args, **kwargs):
        timeline.append(["performance_record"])
        return persist(*args, **kwargs)

    monkeypatch.setattr(performance_integration, "persist_session_performance_data", _note_persist)

    # Webhook delivery, at the dispatcher: nothing leaves the process.
    webhooks: List[Any] = []

    async def _deliver(self, config, payload):
        timeline.append(["webhook", payload.event])
        webhooks.append([config.url, payload.event, _plain(payload.data)])
        return WebhookDeliveryResult(success=True, status_code=200, attempt=1, latency_ms=1)

    monkeypatch.setattr(WebhookDispatcher, "dispatch", _deliver)

    # The bridge's lifecycle: started once, always shut down.
    bridge_lifecycle: List[str] = []
    for method in ("start", "shutdown"):
        if method not in bridge_fails:
            monkeypatch.setattr(
                EventBridge, method, _noting(bridge_lifecycle, timeline, method, EventBridge)
            )

    # Optional sinks, off by default in production. Each is switched on and
    # captured where it is defined, never through the orchestrator's namespace.
    metrics: List[Any] = []
    spans: List[Any] = []
    bias_store = tmp_path / "bias_store.jsonl"
    if with_sinks:
        monkeypatch.setattr(
            metrics_adapter, "get_metrics_adapter", lambda: _MetricsAdapter(metrics, timeline)
        )
        monkeypatch.setattr(external_spend, "external_spend_enabled", lambda: True)
        monkeypatch.setattr(external_spend, "_get_tracer", lambda: _Tracer(spans, timeline))
        monkeypatch.setattr(bias_persistence, "_get_bias_persistence_enabled", lambda: True)
        monkeypatch.setattr(bias_persistence, "_get_bias_store_path", lambda: bias_store)

    recorded_telemetry = RecordingTelemetry(timeline)
    if with_telemetry:
        monkeypatch.setattr(telemetry, "_telemetry", recorded_telemetry)

    progress: List[Any] = []
    events: List[Any] = []

    async def on_progress(step, total, message):
        timeline.append(["progress", message])
        progress.append([step, total, message])
        if progress_raises:
            raise RuntimeError("progress consumer failed")

    def on_event(payload):
        timeline.append(["event", payload.event])
        events.append(payload)
        if event_raises:
            raise RuntimeError("event consumer failed")

    if with_progress:
        kwargs["on_progress"] = on_progress
    if with_events:
        kwargs["on_event"] = on_event
    if webhook_events is not None:
        kwargs["webhook_config"] = WebhookConfig(
            url="https://hooks.example.test/council", events=list(webhook_events)
        )
    kwargs.setdefault("models", list(MODELS))
    kwargs.setdefault("bypass_cache", True)

    layer_contracts.clear_layer_events()
    result = await run_council_with_fallback("What is the answer?", **kwargs)
    await asyncio.sleep(0)  # let the fire-and-forget telemetry task run

    by_stage: Dict[str, List[Any]] = {}
    for call in gateway.calls:
        by_stage.setdefault(call["stage"], []).append(
            [call["model"], call["timeout"], call["disable_tools"]]
        )
    return {
        "result": _plain(result),
        "progress": progress,
        "events": [[e.event, _plain(e.data)] for e in events],
        "layer_events": [
            [e.event_type.value, e.layer_from, e.layer_to, _layer_data(e.data)]
            for e in layer_contracts.get_layer_events()
        ],
        # Calls inside one stage run concurrently: order within a stage is not behaviour.
        "gateway_calls": {stage: sorted(calls) for stage, calls in by_stage.items()},
        "gateway_stage_order": list(dict.fromkeys(c["stage"] for c in gateway.calls)),
        "telemetry": _plain(
            [{k: v for k, v in e.items() if k != "timestamp"} for e in recorded_telemetry.events]
        ),
        "files": sorted(
            p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()
        ),
        "depth_decisions": _read_jsonl(tmp_path / ".council" / "depth" / "decisions.jsonl"),
        "tier_after": current_tier(),
        "bridge_lifecycle": bridge_lifecycle,
        "webhooks": webhooks,
        "timeline": _collapse(timeline),
        "metrics": _plain(sorted(metrics, key=json.dumps)),
        "external_spend_spans": _plain(spans),
        "bias_records": _read_jsonl(bias_store, drop=_BIAS_VOLATILE),
    }

"""GHSA-8cv5-m2vr-jq7w: a web page must not be able to drive `serve`.

With no `LLM_COUNCIL_API_TOKEN`, `serve` trusted anything that reached the
port. A page the operator visited could fire a cross-site GET at
`/v1/council/stream` and spend the server's key, and with DNS rebinding it
could read the answer.

On a server with no token, a council request is now refused unless:

- its `Host` is loopback or listed in `LLM_COUNCIL_SERVE_ALLOWED_HOSTS`
  (stops DNS rebinding: the rebound page's Host is the attacker's name), and
- the browser does not mark it cross-site, and any `Origin` it carries is
  loopback, an allowed host, or listed in `LLM_COUNCIL_SERVE_ALLOWED_ORIGINS`.

A server WITH a token is unchanged: the token is the control.
"""

import pytest

from llm_council import http_guard as guard

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


def _refusal(host="127.0.0.1:8000", origin=None, site=None, hosts=(), origins=(), peer="127.0.0.1"):
    return guard.refusal(
        peer=peer,
        host=host,
        origin=origin,
        sec_fetch_site=site,
        allowed_hosts=frozenset(hosts),
        allowed_origins=frozenset(origins),
    )


class TestHostname:
    @pytest.mark.parametrize(
        "header, expected",
        [
            ("localhost", "localhost"),
            ("LOCALHOST:8000", "localhost"),
            ("127.0.0.1:8000", "127.0.0.1"),
            ("[::1]:8000", "::1"),
            ("[::1]", "::1"),
            ("example.com.", "example.com"),
            ("Example.COM:443", "example.com"),
        ],
    )
    def test_port_brackets_case_and_trailing_dot_are_removed(self, header, expected):
        assert guard.hostname(header) == expected

    @pytest.mark.parametrize("header", [None, "", "   ", ":8000", "a b", "evil.com@127.0.0.1"])
    def test_a_missing_or_malformed_host_has_no_name(self, header):
        assert guard.hostname(header) is None


class TestRefusal:
    @pytest.mark.parametrize(
        "host", ["localhost:8000", "127.0.0.1", "127.0.0.1:16001", "127.5.5.5", "[::1]:8000"]
    )
    def test_a_loopback_host_with_no_browser_headers_is_let_through(self, host):
        assert _refusal(host=host) is None

    @pytest.mark.parametrize(
        "host",
        [
            "evil-rebind.example",
            "evil-rebind.example:8000",
            "127.0.0.1.evil.example",
            "localhost.evil.example",
            "192.168.1.5:8000",
            "0.0.0.0:8000",
            None,
            "",
        ],
    )
    def test_any_other_host_is_refused(self, host):
        assert _refusal(host=host) is not None

    def test_an_allowed_host_is_let_through(self):
        assert _refusal(host="council.example.com", hosts={"council.example.com"}) is None
        assert _refusal(host="other.example.com", hosts={"council.example.com"}) is not None

    def test_a_cross_site_fetch_is_refused_even_with_no_origin_header(self):
        """An `<img src>` GET sends no Origin; the browser still marks it."""
        assert _refusal(site="cross-site") is not None

    @pytest.mark.parametrize("site", ["same-origin", "same-site", "none", None])
    def test_other_fetch_sites_are_let_through(self, site):
        assert _refusal(site=site) is None

    @pytest.mark.parametrize("origin", ["https://evil.example", "http://evil.example:8000", "null"])
    def test_a_foreign_origin_is_refused(self, origin):
        assert _refusal(origin=origin) is not None

    @pytest.mark.parametrize(
        "origin", ["http://localhost:3000", "http://127.0.0.1:8000", "http://[::1]:5173"]
    )
    def test_a_loopback_origin_is_let_through(self, origin):
        assert _refusal(origin=origin) is None

    def test_an_allowed_origin_or_allowed_host_origin_is_let_through(self):
        assert (
            _refusal(origin="https://app.example.com", origins={"https://app.example.com"}) is None
        )
        assert _refusal(origin="https://council.example.com", hosts={"council.example.com"}) is None
        assert _refusal(origin="http://app.example.com", origins={"https://app.example.com"})

    def test_a_local_page_on_another_loopback_name_is_let_through(self):
        """`localhost:3000` calling `127.0.0.1:8000` is cross-site to a browser,
        but the page is on this machine, as the Origin rule already accepts."""
        assert _refusal(origin="http://localhost:3000", site="cross-site") is None
        assert _refusal(origin="https://evil.example", site="cross-site") is not None
        assert _refusal(origin=None, site="cross-site") is not None

    @pytest.mark.parametrize(
        "origin", ["http://[::1", "http://[not-an-ip]:80", "http://]", "://", "http://", "x" * 5000]
    )
    def test_a_malformed_origin_is_refused_not_an_error(self, origin):
        assert _refusal(origin=origin) is not None

    @pytest.mark.parametrize(
        "origin",
        [
            "javascript://localhost",
            "ftp://localhost",
            "data://127.0.0.1",
            "localhost",
            "//localhost",
        ],
    )
    def test_only_an_http_or_https_origin_is_trusted_by_its_host(self, origin):
        """A browser sends `http(s)://host[:port]` or `null`. Any other scheme
        naming this machine is not something a local page produced."""
        assert _refusal(origin=origin) is not None

    @pytest.mark.parametrize(
        "origin", ["http://localhost:3000", "https://127.0.0.1", "HTTP://LOCALHOST"]
    )
    def test_an_http_or_https_loopback_origin_is_still_trusted(self, origin):
        assert _refusal(origin=origin) is None

    def test_a_sibling_site_cannot_drive_an_allowlisted_host(self):
        """`evil.example.com` loading an `<img>` from `council.example.com` is
        `same-site` and sends no Origin. On an allowlisted name, sibling
        subdomains are other people's pages."""
        hosts = ("council.example.com",)
        assert _refusal(host="council.example.com", site="same-site", hosts=hosts) is not None
        # the page's own requests, and non-browser clients, still pass
        assert _refusal(host="council.example.com", site="same-origin", hosts=hosts) is None
        assert _refusal(host="council.example.com", site="none", hosts=hosts) is None
        assert _refusal(host="council.example.com", site=None, hosts=hosts) is None
        # a trusted Origin makes same-site acceptable
        assert (
            _refusal(
                host="council.example.com",
                site="same-site",
                origin="https://app.example.com",
                hosts=hosts,
                origins=("https://app.example.com",),
            )
            is None
        )

    def test_another_port_on_this_machine_is_still_served(self):
        """On loopback, `same-site` means another local port, which is trusted."""
        assert _refusal(host="localhost:8000", site="same-site") is None

    @pytest.mark.parametrize(
        "peer",
        ["203.0.113.9", "192.168.1.20", "172.17.0.1", "10.0.0.5", "2001:db8::1", None, "", "junk"],
    )
    @pytest.mark.parametrize("host", ["localhost:8000", "127.0.0.1:8000", "[::1]:8000"])
    def test_a_loopback_host_from_another_machine_is_refused(self, peer, host):
        """Any program can send `Host: localhost`. The connection's own address
        cannot be forged that way, so a loopback name is believed only on a
        loopback connection. An unknown peer is not believed either."""
        assert _refusal(host=host, peer=peer) is not None

    @pytest.mark.parametrize("peer", ["127.0.0.1", "127.8.8.8", "::1", "::ffff:127.0.0.1"])
    def test_a_loopback_host_on_a_loopback_connection_is_served(self, peer):
        assert _refusal(host="localhost:8000", peer=peer) is None

    @pytest.mark.parametrize("peer", ["203.0.113.9", "172.17.0.1", None])
    def test_an_allowlisted_host_is_served_from_any_address(self, peer):
        """Listing a name is the operator saying other machines may use it.
        Listing `localhost` is how a tokenless container is reached from its host."""
        assert (
            _refusal(host="council.example.com", hosts=("council.example.com",), peer=peer) is None
        )
        assert _refusal(host="localhost:8000", hosts=("localhost",), peer=peer) is None

    def test_the_reason_names_the_setting_but_not_the_value(self):
        reason = _refusal(host="evil-rebind.example")
        assert "LLM_COUNCIL_SERVE_ALLOWED_HOSTS" in reason
        assert "LLM_COUNCIL_API_TOKEN" in reason
        assert "evil-rebind" not in reason


class TestSettings:
    def test_lists_are_read_from_the_environment(self):
        hosts, origins = guard.allowed_from_env(
            {
                "LLM_COUNCIL_SERVE_ALLOWED_HOSTS": " Council.Example.com , api.example.com,",
                "LLM_COUNCIL_SERVE_ALLOWED_ORIGINS": "https://App.example.com/, ",
            }
        )
        assert hosts == {"council.example.com", "api.example.com"}
        assert origins == {"https://app.example.com"}

    def test_unset_means_empty(self):
        assert guard.allowed_from_env({}) == (frozenset(), frozenset())


@pytest.fixture
def client(monkeypatch):
    """The real app, with the council stubbed and a server-side key present."""
    from llm_council import http_server

    async def events(*args, **kwargs):
        yield "event: council.complete\ndata: {}\n\n"

    async def full_council(*args, **kwargs):
        return ([], [], {"response": "SERVER-KEY-OUTPUT"}, {})

    monkeypatch.setattr(http_server, "council_event_generator", events)
    monkeypatch.setattr(http_server, "run_full_council", full_council)
    monkeypatch.setattr(http_server, "get_api_key", lambda provider: "sk-server-side")
    monkeypatch.delenv("LLM_COUNCIL_API_TOKEN", raising=False)
    monkeypatch.delenv("LLM_COUNCIL_SERVE_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("LLM_COUNCIL_SERVE_ALLOWED_ORIGINS", raising=False)
    return TestClient(
        http_server.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)
    )


STREAM = "/v1/council/stream?prompt=hello"


def test_a_forged_loopback_host_from_another_machine_gets_403(monkeypatch, client):
    from llm_council import http_server

    remote = TestClient(
        http_server.app, base_url="http://127.0.0.1:8000", client=("203.0.113.9", 50000)
    )
    assert remote.get(STREAM, headers={"Host": "localhost:8000"}).status_code == 403
    assert remote.post("/v1/council/stream", json={"prompt": "hi"}).status_code == 403
    assert remote.get("/health").status_code == 200
    assert client.get(STREAM).status_code == 200


class TestTheReportedAttack:
    def test_the_proof_of_concept_request_is_refused(self, client):
        response = client.get(
            STREAM, headers={"Host": "evil-rebind.example", "Origin": "https://evil.example"}
        )
        assert response.status_code == 403
        assert "council.complete" not in response.text

    def test_dns_rebinding_alone_is_refused(self, client):
        assert client.get(STREAM, headers={"Host": "evil-rebind.example:8000"}).status_code == 403

    def test_a_cross_site_get_with_a_loopback_host_is_refused(self, client):
        assert client.get(STREAM, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.get(STREAM, headers={"Origin": "https://evil.example"}).status_code == 403

    def test_a_cross_site_post_is_refused(self, client):
        response = client.post(
            "/v1/council/run",
            json={"prompt": "hello"},
            headers={"Host": "evil-rebind.example", "Origin": "https://evil.example"},
        )
        assert response.status_code == 403
        assert "SERVER-KEY-OUTPUT" not in response.text

    def test_a_refusal_carries_no_cors_grant(self, client):
        response = client.get(STREAM, headers={"Origin": "https://evil.example"})
        assert not [h for h in response.headers if h.lower().startswith("access-control-")]


def test_a_malformed_origin_gets_403_from_the_server(client):
    assert client.get(STREAM, headers={"Origin": "http://[::1"}).status_code == 403


class TestWhatStillWorks:
    def test_a_local_client_with_no_browser_headers(self, client):
        assert client.get(STREAM).status_code == 200
        assert client.post("/v1/council/run", json={"prompt": "hello"}).status_code == 200

    def test_a_local_page_on_another_port(self, client):
        response = client.get(
            STREAM, headers={"Origin": "http://localhost:3000", "Sec-Fetch-Site": "same-site"}
        )
        assert response.status_code == 200

    def test_health_and_the_server_card_are_not_guarded(self, client):
        foreign = {"Host": "evil-rebind.example", "Origin": "https://evil.example"}
        assert client.get("/health", headers=foreign).status_code == 200
        assert client.get("/server-card", headers=foreign).status_code == 200

    def test_an_allowed_host_and_origin(self, client, monkeypatch):
        monkeypatch.setenv("LLM_COUNCIL_SERVE_ALLOWED_HOSTS", "council.example.com")
        monkeypatch.setenv("LLM_COUNCIL_SERVE_ALLOWED_ORIGINS", "https://app.example.com")
        ok = {"Host": "council.example.com", "Origin": "https://app.example.com"}
        assert client.get(STREAM, headers=ok).status_code == 200
        bad = {"Host": "council.example.com", "Origin": "https://evil.example"}
        assert client.get(STREAM, headers=bad).status_code == 403

    def test_a_server_with_a_token_is_unchanged(self, client, monkeypatch):
        """The token is the control: a deployment behind its own domain that
        already set one must not start refusing its Host."""
        monkeypatch.setenv("LLM_COUNCIL_API_TOKEN", "tok")
        headers = {"Host": "council.example.com", "Origin": "https://app.example.com"}
        assert client.get(STREAM, headers=headers).status_code == 401
        headers["Authorization"] = "Bearer tok"
        assert client.get(STREAM, headers=headers).status_code == 200


EXEMPT = {
    "/health",
    "/server-card",
    "/.well-known/mcp/server-card.json",
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
}


def test_every_route_but_the_exempt_ones_carries_both_checks():
    """A new council route that forgot a dependency would be open again. The
    exempt list is everything that neither spends a key nor returns a result.

    Read in a fresh interpreter: other tests add routers to the shared app, and
    this must see exactly what a real server starts with. A route of a kind
    this cannot inspect (a mounted app, an included router) fails it.
    """
    import json
    import subprocess
    import sys

    code = (
        "import json\n"
        "from llm_council.http_server import app\n"
        "print(json.dumps([[type(r).__name__, getattr(r, 'path', None), "
        "[d.call.__name__ for d in getattr(getattr(r, 'dependant', None), 'dependencies', [])]] "
        "for r in app.routes]))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    routes = json.loads(out.strip().splitlines()[-1])

    seen = set()
    guarded = 0
    for kind, path, dependencies in routes:
        assert kind in ("Route", "APIRoute") and path, f"cannot inspect a {kind} at {path}"
        seen.add(path)
        if path in EXEMPT:
            continue
        assert "verify_token" in dependencies, f"{path} has no token check"
        assert "refuse_other_websites" in dependencies, f"{path} has no origin check"
        guarded += 1
    assert EXEMPT <= seen, f"exempt routes that no longer exist: {EXEMPT - seen}"
    assert guarded >= 3

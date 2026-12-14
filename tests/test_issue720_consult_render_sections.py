"""#720: the sections of a consult answer, each rendered by its own function.

`tests/test_characterise_consult_council.py` pins the whole answer end to end.
These pin each section's own rule, so a failure names the section that broke.
Every function returns text to append, or "" when the section does not apply.
"""

from llm_council import consult_render as render


class TestTierLine:
    def test_a_complete_run_with_a_tier_names_it(self):
        assert render.tier_line({"status": "complete", "tier": "high"}) == "\n*Tier: high*\n"

    def test_no_line_when_incomplete_or_without_a_tier(self):
        assert render.tier_line({"status": "partial", "tier": "high"}) == ""
        assert render.tier_line({"status": "complete", "tier": None}) == ""
        assert render.tier_line({}) == ""


class TestEvidenceNotes:
    def _prep(self, summary):
        return {
            "metrics": {
                "evidence_items_kept": 1,
                "evidence_items_requested": 3,
                "evidence_chars_rendered": 120,
            },
            "summary": summary,
        }

    def test_no_evidence_no_text(self):
        assert render.evidence_notes(None, "high") == ""

    def test_the_count_line(self):
        prep = self._prep([{"evidence_id": "e1", "downgraded": False, "status": "rendered"}])
        assert (
            render.evidence_notes(prep, "high")
            == "\n*Evidence: 1/3 item(s) rendered (120 chars)*\n"
        )

    def test_downgraded_and_dropped_items_are_named(self):
        prep = self._prep(
            [
                {"evidence_id": "e1", "downgraded": True, "status": "rendered"},
                {"evidence_id": "e2", "downgraded": False, "status": "dropped"},
                {"evidence_id": "e3", "downgraded": False, "status": "dropped"},
            ]
        )
        text = render.evidence_notes(prep, "quick")
        assert "downgraded to informational for consult (e1)" in text
        assert "dropped over the quick-tier evidence budget (e2, e3)" in text
        assert text.index("downgraded") < text.index("dropped over")


class TestVerdictSection:
    def test_no_verdict_no_text(self):
        assert render.verdict_section(None) == ""
        assert render.verdict_section({}) == ""

    def test_a_full_verdict(self):
        text = render.verdict_section(
            {
                "verdict": "approved",
                "confidence": 0.9,
                "rationale": "It holds.",
                "deadlocked": True,
                "dissent": "One objected.",
            }
        )
        assert text == (
            "\n### Verdict\n**Decision**: APPROVED\n**Confidence**: 90%\n"
            "**Rationale**: It holds.\n"
            "\n> *Note: Council was deadlocked. Chairman cast deciding vote.*\n"
            "\n**Dissent**: One objected.\n"
        )

    def test_missing_fields_get_placeholders(self):
        assert render.verdict_section({"deadlocked": False}) == (
            "\n### Verdict\n**Decision**: UNKNOWN\n**Confidence**: 0%\n"
            "**Rationale**: No rationale provided\n"
        )


class TestDissentSection:
    REVIEWED = {"synthesis_type": "full"}

    def test_not_requested_no_text(self):
        assert render.dissent_section({"dissent": "x"}, include_dissent=False) == ""

    def test_already_shown_in_the_verdict_no_text(self):
        metadata = {"verdict": {"dissent": "shown above"}, "dissent": "x"}
        assert render.dissent_section(metadata, include_dissent=True) == ""

    def test_dissent_found(self):
        metadata = {**self.REVIEWED, "dissent": "A minority view."}
        assert render.dissent_section(metadata, include_dissent=True) == (
            "\n### Dissent\nA minority view.\n"
        )

    def test_absence_is_explained_when_peer_review_did_not_run(self):
        text = render.dissent_section({"synthesis_type": "partial"}, include_dissent=True)
        assert "peer review did not run" in text

    def test_absence_is_explained_when_nobody_dissented(self):
        text = render.dissent_section(self.REVIEWED, include_dissent=True)
        assert "no reviewer scored a response far" in text


class TestRankingsSection:
    def test_no_rankings_no_text(self):
        assert render.rankings_section({}) == ""
        assert render.rankings_section({"aggregate_rankings": []}) == ""

    def test_top_five_and_a_placeholder_for_a_missing_score(self):
        ranked = [{"model": "m/none"}] + [{"model": f"m/{i}", "borda_score": i} for i in range(6)]
        assert render.rankings_section({"aggregate_rankings": ranked}) == (
            "\n### Council Rankings\n- m/none: N/A\n- m/0: 0\n- m/1: 1\n- m/2: 2\n- m/3: 3\n"
        )


class TestQualityMetricsSection:
    def test_no_metrics_no_text(self):
        assert render.quality_metrics_section({}) == ""

    def test_bars_grounding_risk_and_alerts(self):
        metrics = {
            "core": {
                "consensus_strength": 0.82,
                "deliberation_depth": 0.4,
                "synthesis_attribution": {
                    "grounded": False,
                    "max_source_alignment": 0.2,
                    "hallucination_risk": 0.7,
                },
            },
            "quality_alerts": ["low_consensus"],
        }
        assert render.quality_metrics_section({"quality_metrics": metrics}) == (
            "\n### Quality Metrics\n"
            "- **Consensus Strength**: 0.82 [████████░░]\n"
            "- **Deliberation Depth**: 0.40 [████░░░░░░]\n"
            "- **Synthesis Grounded**: ✗ (alignment: 0.20)\n"
            "  - ⚠️ Hallucination risk: 0.70\n"
            "\n**Alerts**: low_consensus\n"
        )

    def test_low_risk_and_no_attribution_are_left_out(self):
        low = {"core": {"synthesis_attribution": {"grounded": True, "hallucination_risk": 0.3}}}
        text = render.quality_metrics_section({"quality_metrics": low})
        assert "Synthesis Grounded**: ✓" in text and "Hallucination" not in text
        bare = render.quality_metrics_section({"quality_metrics": {"core": {}}})
        assert "Grounded" not in bare and "Alerts" not in bare


class TestDetailsSection:
    RESPONSES = {
        "a/one": {"status": "ok", "latency_ms": 12, "response": "Answer one."},
        "a/two": {"status": "timeout", "response": "late text"},
        "a/three": {},
    }

    def test_status_then_the_opinions_of_models_that_answered(self):
        assert render.details_section({}, self.RESPONSES) == (
            "\n\n### Council Details\n"
            "\n#### Model Status\n"
            "- ✓ one: ok (12ms)\n- ✗ two: timeout (0ms)\n- ✗ three: unknown (0ms)\n"
            "\n#### Stage 1: Individual Opinions\n"
            "\n**a/one**:\nAnswer one.\n"
        )

    def test_label_mappings_appear_when_peer_review_ran(self):
        text = render.details_section({"label_to_model": {"Response A": {"model": "a/one"}}}, {})
        assert text.endswith(
            '\n#### Stage 2: Peer Review\n*Label mappings: {"Response A": {"model": "a/one"}}*\n'
        )

import unittest

from rca_agent.llm_provider import NullProvider
from rca_agent.retrieval import LocalRetriever
from rca_agent.workflow import RCAWorkflow
import pathlib


DATA_DIR = pathlib.Path(__file__).parents[1] / "data"


class RaisingProvider:
    """Simulates a misbehaving LLM provider to verify the deterministic
    pipeline never depends on it succeeding."""

    name = "raising-test-double"

    def phrase_hypothesis(self, hypothesis_name, evidence_summary):
        raise RuntimeError("simulated provider outage")

    def phrase_summary(self, root_cause, evidence_summary, remediation):
        raise RuntimeError("simulated provider outage")


class SafetyTests(unittest.TestCase):
    def test_default_provider_is_fully_offline(self):
        self.assertEqual(NullProvider.name, "none")

    def test_tool_call_cap_escalates_instead_of_crashing(self):
        workflow = RCAWorkflow(max_tool_calls=4)
        report = workflow.run("node-pressure-003")
        self.assertEqual(report.status, "escalated")
        self.assertIn("safety limit", " ".join(report.limitations).lower())
        self.assertLessEqual(report.tool_calls, 4)

    def test_rag_threshold_filters_irrelevant_queries(self):
        retriever = LocalRetriever(DATA_DIR / "runbooks.json", similarity_threshold=0.75)
        results = retriever.search("unrelated query about quarterly sales projections", k=4)
        self.assertEqual(results, [])

    def test_investigation_survives_a_failing_llm_provider(self):
        report = RCAWorkflow(llm_provider=RaisingProvider()).run("audit-oom-001")
        self.assertEqual(report.status, "complete")
        self.assertEqual(report.root_cause, "application-memory")

    def test_confidence_floor_blocks_weak_selection(self):
        workflow = RCAWorkflow(confidence_threshold=0.99)
        report = workflow.run("audit-oom-001")
        self.assertEqual(report.status, "escalated", "an unreachable confidence floor must escalate, not guess")


if __name__ == "__main__":
    unittest.main()

import unittest

from rca_agent.workflow import RCAWorkflow


class WorkflowTests(unittest.TestCase):
    def test_oom_incident_is_grounded_and_selected(self):
        report = RCAWorkflow().run("audit-oom-001")
        self.assertEqual(report.status, "complete")
        self.assertEqual(report.root_cause, "application-memory")
        self.assertGreaterEqual(report.confidence, 0.85)
        self.assertEqual(report.depth_reached, 1)
        self.assertIn("runbook:RB-409", report.evidence_citations)

    def test_timeout_incident_is_grounded_and_selected(self):
        report = RCAWorkflow().run("payments-timeout-002")
        self.assertEqual(report.status, "complete")
        self.assertEqual(report.root_cause, "upstream-timeout")
        self.assertGreaterEqual(report.confidence, 0.85)
        self.assertEqual(report.depth_reached, 1)

    def test_node_pressure_incident_resolves_after_window_expansion(self):
        report = RCAWorkflow().run("node-pressure-003")
        self.assertEqual(report.status, "complete")
        self.assertEqual(report.root_cause, "node-starvation")
        self.assertGreaterEqual(report.confidence, 0.85)
        self.assertEqual(report.depth_reached, 2, "should only resolve after one window expansion")
        self.assertGreater(report.tool_calls, 3, "widening the window must cost extra read-only tool calls")
        self.assertIn("runbook:RB-210", report.evidence_citations)

    def test_novel_failure_escalates_without_guessing(self):
        report = RCAWorkflow().run("unclassified-004")
        self.assertEqual(report.status, "escalated")
        self.assertIsNone(report.root_cause)
        self.assertEqual(report.depth_reached, 3, "must exhaust the depth limit before giving up")
        self.assertLessEqual(report.tool_calls, 9)
        self.assertIn("novel failure", " ".join(report.limitations).lower())

    def test_unknown_incident_escalates_without_guessing(self):
        report = RCAWorkflow().run("not-a-real-incident")
        self.assertEqual(report.status, "escalated")
        self.assertIsNone(report.root_cause)

    def test_tool_boundary_is_read_only(self):
        tools = RCAWorkflow().tools
        for mutating_verb in ("restart_pod", "apply_patch", "scale_deployment", "delete_pod", "update_deployment"):
            self.assertFalse(hasattr(tools, mutating_verb))


if __name__ == "__main__":
    unittest.main()

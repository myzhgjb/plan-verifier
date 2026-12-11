import sys
import os
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from plan_verifier import (
    Issue, IssueLevel, Plan, PlanAnalyzer, PlanExecutor, PlanValidator, Step,
    StepStatus, broken_plan, default_plan, demo,
)


class TestPlanValidator(unittest.TestCase):
    def setUp(self):
        self.v = PlanValidator()

    def test_valid_plan_no_errors(self):
        issues = self.v.validate(default_plan())
        errors = [i for i in issues if i.level == IssueLevel.ERROR]
        self.assertEqual(errors, [])

    def test_dangling_dep(self):
        plan = Plan("p", [Step("a", "A", depends_on=["ghost"])])
        codes = [i.code for i in self.v.validate(plan)]
        self.assertIn("DANGLING_DEP", codes)

    def test_self_dep(self):
        plan = Plan("p", [Step("a", "A", depends_on=["a"])])
        codes = [i.code for i in self.v.validate(plan)]
        self.assertIn("SELF_DEP", codes)

    def test_cycle_detected(self):
        plan = Plan("p", [
            Step("a", "A", depends_on=["b"]),
            Step("b", "B", depends_on=["a"]),
        ])
        codes = [i.code for i in self.v.validate(plan)]
        self.assertIn("CYCLE", codes)

    def test_dup_id(self):
        plan = Plan("p", [Step("a", "A"), Step("a", "A2")])
        codes = [i.code for i in self.v.validate(plan)]
        self.assertIn("DUP_ID", codes)

    def test_prod_conflict(self):
        plan = Plan("p", [
            Step("a", "A", produces=["x"]),
            Step("b", "B", produces=["x"]),
        ])
        codes = [i.code for i in self.v.validate(plan)]
        self.assertIn("PROD_CONFLICT", codes)

    def test_unreachable(self):
        # a 是入口, x/y 形成孤立环, 从 a 不可达
        plan = Plan("p", [
            Step("a", "A"),
            Step("x", "X", depends_on=["y"]),
            Step("y", "Y", depends_on=["x"]),
        ])
        codes = [i.code for i in self.v.validate(plan)]
        self.assertIn("UNREACHABLE", codes)

    def test_broken_plan_has_issues(self):
        issues = self.v.validate(broken_plan())
        self.assertTrue(any(i.code == "CYCLE" for i in issues))
        self.assertTrue(any(i.code == "DANGLING_DEP" for i in issues))

    def test_issue_str(self):
        i = Issue(IssueLevel.ERROR, "X", "测试")
        self.assertIn("ERROR", str(i))
        self.assertIn("X", str(i))


class TestPlanExecutor(unittest.TestCase):
    def test_topological_order(self):
        order = PlanExecutor(default_plan()).topological_order()
        self.assertEqual(order, ["checkout", "build", "test", "deploy"])

    def test_all_done(self):
        ex = PlanExecutor(default_plan())
        ex.run()
        self.assertEqual(len(ex.executed()), 4)
        self.assertEqual(ex.skipped(), [])

    def test_artifacts_collected(self):
        ex = PlanExecutor(default_plan())
        ex.run()
        self.assertIn("deployed", ex.artifacts)

    def test_precondition_blocks(self):
        plan = Plan("p", [
            Step("a", "A", produces=["cfg"]),
            Step("b", "B", depends_on=["a"], requires=["secret"], produces=["x"]),
        ])
        ex = PlanExecutor(plan)
        ex.run()
        self.assertEqual(ex.status["b"], StepStatus.BLOCKED)
        self.assertIn("b", ex.skipped())

    def test_dependency_order_respected(self):
        called = []
        plan = Plan("p", [
            Step("a", "A", action=lambda: called.append("a"), produces=["x"]),
            Step("b", "B", depends_on=["a"], action=lambda: called.append("b")),
        ])
        PlanExecutor(plan).run()
        self.assertEqual(called, ["a", "b"])

    def test_cycle_partial_order(self):
        plan = Plan("p", [
            Step("a", "A", depends_on=["b"]),
            Step("b", "B", depends_on=["a"]),
        ])
        order = PlanExecutor(plan).topological_order()
        self.assertEqual(order, [])  # 全在环里, 无入度0节点

    def test_run_log_contains_result(self):
        log = "\n".join(PlanExecutor(default_plan()).run())
        self.assertIn("完成 4 步", log)
        self.assertIn("最终产物", log)

    def test_step_status_transitions(self):
        ex = PlanExecutor(default_plan())
        self.assertEqual(ex.status["checkout"], StepStatus.PENDING)
        ex.run()
        self.assertEqual(ex.status["checkout"], StepStatus.DONE)

    def test_demo_runs(self):
        text = demo()
        self.assertIn("plan-verifier 演示", text)
        self.assertIn("前置条件缺失", text)


class TestPlanAnalyzer(unittest.TestCase):
    def test_parallel_groups_linear(self):
        groups = PlanAnalyzer(default_plan()).parallel_groups()
        self.assertEqual(groups, [["checkout"], ["build"], ["test"], ["deploy"]])

    def test_parallel_groups_parallel(self):
        plan = Plan("p", [
            Step("a", "A"),
            Step("b", "B", depends_on=["a"]),
            Step("c", "C", depends_on=["a"]),
            Step("d", "D", depends_on=["b", "c"]),
        ])
        groups = PlanAnalyzer(plan).parallel_groups()
        self.assertEqual(groups[1], ["b", "c"])

    def test_max_parallelism(self):
        plan = Plan("p", [
            Step("a", "A"), Step("b", "B", depends_on=["a"]),
            Step("c", "C", depends_on=["a"]),
        ])
        self.assertEqual(PlanAnalyzer(plan).max_parallelism(), 2)

    def test_critical_path(self):
        path = PlanAnalyzer(default_plan()).critical_path()
        self.assertEqual(path, ["checkout", "build", "test", "deploy"])

    def test_critical_path_on_cycle(self):
        self.assertEqual(PlanAnalyzer(broken_plan()).critical_path(), [])

    def test_serialization_roundtrip(self):
        a = PlanAnalyzer(default_plan())
        data = a.to_dict()
        restored = PlanAnalyzer.from_dict(data)
        self.assertEqual(restored.name, "部署流水线")
        self.assertEqual(len(restored.steps), 4)
        self.assertEqual(restored.steps[1].depends_on, ["checkout"])

    def test_depth(self):
        a = PlanAnalyzer(default_plan())
        self.assertEqual(a._depth("deploy"), 4)


if __name__ == "__main__":
    unittest.main()

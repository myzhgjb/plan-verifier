"""plan-verifier: Agent 执行计划的 DAG 校验与前置条件验证.

聚焦一个明确能力: 在 Agent 执行多步计划之前, 用 DAG 结构校验依赖关系,
检测环/悬空依赖/不可达步骤, 并在运行时验证每步的前置条件是否满足,
防止 Agent 在条件不具备时执行导致破坏性后果.

纯 Python 标准库实现, 无第三方依赖.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set


class StepStatus(Enum):
    PENDING = "pending"
    READY = "ready"
    DONE = "done"
    BLOCKED = "blocked"


class IssueLevel(Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass
class Issue:
    level: IssueLevel
    code: str
    message: str

    def __str__(self) -> str:
        return f"[{self.level.value.upper():7}] {self.code}: {self.message}"


@dataclass
class Step:
    """计划中的一个步骤."""

    id: str
    name: str
    depends_on: List[str] = field(default_factory=list)
    produces: List[str] = field(default_factory=list)
    requires: List[str] = field(default_factory=list)
    action: Optional[Callable[[], Any]] = None


@dataclass
class Plan:
    """一个执行计划: 步骤集合 + 入口."""

    name: str
    steps: List[Step]

    def step_map(self) -> Dict[str, Step]:
        return {s.id: s for s in self.steps}


class PlanValidator:
    """静态校验: 结构合法性."""

    def validate(self, plan: Plan) -> List[Issue]:
        issues: List[Issue] = []
        smap = plan.step_map()

        # 1. 重复 ID
        if len(smap) != len(plan.steps):
            issues.append(Issue(IssueLevel.ERROR, "DUP_ID", "存在重复的步骤 ID"))

        # 2. 悬空依赖
        for s in plan.steps:
            for dep in s.depends_on:
                if dep not in smap:
                    issues.append(Issue(IssueLevel.ERROR, "DANGLING_DEP",
                                        f"步骤 {s.id} 依赖不存在的步骤 {dep}"))
            if s.id in s.depends_on:
                issues.append(Issue(IssueLevel.ERROR, "SELF_DEP", f"步骤 {s.id} 依赖自身"))

        # 3. 环检测
        cycles = self._detect_cycles(plan)
        for cyc in cycles:
            issues.append(Issue(IssueLevel.ERROR, "CYCLE", f"检测到环: {' -> '.join(cyc)}"))

        # 4. 产出冲突 (同一产物被多步产出)
        producers: Dict[str, List[str]] = {}
        for s in plan.steps:
            for prod in s.produces:
                producers.setdefault(prod, []).append(s.id)
        for prod, ids in producers.items():
            if len(ids) > 1:
                issues.append(Issue(IssueLevel.WARNING, "PROD_CONFLICT",
                                    f"产物 {prod} 被多个步骤产出: {ids}"))

        # 5. 不可达步骤: 从入口(无前置依赖的步骤)出发沿依赖方向无法到达的步骤
        #    典型场景: 一组步骤形成孤立环, 与入口子图不连通
        roots = self._roots(plan)
        if not roots:
            issues.append(Issue(IssueLevel.ERROR, "NO_ROOT", "计划没有入口步骤"))
        else:
            reachable = self._reachable(plan, roots)
            for s in plan.steps:
                if s.id not in reachable and s.id not in [r for r in roots]:
                    issues.append(Issue(IssueLevel.WARNING, "UNREACHABLE",
                                        f"步骤 {s.id} 从入口不可达"))
        return issues

    def _roots(self, plan: Plan) -> List[str]:
        # 入口 = 没有任何前置依赖的步骤 (入度为 0)
        return [s.id for s in plan.steps if not s.depends_on]

    def _reachable(self, plan: Plan, roots: List[str]) -> Set[str]:
        smap = plan.step_map()
        seen: Set[str] = set()
        stack = list(roots)
        while stack:
            cur = stack.pop()
            if cur in seen or cur not in smap:
                continue
            seen.add(cur)
            for s in plan.steps:
                if cur in s.depends_on:
                    stack.append(s.id)
        return seen

    def _detect_cycles(self, plan: Plan) -> List[List[str]]:
        smap = plan.step_map()
        color: Dict[str, int] = {s.id: 0 for s in plan.steps}  # 0白 1灰 2黑
        cycles: List[List[str]] = []
        stack: List[str] = []

        def visit(node: str) -> None:
            color[node] = 1
            stack.append(node)
            for dep in smap[node].depends_on:
                if dep not in smap:
                    continue
                if color[dep] == 1:
                    idx = stack.index(dep)
                    cycles.append(stack[idx:] + [dep])
                elif color[dep] == 0:
                    visit(dep)
            stack.pop()
            color[node] = 2

        for s in plan.steps:
            if color[s.id] == 0:
                visit(s.id)
        return cycles


class PlanExecutor:
    """运行时执行: 拓扑序 + 前置条件验证."""

    def __init__(self, plan: Plan) -> None:
        self.plan = plan
        self.smap = plan.step_map()
        self.status: Dict[str, StepStatus] = {s.id: StepStatus.PENDING for s in plan.steps}
        self.artifacts: Set[str] = set()
        self._executed: List[str] = []
        self._skipped: List[str] = []

    def topological_order(self) -> List[str]:
        """Kahn 算法返回拓扑序; 有环时返回已可排序的部分."""
        indeg = {s.id: len([d for d in s.depends_on if d in self.smap]) for s in self.plan.steps}
        queue = [s.id for s in self.plan.steps if indeg[s.id] == 0]
        order: List[str] = []
        while queue:
            cur = queue.pop(0)
            order.append(cur)
            for s in self.plan.steps:
                if cur in s.depends_on:
                    indeg[s.id] -= 1
                    if indeg[s.id] == 0:
                        queue.append(s.id)
        return order

    def _deps_done(self, step: Step) -> bool:
        return all(self.status.get(d) == StepStatus.DONE for d in step.depends_on)

    def _preconditions_ok(self, step: Step) -> tuple[bool, str]:
        for req in step.requires:
            if req not in self.artifacts:
                return False, f"缺少前置产物 {req}"
        return True, ""

    def run(self) -> List[str]:
        """按拓扑序执行计划, 返回执行日志."""
        log: List[str] = [f"执行计划: {self.plan.name}", "=" * 62]
        for sid in self.topological_order():
            step = self.smap[sid]
            if not self._deps_done(step):
                self.status[sid] = StepStatus.BLOCKED
                log.append(f"[BLOCKED] {sid} ({step.name}): 依赖步骤未完成")
                self._skipped.append(sid)
                continue
            ok, reason = self._preconditions_ok(step)
            if not ok:
                self.status[sid] = StepStatus.BLOCKED
                log.append(f"[BLOCKED] {sid} ({step.name}): {reason}")
                self._skipped.append(sid)
                continue
            # 模拟执行: 调用 action (若有), 否则视为成功
            if step.action is not None:
                step.action()
            self.status[sid] = StepStatus.DONE
            self.artifacts.update(step.produces)
            self._executed.append(sid)
            log.append(f"[DONE]    {sid} ({step.name}): 完成, 产出 {step.produces}")
        log.append("=" * 62)
        log.append(f"完成 {len(self._executed)} 步, 阻塞 {len(self._skipped)} 步")
        log.append(f"最终产物: {sorted(self.artifacts)}")
        return log

    def executed(self) -> List[str]:
        return list(self._executed)

    def skipped(self) -> List[str]:
        return list(self._skipped)


class PlanAnalyzer:
    """计划分析器: 并行度、关键路径、序列化."""

    def __init__(self, plan: Plan) -> None:
        self.plan = plan
        self.smap = plan.step_map()

    def parallel_groups(self) -> List[List[str]]:
        """按拓扑层级分组, 同层步骤可并行执行."""
        indeg = {s.id: len([d for d in s.depends_on if d in self.smap]) for s in self.plan.steps}
        layers: List[List[str]] = []
        remaining = set(indeg)
        while remaining:
            layer = sorted([s for s in remaining if indeg[s] == 0])
            if not layer:
                break  # 环, 剩余无法分层
            layers.append(layer)
            for sid in layer:
                remaining.discard(sid)
                for s in self.plan.steps:
                    if sid in s.depends_on:
                        indeg[s.id] -= 1
        return layers

    def critical_path(self) -> List[str]:
        """关键路径: 层级最多的依赖链 (简化为取最后一层往回追溯)."""
        if self.plan.steps and any(i.code == "CYCLE" for i in PlanValidator().validate(self.plan)):
            return []
        layers = self.parallel_groups()
        if not layers:
            return []
        # 从最后一层任选一个终点, 回溯其最长依赖链
        end = layers[-1][0]
        path: List[str] = []
        cur = end
        while cur:
            path.insert(0, cur)
            step = self.smap[cur]
            deps = [d for d in step.depends_on if d in self.smap]
            cur = max(deps, key=lambda d: self._depth(d)) if deps else ""
        return path

    def _depth(self, sid: str, seen: Optional[Set[str]] = None) -> int:
        seen = seen or set()
        if sid in seen:
            return 0
        seen.add(sid)
        deps = [d for d in self.smap[sid].depends_on if d in self.smap]
        return 1 + max((self._depth(d, seen) for d in deps), default=0)

    def max_parallelism(self) -> int:
        groups = self.parallel_groups()
        return max((len(g) for g in groups), default=0)

    def to_dict(self) -> Dict[str, Any]:
        """序列化计划为字典, 便于存储或传输."""
        return {
            "name": self.plan.name,
            "steps": [
                {"id": s.id, "name": s.name, "depends_on": s.depends_on,
                 "produces": s.produces, "requires": s.requires}
                for s in self.plan.steps
            ],
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> Plan:
        """从字典反序列化计划."""
        return Plan(data["name"], [Step(**s) for s in data["steps"]])


def default_plan() -> Plan:
    """构造演示用计划: 合规的部署流水线."""
    return Plan("部署流水线", [
        Step("checkout", "拉取代码", produces=["source"]),
        Step("build", "构建镜像", depends_on=["checkout"], requires=["source"], produces=["image"]),
        Step("test", "运行测试", depends_on=["build"], requires=["image"], produces=["test_report"]),
        Step("deploy", "部署生产", depends_on=["test"], requires=["test_report"], produces=["deployed"]),
    ])


def broken_plan() -> Plan:
    """构造一个含环 + 悬空依赖的坏计划, 用于演示校验器."""
    return Plan("坏计划", [
        Step("a", "步骤A", depends_on=["c"]),
        Step("b", "步骤B", depends_on=["a"], produces=["x"]),
        Step("c", "步骤C", depends_on=["b"]),
        Step("d", "步骤D", depends_on=["ghost"]),
    ])


def demo() -> str:
    """运行一段可复现的演示, 返回打印文本."""
    lines: List[str] = []
    lines.append("=" * 62)
    lines.append("plan-verifier 演示: 计划 DAG 校验 + 前置条件验证")
    lines.append("=" * 62)

    validator = PlanValidator()

    lines.append("--- 场景 1: 校验合规计划 ---")
    good = default_plan()
    issues = validator.validate(good)
    if issues:
        for i in issues:
            lines.append("  " + str(i))
    else:
        lines.append("  校验通过: 无结构问题")
    lines.append("  拓扑序: " + " -> ".join(PlanExecutor(good).topological_order()))

    lines.append("")
    lines.append("--- 场景 2: 执行合规计划 ---")
    ex = PlanExecutor(good)
    for ln in ex.run():
        lines.append(ln)

    lines.append("")
    lines.append("--- 场景 3: 校验坏计划 (环 + 悬空依赖) ---")
    bad = broken_plan()
    for i in validator.validate(bad):
        lines.append("  " + str(i))

    lines.append("")
    lines.append("--- 场景 4: 前置条件缺失导致阻塞 ---")
    blocked = Plan("缺前置", [
        Step("init", "初始化", produces=["cfg"]),
        Step("apply", "应用配置", depends_on=["init"], requires=["secret", "cfg"], produces=["applied"]),
    ])
    for ln in PlanExecutor(blocked).run():
        lines.append(ln)

    lines.append("=" * 62)
    lines.append("--- 场景 5: 计划分析 (并行度 / 关键路径) ---")
    analyzer = PlanAnalyzer(default_plan())
    lines.append("  并行层级: " + str(analyzer.parallel_groups()))
    lines.append("  关键路径: " + " -> ".join(analyzer.critical_path()))
    lines.append("  最大并行度: " + str(analyzer.max_parallelism()))
    restored = PlanAnalyzer.from_dict(analyzer.to_dict())
    lines.append(f"  序列化往返: {restored.name}, {len(restored.steps)} 步")
    lines.append("=" * 62)
    return "\n".join(lines)


if __name__ == "__main__":
    print(demo())

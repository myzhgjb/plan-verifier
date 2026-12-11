# plan-verifier — Agent 执行计划的 DAG 校验与前置条件验证

## 1. 项目介绍

Agent 做多步规划（planning）时，生成的计划可能暗藏致命缺陷：步骤间成环、依赖不存在的步骤、产物被重复定义、或者在条件不具备时贸然执行破坏性操作。plan-verifier 聚焦"执行前的双重校验"：静态校验计划 DAG 的结构合法性（环/悬空依赖/不可达/产物冲突），运行时按拓扑序验证每步前置条件是否满足，不满足就阻塞而非执行。纯 Python 标准库实现，零第三方依赖。

**参考项目**：[crewAIInc/crewAI](https://github.com/crewAIInc/crewAI) —— 角色分工型多 Agent 框架，提供 Crew（自主协作）与 Flow（事件驱动确定性工作流）两种范式。本项目从中汲取"确定性工作流需要显式结构与校验"的理念，但完全重写为一个零依赖的计划校验单点组件，不复用其代码。

## 2. 核心架构

```
        Plan (步骤 + 依赖 + 产物 + 前置条件)
                │
      ┌─────────┴─────────┐
      ▼                   ▼
 PlanValidator        PlanExecutor
 静态结构校验          运行时验证
 ├ 重复 ID             ├ Kahn 拓扑序
 ├ 悬空依赖            ├ 依赖完成检查
 ├ 自依赖 / 环检测      ├ 前置产物检查 (requires)
 ├ 不可达步骤          └ 满足才执行, 否则 BLOCKED
 └ 产物冲突
      │                   │
      ▼                   ▼
  List[Issue]       执行日志 + 步骤状态 + 最终产物
```

关键设计取舍：
- **静动分离**：结构问题（环、悬空）在执行前一次性查出；前置条件（产物是否就绪）在执行时逐步验证，两类错误不混淆。
- **阻塞而非降级**：前置条件不满足时标记 BLOCKED 并跳过，不猜测、不强行执行，适合部署/数据迁移等高风险场景。
- **Kahn 拓扑序**：用入度队列保证依赖顺序，环存在时返回可排序的部分（而非死循环）。

## 3. 目录结构

```
plan-verifier/
├── src/
│   ├── __init__.py
│   └── plan_verifier.py   # 全部核心实现 (~250 行)
├── tests/
│   ├── __init__.py
│   ├── test_plan_verifier.py # 18 项 unittest 断言
│   └── make_screenshots.py
├── screenshots/
│   ├── 01-demo-output.png
│   └── 02-test-result.png
├── README.md
└── .gitignore
```

## 4. 运行过程（真实实测输出）

测试：
```bash
$ python -m unittest discover -s tests
Ran 18 tests in 0.001s
OK
```

Demo（节选）：
```bash
$ python src/plan_verifier.py
==============================================================
plan-verifier 演示: 计划 DAG 校验 + 前置条件验证
==============================================================
--- 场景 1: 校验合规计划 ---
  校验通过: 无结构问题
  拓扑序: checkout -> build -> test -> deploy

--- 场景 2: 执行合规计划 ---
[DONE]    checkout (拉取代码): 完成, 产出 ['source']
[DONE]    build (构建镜像): 完成, 产出 ['image']
[DONE]    test (运行测试): 完成, 产出 ['test_report']
[DONE]    deploy (部署生产): 完成, 产出 ['deployed']
完成 4 步, 阻塞 0 步
最终产物: ['deployed', 'image', 'source', 'test_report']

--- 场景 3: 校验坏计划 (环 + 悬空依赖) ---
  [ERROR  ] DANGLING_DEP: 步骤 d 依赖不存在的步骤 ghost
  [ERROR  ] CYCLE: 检测到环: a -> c -> b -> a

--- 场景 4: 前置条件缺失导致阻塞 ---
[DONE]    init (初始化): 完成, 产出 ['cfg']
[BLOCKED] apply (应用配置): 缺少前置产物 secret
完成 1 步, 阻塞 1 步
```

## 5. 截图说明

- `screenshots/01-demo-output.png`：4 组场景真实输出，含校验、执行、环检测、前置条件阻塞。
- `screenshots/02-test-result.png`：`python -m unittest discover -s tests` 的真实结果。

## 6. 与参考项目的差距 + 许可

CrewAI 是完整的多 Agent 自动化框架，支持角色定义、任务分工、Flow 事件驱动、人工输入与 checkpoint。本项目刻意做减法：
- **只校验不编排**：不涉及角色、任务分配或 LLM 调用，专注计划结构校验。
- **无持久化状态**：执行状态在内存，进程结束即丢失，无 checkpoint 恢复。
- **前置条件简化**：`requires` 只检查产物集合，不支持复杂布尔表达式。

适合做 Agent 计划校验的教学样例或高风险操作的安全前置门禁。

**许可证**：MIT License.

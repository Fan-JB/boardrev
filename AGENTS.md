# AGENTS.md · BoardRev 协作规则

本项目由多支 AI Agent 协同开发。**任何 Agent 开工前先读这一页，再读 `team/README.md`。**

## 三条铁律

1. **不在 main 上直接改代码。** 每个任务在自己的 worktree（`.worktrees/<ID>/`）里做。
2. **判定权归机器。** 完成与否只看 `python scripts/team.py check <ID>` 的退出码，不看任何 Agent 的自我评价。
3. **不碰冻结区。** `tests/cases/*/expected/**`、`tests/cases/*/input/**`、`vendor/**`、`team/tasks/**` 一律不修改。测试红了改实现，不改断言。

## 你被分配了任务时

```bash
cat team/tasks/<ID>.brief.md          # 你的任务契约
python scripts/team.py check <ID>     # 现状
```

只改 brief 里 `allow` 列出的文件。做完跑 `check`，全绿再写回执：

```bash
python scripts/team.py receipt <ID> --role builder --result pass --note "..."
```

## 你想扩大范围时

不要自己扩。写 `blocked` 回执说明缺什么，让 Planner 重新切任务。越界改动会被 `scope` 闸门直接拦下。

## 项目背景

BoardRev 是面向开源硬件工程的 AI 设计副驾：读懂现有工程、响应需求变更、过电气规则自检。
核心约束：**零第三方运行时依赖**（`dependencies = []`）、三条入口（CLI / MCP / 桌面）保持兼容、生成的工程必须能被嘉立创 EDA 专业版打开。

验证基线（改动前后都应成立）：

```bash
python -m unittest discover -s tests -p "test_*.py"   # 149 tests, OK
python scripts/reproduce.py --strict                  # 三个案例全部通过
```

## 历史教训（别再犯）

案例二三轮返修的三个阻塞问题——输出目录覆盖输入、18 器件工程被当作合法基线、J1 引脚对换但网络名不变——**全部由人工造反例发现，149 个单测无一命中**。凡是涉及输入校验、路径、退出码的改动，必须带反例证据（`team.py adversary` 登记）。

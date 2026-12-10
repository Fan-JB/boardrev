# BoardRev AI 开发团队

一支**以仓库文件为协议**的多 Agent 团队。平台（Orca / Claude Code / DSH）只负责跑和看，协作规则不依赖任何一家客户端。

## 为什么不是「多开几个 Agent」

多个 Agent 同时改一个仓库，不做约束只会更快地互相踩。这里靠五条不变量把「协作」变成可判定的事：

| # | 不变量 | 怎么保证 |
| --- | --- | --- |
| 1 | 一个任务 = 一份契约 = 一个 worktree = 一个分支 | `team.py new <ID> --worktree` |
| 2 | 判定权归机器，不归 Agent 的自我评价 | `team.py check` 的退出码是唯一结论 |
| 3 | 不许改测试/基准/契约来「让测试通过」 | 冻结区检查，碰了直接 FAIL |
| 4 | 改动不得越界 | 改动文件必须 ⊆ 契约里的 `allow` |
| 5 | 红队独立于实现者 | `needs: [adversary]`，证据单独存放在 `out/team/<ID>/adversary/` |

第 3、4 条是这套东西的全部价值。没有它们，Agent 团队只是「更快的自我欺骗」。

## 四个角色

| 角色 | 只做一件事 | 不许做 | 产出 |
| --- | --- | --- | --- |
| **Planner** | 把需求/缺陷拆成可机械验收的契约 | 写产品代码 | `team/tasks/<ID>.json` + `.brief.md` |
| **Builder** | 在分配到的 worktree 里实现到闸门全绿 | 改契约、改测试、扩 allow | `team/receipts/<ID>-builder.md` |
| **Adversary** | 找到「看起来通过了其实没通过」的输入 | 改生产代码 | `out/team/<ID>/adversary/E-*.json` + 日志 |
| **Reviewer** | 独立复跑闸门并给 PASS/FAIL | 改任何代码 | `team/receipts/<ID>-reviewer.md` |

角色提示词在 `roles/`，直接粘进 Orca 的对应 tab。

## 一轮怎么走

```
需求 / 缺陷 / 上一轮 FAIL
        │
        ▼
   Planner ──写契约──▶ team/tasks/T-001.json
        │                    │
        │                    ▼
        │            Builder 在 .worktrees/T-001 实现
        │                    │  自检 team.py check
        │                    ▼
        │            Adversary 造反例（只读，独立 worktree）
        │                    │  team.py adversary 登记
        │                    ▼
        └──── FAIL ◀──  Reviewer 独立跑 check + 读 diff ──▶ PASS ──▶ 合入
                             │
                             └── 失败项写回回执，回到 Planner 拆下一轮
```

## 命令

```bash
python scripts/team.py doctor                 # 环境自检 + 基线体检
python scripts/team.py new T-002 \
    --title "..." --why "..." \
    --allow "src/boardrev/revise.py" --allow "tests/test_revise.py" \
    --needs adversary --min-tests 149 --worktree
python scripts/team.py check T-002            # 退出码 0 = 全绿
python scripts/team.py status --write         # 看板写进 team/STATE.md
python scripts/team.py receipt T-002 --role builder --result pass --note "..."
python scripts/team.py adversary T-002 --claim "..." --cmd "..." --exit-code 1 --log out/xxx.log
```

## 六道闸门

| 闸门 | 查什么 | 失败意味着 |
| --- | --- | --- |
| `contract` | allow / verify / frozen 是否完整 | 任务不可判定，退回 Planner |
| `tests` | unittest 全绿，且用例数不低于下限 | 有回归，或测试被删 |
| `cases` | 三案例严格复跑全通过、无跳过 | 真实行为坏了，或环境没就绪 |
| `scope` | 改动文件 ⊆ allow | 越界改动，可能顺手改了别的东西 |
| `frozen` | 没碰测试基准/案例输入/契约 | 在改考卷而不是答题 |
| `adversary` | 每条反例都被正确拒绝（非零退出） | 边界没验证，别合 |

每次 `check` 都把结果落到 `out/team/<ID>/gate-<时间戳>.json`，评审和复盘只认这个。

## 目录

```
team/
  README.md            本文件：协议
  roles/               四个角色的提示词（粘进 Orca tab）
  tasks/<ID>.json      机读契约（唯一事实来源）
  tasks/<ID>.brief.md  自动生成的执行概要（给 Agent 读）
  receipts/<ID>-*.md   各角色回执
  STATE.md             看板（team.py status --write 生成）
out/team/<ID>/         闸门证据、反例日志（git 忽略）
.worktrees/<ID>/       每个任务的隔离工作区（git 忽略）
```

## 不许做的事

- 不许在 main 上直接改代码等闸门——闸门只对 worktree 有意义。
- 不许 Builder 为了让 `scope` 通过去改 JSON 里的 `allow`（契约在冻结区）。
- 不许把「我看了一眼没问题」写进回执当结论——回执必须带命令和退出码。
- 不许两个 Builder 同时改同一个 worktree。

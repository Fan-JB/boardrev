# 团队 × Orca 接入手册

> 一句话：**Orca 负责「跑、隔离、看」，协议在仓库里（`team/`）。** Orca 哪天不能用，换回终端里开四个窗口，流程一点不变。

## 0. 当前机器状态（已核实）

| 项 | 状态 |
| --- | --- |
| Orca | **未安装**（`orca` 不在 PATH，`%LOCALAPPDATA%\Programs\orca` 不存在） |
| Python | 3.14.4 ✅ |
| Node | v22.15.0 ✅ |
| 官方 EDA 工具 | 在（`vendor/easyeda-eprj3-skill/scripts/build.js`）✅ |
| 可用编码 Agent | 只检测到 `claude`（`%APPDATA%\npm\claude.ps1`）；`codex`/`dsh`/`kimi`/`grok`/`gemini`/`opencode`/`qwen` 均不在 PATH |
| 基线 | 149 tests OK；3 个案例全部通过 |

**所以第一步不是配 Orca，是把多模型这条补上。** 只有一个模型时，Builder 和 Reviewer 的盲区完全重合，闸门里唯一有价值的人工判断就没了。

## 1. 装 Orca

主入口是 releases 页（本机用 HEAD 请求直接命中 `latest/download/orca-windows-setup.exe` 时超时，没验证成功，所以别把那条直链当唯一路径）：

- https://github.com/stablyai/orca/releases/latest —— 下 `orca-windows-setup.exe`
- 或官网 https://orca.dev/download

装完**先锁版本**：Orca 自述「每天发版」，1.25 万个 open issue 里相当一部分是快速迭代造成的。在你跑通第一轮之前不要升级。

## 2. 四个 tab 怎么摆

关键点：**不要让四个角色共用同一个工作目录**。否则 `scope` 闸门查的是混在一起的改动，等于没查。

| Tab | 角色提示词 | 工作目录 | 权限 | 用哪个模型 |
| --- | --- | --- | --- | --- |
| 1 | `team/roles/planner.md` | 仓库根 | 只写 `team/tasks/` | 最强推理模型（规划错一步，后面全废） |
| 2 | `team/roles/builder.md` | `.worktrees/T-00X` | 可写，限 `allow` | 编码最强的模型 |
| 3 | `team/roles/adversary.md` | 仓库根或独立 worktree | 只读代码，只写 `out/team/` | **必须和 Tab 2 不同源** |
| 4 | `team/roles/reviewer.md` | `.worktrees/T-00X` | 只读 | 和 Tab 2 不同源，且要能跑命令 |

模型分工的原则只有一条：**Builder 和 Reviewer 不能是同一个模型**。同源模型会用同样的方式误读同一段代码，评审就变成了复读。

## 3. 开一个任务的完整动作

```powershell
# ① Planner（Tab 1）：出契约 + 开 worktree
python scripts/team.py new T-001 `
  --title "reproduce.py 增加 --json 机器可读输出" `
  --why "闸门现在靠解析中文文本判断案例是否通过，文案一改就误判" `
  --allow "scripts/reproduce.py" --allow "tests/test_bench.py" `
  --needs adversary --min-tests 149 --worktree

# ② Builder（Tab 2）：进 worktree 干活
cd .worktrees/T-001
#   把 team/tasks/T-001.brief.md 全文贴给它，只做这一个
python scripts/team.py check T-001        # 自己跑到全绿

# ③ Adversary（Tab 3）：造反例、登记
python scripts/team.py adversary T-001 --claim "..." --cmd "..." --exit-code 1 --log out\team\T-001\adversary\E-1.log

# ④ Reviewer（Tab 4）：独立复跑
python scripts/team.py check T-001
python scripts/team.py receipt T-001 --role reviewer --result pass --note "VERDICT: PASS ..."

# ⑤ 合入（人来按最后一个键）
git checkout deepseek-case02
git merge --no-ff team/T-001
```

`check` 会自动去 `.worktrees/T-001` 里查。如果 Orca 自己建的 worktree 在别处（它常放在 `.claude/worktrees/`），显式指路：`team.py check T-001 --cwd <那个路径>`。

## 4. 交接靠文件，不靠 tab 之间聊天

- 契约：`team/tasks/T-001.json`（唯一事实来源）+ `.brief.md`（给 Agent 读）
- 回执：`team/receipts/T-001-builder.md`、`-reviewer.md`、`-adversary.md`
- 证据：`out/team/T-001/gate-*.json`、`out/team/T-001/adversary/E-*.json`

**不要在 Orca 里让 Builder 直接跟 Reviewer 对话。** 一旦开始聊天，判定就会被人情和措辞污染——两个 Agent 会迅速达成「都挺辛苦的，算过了」的共识。让它们只通过 `check` 的退出码交流。

## 5. 五个坑（提前知道能省一天）

1. **在 main 上跑 Builder。** `scope` 会把仓库里已有的未提交改动算进来，全红。永远在 worktree 里跑。
2. **改测试让闸门变绿。** `frozen` 会拦下 `tests/cases/*/expected/**`，但 `tests/test_*.py` 不在冻结区（它必须是可改的）。所以 `--min-tests 149` 是第二道锁：删测试会掉到下限以下。
3. **Orca 的自动提交。** 部分版本会在 agent 结束时自动 commit。合入前用 `git log` 确认分支上没有你不知情的提交。
4. **多个 tab 抢同一个端口/同一个 `out/`。** 产物一律写进 `out/team/<ID>/`，不要共用 `out/case02/`。
5. **把 `blocked` 当失败。** 卡住时的正确动作是写 `blocked` 回执让 Planner 拆任务，不是原地反复重试到超时。

## 6. 关于 DSH

DeepSeek Harness 在 Orca 的支持列表里，但本机没有可用的 `dsh` 命令（GUI 版）。两条路：

- 在 Orca 里把 DSH 当成「自定义 CLI agent」接入（需要先确认 DSH 的启动命令）；
- 或者干脆让 Orca 只跑 Claude/Codex，DSH 继续用它自己的 GUI 当 Planner 或 Reviewer——**协议在仓库里，不在客户端里，混用完全没问题**。

后者更省事，也顺带满足了「Builder 与 Reviewer 不同源」。

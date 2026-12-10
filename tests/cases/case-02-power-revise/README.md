# 案例二 · 电源改版（USB-C 供电 → USB-C 充电 + 锂电供电）

## 目的

验证"改版"这一层：给它一块现成的 USB-C 供电池和一句变更需求，它能不能只给电源段动刀，其余部分原样保留，并把"动了哪里、影响哪些网络"写成一份能核对的清单。

案例一考的是"读懂"，这一案考的是"改准"。两者用同一套规则层与同一个块库。

## 输入

| 文件 | 内容 |
|---|---|
| `inputs/before.json` | 改版前：USB-C 供电池（4 个器件，网络 VBUS / GND / CC1 / CC2），成本上限 25 元 |
| `inputs/after.json` | 改版后：USB-C 充电 + 锂电供电，电池 1000mAh、待机 7 天，成本上限 45 元 |
| `inputs/rails.json` | 电压标注（VBUS 4.5~5.5V、GND 0V），改版前后两块板共用；账本的电源域从这里来 |

`revise` 的入口是**两份需求 IR**，`revise-project` 的入口是**已有工程 + 改版后 IR**。差额那一侧为什么还在：`reader.py` 给的是网表，给不出"这块板原本想做什么"，所以"改版前想做什么"仍然要一份 IR；但"改版前实际连成什么样"现在直接来自盘上的工程，不再由 `before.json` 重建一个前版来冒充。影响面算法的说明见 `docs/影响面计算.md`。

改后的供电方式选 `both` 而不是纯 `liion`，因为纯锂电既没有充电入口、也没有 Type-C 口，工程上不成立。`both` 是"保留 USB-C 充电，增加锂电供电"，也是现实里最常见的改法。

## 命令

在仓库根目录执行（需要官方 easyeda-eprj3-skill；没有就加 `--design-only`）：

```bat
python -m boardrev.cli revise ^
  --before tests\cases\case-02-power-revise\inputs\before.json ^
  --after  tests\cases\case-02-power-revise\inputs\after.json ^
  --out    tests\cases\case-02-power-revise\actual ^
  --name   boardrev ^
  --rails  tests\cases\case-02-power-revise\inputs\rails.json ^
  --lock   "CC1,CC2" ^
  --interface "usb=CC1,CC2"
```

`--lock` 与 `--interface` 是账本要锁的东西：CC1/CC2 是 Type-C 的受电识别网络，改版必须原样保留。不给这三个参数也能改版，但报告里会写明"没有核对账本"。

### 工程入口：直接拿已有工程改版

上面那条的入口是两份 IR。要让**已有的 `.eprj3` 工程**参与输入校验与约束核对，用 `revise-project`：改版前那一侧直接读盘上的工程，账本从它抽出；改版后再从输入、输出两个工程各自重读网表来核对。

```bat
python -m boardrev.cli revise-project ^
  --project tests\cases\case-02-power-revise\actual\before\boardrev ^
  --after   tests\cases\case-02-power-revise\inputs\after.json ^
  --out     out\case02\pilot ^
  --name    boardrev ^
  --rails   tests\cases\case-02-power-revise\inputs\rails.json ^
  --lock    "CC1,CC2" ^
  --interface "usb=CC1,CC2"
```

输入工程要先生成：跑一次 `python scripts/reproduce.py` 会产出 `actual/before/boardrev`。

与 `revise` 的差别：

- **没有 `--before`**：改版前那一侧只有 `--project` 一个来源，不从 IR 重建一个前版工程来冒充当用户输入；
- **输入校验**：点名的锁定网络、接口网络、电压标注里的网络必须在输入工程里真的存在；缺哪条就点名停下，不产出任何工程；
- **端点核对**：CC1、CC2 的端点集合（位号 + 引脚）从两个工程各自重读后逐条比对，结果写进 `工程改版报告.md`；
- **输入工程全程只读**：运行前后各算一次目录指纹（`reader.project_digest`），两次不同就报错；`--out` 落在输入工程里面直接拒绝；
- **产物**：`design.json`、改版后的工程、`ledger.json`、`工程改版报告.md`——没有 `change-plan.json`，原因见已知限制 5。


## 预期输出

`actual/` 下六个产物：

| 产物 | 说明 |
|---|---|
| `change-plan.json` | 变更计划：块级增删、字段差异、影响面、位号保留率 |
| `变更报告.md` | 给人看的版本：改了什么、哪些网络变了、账本核对结果、哪些项没有验证 |
| `ledger.json` | 改版前从工程抽出的约束账本（电源域、锁定网络、关键接口） |
| `design.json` | 改版后的电路定义（IR → 块 → design） |
| `boardrev/` | 改版后的 `.eprj3` 工程，可用 easyeda-viewer 或客户端打开 |
| `before/` | 为抽账本而生成的改版前工程（同一份 IR 构建），可与 `boardrev/` 对照 |

`expected/` 存的是三个文本产物（`change-plan.json`、`变更报告.md`、`ledger.json`），与实际运行结果逐字节比对。

`boardrev/`、`before/` 与 `build.json` 不入库：官方 `build.js` 每次重建都会写入新的 UUID / 时间戳，同一份输入跑两次，这三个产物的字节就不一样了（实测：`design.json` 稳定，工程文件不稳定）。它们留在本机供打开查看，需要时用上面的命令重新生成；能逐字节比对的是文本那几样。

关键数字：

- 新增块 `power.liion`，删除块无，保留块 `power.usb_c`
- 保留块的 GND / VBUS 与新增块相连 → 标记为"保留，复核共享网络"
- 位号保留 4 / 4，保留率 100%（J1、C1、R1、R2 原样不动）
- 网表：新增 13 个网络、消失 0 个、引脚变化 2 个（GND、VBUS）、不变 2 个（CC1、CC2）
- 约束账本：电源域 2 个（GND、VBUS）、锁定网络 2 个（CC1、CC2）、接口 1 个（usb），**违反 0 条**；工程级位号保留率 4 / 4 = 100%
- 官方四道门：validate / erc / intent 全 0 错，lint 100

## 判定标准

- [ ] `change-plan.json` 明确列出新增块、删除块、保留块，保留块标出共享网络
- [ ] 位号保留率 ≥ 90%（本例 100%）
- [ ] 网表差异能逐条对上：GND 多了保护与充电块的地脚，VBUS 多了 TP4056 的 VCC/CE 与 C2
- [ ] 改版后的工程能构建，四道门 0 错、lint 100
- [ ] 约束账本 0 违反：电源域 VBUS/GND 还在、器件没少；锁定网络 CC1/CC2 的引脚集合一模一样
- [ ] `ledger.json` 与报告里的账本条目对得上（2 个电源域、2 个锁定网络、1 个接口）
- [ ] 反例能复现：把 `--after` 换成 `examples/liion_ir.json` 再跑，锁定与接口核对必须报出 CC1/CC2，退出码 1
- [ ] 报告里"没有验证的项"不是空的，且逐条说清为什么
- [ ] 同一对输入重跑，`change-plan.json`、`变更报告.md`、`ledger.json` 逐字节一致
- [ ] 工程入口：命令明确传入已有工程，输入工程运行前后目录指纹一致，改版工程与报告写在新目录
- [ ] 工程入口：CC1、CC2 的端点集合（位号 + 引脚）在输入、输出两个工程里一致
- [ ] 工程入口反例：输入工程缺 CC2 时退出码 1 并点名 CC2，不产出工程
- [ ] 工程入口反例：`--out` 用输入的父目录、`--name` 等于输入目录名时退出码非零，输入逐个文件哈希不变，且未调用构建
- [ ] 工程入口反例：把 18 器件的改版工程当输入时退出码非零，构建前就报出与基线的差异，不生成改版工程
- [ ] 工程入口反例：只对换 J1 的一对 GND/VBUS 引脚编号（CC1/CC2 一动不动）时退出码非零，报出具体端点差异，不生成改版工程
- [ ] 工程入口反例：`--after` 用原始 USB-C 目标（`before.json`）或纯锂电目标时退出码非零，不生成改版工程

「报告里没有验证的项」那一条是重点：改版报告最容易变成"全部通过"的自夸。铜皮没保留、电池选型没算、账本只锁了点名的三样东西——这三件事必须自己写出来，而不是等评审问。反例那几条同样重要：一个从不报错的检查等于没有检查，反例必须能跑出违反。

注：`--after examples/liion_ir.json` 那条"报出 6 条违反"的反例属于**旧 IR 入口**（`revise`），它不受目标范围限制；工程入口会把纯锂电目标直接判为越界，两边口径不同，别混用。

## 运行记录

### 2026-12-09 返修二轮（端点级基线 + 目标范围）

- 端点级基线：只对换 J1 的 GND/VBUS 引脚编号（器件、网络、CC1/CC2 全不动）后，命令退出码 1，报出 `GND 端点：少了 J1-GND#A1B12；多了 J1-GND#A4B9` 与 `VBUS 端点：少了 J1-VBUS#A4B9；多了 J1-VBUS#A1B12`，未生成改版工程
- 目标范围：`--after inputs/before.json`（原始 USB-C）退出码 1；`--after examples/liion_ir.json` 也退出码 1（上一轮它是 6 条违反，现在更早被判为越界）
- 成功样例仍为 0：CC1/CC2 两侧一致、账本 0 违反、`ledger.json` 与 `expected/` 逐字节一致、输入 4 个文件哈希不变
- 回归：三案例严格复跑通过；单测 148 → 149 项全过

### 2026-12-09 返修（覆盖输入 + 窄范围校验）

- 覆盖输入：`--out` 指输入父目录、`--name` 与输入目录同名时，命令在写任何文件前退出码 1；输入 4 个文件哈希逐个不变；父目录没有多出 `design.json`/`build.json`（构建未调用）
- 窄范围：把 18 器件的改版工程当输入、只锁 CC1/CC2，退出码 1，构建前报出「多出器件 14 个 / 多出网络 12 条 / GND、VBUS 上的器件不对」，未生成改版工程
- 成功样例与四个锁定反例退出码不变（0 / 1 / 1 / 1 / 1）；三案例严格复跑通过；单测 148 项全过

### 2026-12-09 工程入口首跑（`revise-project`）

- 执行环境：Windows + DeepSeek Harness；Python 3.14；Node 22；官方 eprj3-skill（`acb1ed3`）
- 输入：案例二首跑生成的 `actual/before/boardrev`（4 个文件），不再用 `before.json` 重建前版
- 成功样例：退出码 0；CC1 `J1-CC1、R1-1`、CC2 `J1-CC2、R2-1` 两侧一致；账本 0 违反、位号保留率 4/4；`ledger.json` 与 `expected/ledger.json` 逐字节一致
- 输入工程完整性：运行前后目录指纹相同（数值见 `交接/02-执行回执.md`）
- 反例：缺 CC2 的输入工程 → 退出码 1 并点名 CC2，且不产出工程；`--lock "CC1,CC2,VBUS"` → `VBUS` 端点多 `C2-1、U2-CE、U2-VCC`，退出码 1；`--after examples/liion_ir.json` → CC1/CC2 全丢，6 条违反，退出码 1
- 回归：`python scripts/reproduce.py --strict` 三个案例仍全部通过；`python -m unittest discover -s tests` 141 项全过

### 2026-12-08 首跑（含账本核对）

- 执行环境：桌面 App 的 Linux 沙箱；官方 eprj3-skill（`acb1ed3`）；Node 22
- 命令：见上（五个参数齐全，未加 `--design-only`）
- 结果：没有调模型，输入是现成 IR；四道门全 0 错、lint 100；账本核对 0 违反；工程级保留率 4/4
- 产物与 `expected/` 逐字节一致；同一命令重跑，三个文本产物逐字节不变
- 反例：`--after examples/liion_ir.json` 时报出 6 条违反（GND/VBUS 少器件、CC1/CC2 被删、接口丢网络），退出码 1
- 未验证项 3 条，见报告

### 2026-12-07 首跑（无账本，已被上面这版取代）

当天只做到"改版工程 + 网表对比"，报告里把"账本未核对"列在未验证项；12-08 接上账本后重跑，产物覆盖为现在这版。

## 已知限制

1. **不做 in-place 修改。** 产出是一个新工程，原板的坐标、铜皮、封装不保留。in-place 改版要调客户端 API（`sch_SourcePrimitiveComponent.remove/replace`），登记在 HANDOFF 的 Claude Code 任务里。
2. **外设变化直接拒绝。** 块库只有电源块，改外设等于凭空造电路；`revise` 会抛 `UnsupportedChange`，不会产出半成品。
3. **账本只锁点名的网络。** 本次锁了电源域 VBUS/GND 与 CC1/CC2；新增的 VBAT、VDD_DW 等不在核对范围——没锁不等于没改。故意不自动锁全板：VBUS/GND 这类网络本来就要变，自动全锁会把正常改版判成违反。
4. **工程入口的输入必须是 `power.usb_c` 那一条基线。** 校验比的是结构：器件集合、网络集合、**每条网络的端点集合（位号 + 引脚）**，全部从块库 `FRAGMENTS["power.usb_c"]` 派生（不在别处另抄一份）；引脚表示走 `reader.pin_label`，与读工程是同一个函数。对不上就在**构建之前**停下并列出差异。只比"哪几个器件挂在这条网络上"不够：把 J1 的一对 GND/VBUS 引脚编号对调，器件与网络丝毫不变，端点却已经换了一对（`GND#A1B12` ↔ `GND#A4B9`）。这条限制是刻意的——只锁 CC1/CC2 时，一块 18 器件的改版板也能"通过"：CC1/CC2 确实还在，可它是把板子从 18 个器件缩成 4 个，那不是保留约束。它仍然不做语义判断（读不出"这块板原本想做什么"），只做结构比对。
5. **工程入口不产出变更计划。** `change-plan.json` 依赖两份 IR 的对比（块级增删、字段差异）。工程入口没有"改版前 IR"，硬凑只能拿 `before.json` 重建前版——正是本轮要避免的事。工程入口的产物是改版工程 + 约束账本 + 工程改版报告。
6. **工程入口必须真正构建。** 没有 `--design-only`：账本和端点核对都要读改版后的工程，只写 `design.json` 就什么也证不了。没有官方工具时这条命令直接失败，不会假装通过。
7. **输出位置在写任何文件之前就校验。** 真正落盘的工程目录是 `--out / --name`，只查 `--out` 会漏掉"`--out` 指输入的父目录、`--name` 又恰好等于输入目录名"——那会先覆盖输入，再被哈希检查发现，那时已经改完了。现在拼出的路径与输入相同、或与输入互相包含，一律拒绝；`--name` 必须是单个有效目录名（不含路径分隔符、不是绝对路径）。
8. **目标只支持「保留 USB-C、增加锂电」这一条改版路径。** 工程入口要求 `--after` 的 `power.source` 为 `both`，另外两种都拒：
   - `usb_c→usb_c` 没有任何改版内容，跑出来的"改版工程"和输入一模一样，却会被报成一次成功改版；
   - `liion` 会把 Type-C 口连同 CC1/CC2 一起删掉，那是换电源方案，不是电源改版。

   `--after` 带外设也直接拒绝：块库只有电源块，改外设等于凭空造电路，与 `revise` 同一条规矩。旧 IR 入口 `revise` 不受这条限制，仍可用 `liion` 当反例（见判定标准）。


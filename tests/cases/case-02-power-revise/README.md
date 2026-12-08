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

窄版改版的入口是**两份需求 IR**，不是两个工程文件。原因写在 `docs/影响面计算.md`：当前块库只有电源块，从"工程 → IR"的逆向解析还没做，`reader.py` 只能给出网表，给不出"这块板原本想做什么"。等 `revise.py` 接上 `reader.py` 之后，入口会换成工程；这一步如实登记在 HANDOFF。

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

倒数第二条是重点：改版报告最容易变成"全部通过"的自夸。铜皮没保留、电池选型没算、账本只锁了点名的三样东西——这三件事必须自己写出来，而不是等评审问。倒数第三条同样重要：一个从不报错的检查等于没有检查，反例必须能跑出违反。

## 运行记录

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
4. **入口还是 IR，不是工程。** 见上文。

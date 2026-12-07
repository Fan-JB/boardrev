# 案例二 · 电源改版（USB-C 供电 → USB-C 充电 + 锂电供电）

## 目的

验证"改版"这一层：给它一块现成的 USB-C 供电池和一句变更需求，它能不能只给电源段动刀，其余部分原样保留，并把"动了哪里、影响哪些网络"写成一份能核对的清单。

案例一考的是"读懂"，这一案考的是"改准"。两者用同一套规则层与同一个块库。

## 输入

| 文件 | 内容 |
|---|---|
| `inputs/before.json` | 改版前：USB-C 供电池（4 个器件，网络 VBUS / GND / CC1 / CC2），成本上限 25 元 |
| `inputs/after.json` | 改版后：USB-C 充电 + 锂电供电，电池 1000mAh、待机 7 天，成本上限 45 元 |

窄版改版的入口是**两份需求 IR**，不是两个工程文件。原因写在 `docs/影响面计算.md`：当前块库只有电源块，从"工程 → IR"的逆向解析还没做，`reader.py` 只能给出网表，给不出"这块板原本想做什么"。等 `revise.py` 接上 `reader.py` 之后，入口会换成工程；这一步如实登记在 HANDOFF。

改后的供电方式选 `both` 而不是纯 `liion`，因为纯锂电既没有充电入口、也没有 Type-C 口，工程上不成立。`both` 是"保留 USB-C 充电，增加锂电供电"，也是现实里最常见的改法。

## 命令

在仓库根目录执行（需要官方 easyeda-eprj3-skill；没有就加 `--design-only`）：

```bat
python -m boardrev.cli revise ^
  --before tests\cases\case-02-power-revise\inputs\before.json ^
  --after  tests\cases\case-02-power-revise\inputs\after.json ^
  --out    tests\cases\case-02-power-revise\actual ^
  --name   boardrev
```

## 预期输出

`actual/` 下四个产物：

| 产物 | 说明 |
|---|---|
| `change-plan.json` | 变更计划：块级增删、字段差异、影响面、位号保留率 |
| `变更报告.md` | 给人看的版本：改了什么、哪些网络变了、哪些项没有验证 |
| `design.json` | 改版后的电路定义（IR → 块 → design） |
| `boardrev/` | 改版后的 `.eprj3` 工程，可用 easyeda-viewer 或客户端打开 |

`expected/` 存的是这两个文本产物（`change-plan.json`、`变更报告.md`），与实际运行结果逐字节比对。

关键数字：

- 新增块 `power.liion`，删除块无，保留块 `power.usb_c`
- 保留块的 GND / VBUS 与新增块相连 → 标记为"保留，复核共享网络"
- 位号保留 4 / 4，保留率 100%（J1、C1、R1、R2 原样不动）
- 网表：新增 13 个网络、消失 0 个、引脚变化 2 个（GND、VBUS）、不变 2 个（CC1、CC2）
- 官方四道门：validate / erc / intent 全 0 错，lint 100

## 判定标准

- [ ] `change-plan.json` 明确列出新增块、删除块、保留块，保留块标出共享网络
- [ ] 位号保留率 ≥ 90%（本例 100%）
- [ ] 网表差异能逐条对上：GND 多了保护与充电块的地脚，VBUS 多了 TP4056 的 VCC/CE 与 C2
- [ ] 改版后的工程能构建，四道门 0 错、lint 100
- [ ] 报告里"没有验证的项"不是空的，且逐条说清为什么
- [ ] 同一对输入重跑，`change-plan.json` 与 `变更报告.md` 逐字节一致

倒数第二条是重点：改版报告最容易变成"全部通过"的自夸。约束账本没接、铜皮没保留、电池选型没算，这三件事必须自己写出来，而不是等评审问。

## 运行记录

### 2026-12-07 首跑

- 执行环境：桌面 App 的 Linux 沙箱；官方 eprj3-skill（`acb1ed3`）；Node 22
- 命令：见上（`--out` 指向 `actual/`，未加 `--design-only`）
- 结果：`attempts` 不适用（没有调模型，输入是现成 IR）；构建四道门全 0 错、lint 100
- 产物与 `expected/` 逐字节一致
- 未验证项 3 条，见报告

## 已知限制

1. **不做 in-place 修改。** 产出是一个新工程，原板的坐标、铜皮、封装不保留。in-place 改版要调客户端 API（`sch_SourcePrimitiveComponent.remove/replace`），登记在 HANDOFF 的 Claude Code 任务里。
2. **外设变化直接拒绝。** 块库只有电源块，改外设等于凭空造电路；`revise` 会抛 `UnsupportedChange`，不会产出半成品。
3. **约束账本尚未接入。** 账本要读工程，第 5 周接；本次报告把它列在"没有验证的项"里。
4. **入口还是 IR，不是工程。** 见上文。

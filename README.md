# 改板 BoardRev · 板级改版智能体

> 面向开源硬件工程的 AI 设计副驾：读懂现有设计，按需求安全地改，并证明改对了。
>
> 先算影响面，再动刀，最后交三本账。

`#嘉立创EDA AI生态热身赛`

## 这是什么

立创开源广场上有大量真实工程，但文档参差不齐，接手的人只能靠翻原理图猜意图。更麻烦的是改别人的板子——电源域混了、I2C 上拉并了两处、锂电少了保护、MCU 引脚复用冲突，这些在编辑器的 DRC 里都不报错，却会在打样之后炸。

BoardRev 做的是"接手与改版"：把工程读成一份结构化的需求描述，理解它原本要做什么；再按你的新需求，只改动受影响的子图，其余部分原样保留；最后用电气规则自检，并给出变更报告。

生成一块新板，本质上是"从一个空工程开始改版"，所以生成能力是这条链路的特例，不是另一套逻辑。

## 能做什么

**读懂。** 输入一个 `.eprj3` 工程，输出中文设计说明书：模块划分、电源树、接口定义、关键参数、潜在风险。

**改准。** 输入一句变更需求，只改受影响的子图，其余功能块的标识和位置全部保留，并输出变更报告，说明改了哪几处、影响了哪些指标。

**查得出。** 电气规则自检覆盖电源树、总线冲突、引脚复用、保护链路、去耦配置。这些是 DRC 查不出、但会导致板子失败的问题。

**闭环。** 改完自动复算指标（电流、续航、成本），不达标就迭代选型，直到满足约束或明确报告做不到。

## 三条设计原则

1. **先算影响面，再动手。** 改版的第一步不是生成电路，而是算出这次改动会波及哪些块、哪些网络；影响面之外默认不动。
2. **规则要有出处，判据要能算。** 每条规则标注数据手册页码；能算的阈值按公式算（例如 555 定时节点的基极钳位平衡点），不写"经验上应该"。
3. **判定分三态。** 通过、不通过、无法判定。缺电压标注或缺手册参数时明确说"判不了"，不用沉默冒充没问题。

现状：第 1 条已实现块级影响面——两份 IR 的差异 → 变更计划，见 `diff.py` 与 `docs/影响面计算.md`；第 2 条已实现 10 条规则；第 3 条三态判定已落地（PASS / FAIL / UNVERIFIABLE）。

## 适用范围

BoardRev 面向**供电与定时类的中小规模单板**：USB-C 受电、锂电充电与保护、555 类定时与指示灯电路，以及由这些块拼出的低复杂度控制板。判断一块板在不在范围内，看两点：功能能不能拆成有明确接口的块；关键参数能不能在数据手册里查到出处。

明确不在范围内：高频与射频电路、多层高速与阻抗控制、大功率电源、BGA 级高密度布线，以及必须依赖厂商私有库才能解析的复杂主控设计。这些场景不承诺结果，也不作为验证对象；项目只对符合适用范围的工程负责。

范围写得窄，不是能力不足的托词。本项目坚持"每条规则都有出处"，那就要求写规则的人真的读过对应手册——范围越清楚，规则的质量越守得住。范围可以以后扩，但不能靠猜。

## 明确不做

- 不做自动布局与自动布线：客户端已有布局布线能力，重复造不是改版的主要矛盾
- 不与"一句话生成整板"的全流程 Agent 竞争；生成只是改版的特例
- 不追求支持的模型厂商数量；先把一家跑出可复现记录
- 不做高频、射频、高速与多层阻抗设计
- 不堆断言数量；没有 PCB 取证能力就不硬凑

## 怎么工作

```
一句话需求 / 变更
      ↓  模型解析
需求 IR（结构化、可校验）
      ↓  确定性映射
功能块图（选块 + 接口连接 + 引脚分配）
      ↓  确定性装配
原理图 + BOM
      ↓
自检报告 + 变更报告
```

模型只负责把自然语言翻译成 IR、以及做取舍决策；装配、连线和校验全部由确定性代码完成。这样同样的输入永远得到同样的输出，测试案例才写得出来，评委也才能复现。

## 为什么能复用到别的工程

核心能力不在某一块板上，而在三层可复用的东西：

- **需求 IR**：把一句话变成可校验的结构。同一份 IR 可以喂给任何装配后端，也可以和另一份 IR 做 diff，得到变更计划。
- **块库**：每个块是一份验证过的电路片段，自带电流参数与数据来源。换工程不是重写电路，只是换选哪些块。
- **规则层**：规则读的是统一的 `Board` 网表模型，与"这是哪个工程"无关；每条规则标注数据手册出处。

所以场景是垂直的（供电 + 定时），但同一套 IR、块、规则可以套到任何符合适用范围的新工程上。验证方式也不是"再演示一遍"，而是换一个工程跑同一组命令、比对输出。这也是三个测试案例要用不同板型的原因。

| 能力 | 输入 | EDA 操作 | 输出 | 现状 |
|---|---|---|---|---|
| 装配 | 需求 IR | 不打开客户端，官方 `build.js` 落盘 `.eprj3` | 工程 + 四道门报告 | USB-C、锂电、两块合并三套均已跑通 |
| 自检 | `Board` 网表 + 电压标注 | 不操作客户端，纯规则计算 | 缺陷清单，每条带出处 | 10 条规则 |
| 读懂 | `.eprj3` 工程 | 官方 `netlist.js` 读拓扑，客户端 API 补数值 | 中文设计说明书 | 案例一已实跑；`reader.py` 读出练习板 24 器件 / 21 网络 / 78 引脚 |
| 改版 | 改版前后的需求 IR | 只重做受影响块，其余默认不动 | 改版工程 + 变更计划 + 变更报告 + 账本核对 | 窄版已实现（只改电源段），见案例二 |

## 遇到不支持的情况

原则是"宁可明确拒绝，也不产出看起来能用的错误电路"：

- **改版动了外设**：窄版改版只处理电源段。外设变化（增删传感器、换总线）直接报 `UnsupportedChange` 并以非零码退出，不产出半成品工程。块库补上外设块之后才放开。
- **块还没录入**：选中的块不在块库里会得到明确的 `UnsupportedBlock` 提示，不写工程。扩展点在 `emit.py` 的 `PENDING_BLOCKS`。
- **电压范围没标注**：需要按电压判定的规则保持沉默，不产生判定，也不从网名去猜电压。调用方要么用 `Board.set_rail` 标注，要么接受"无法判断"。
- **找不到官方工具**：报 `OfficialToolMissing`，给出克隆到 `vendor/` 和设置环境变量两种解决办法。
- **位号或电源方向冲突**：在写工程之前就报错，不会带着冲突落盘。

## 三个测试案例

| 案例 | 输入 | 预期输出 | 判定标准 |
|---|---|---|---|
| 一 · 文档生成 | 555 呼吸灯练习板（工程已随仓库提供） | 中文设计说明书 | 模块、电源、接口、风险四节齐全 |
| 二 · 电源改版 | USB-C 供电池 + "加锂电，待机 7 天" | 变更计划 + 改版工程 + 变更报告 + 账本核对 | 新增充电与保护块；位号保留率 ≥ 90%；四道门 0 错；账本 0 违反 |
| 三 · 缺陷检出 | 注入五类缺陷的坏板网表（随仓库提供） | 缺陷清单 + 定位 | 五类缺陷全部报出，每条带证据与出处，误报 0 |

案例一在 555 呼吸灯练习板上跑过两版，说明书与评审记录在 `tests/cases/case-01-doc-gen/`；工程本体也放进该目录的 `input/`，所以"读工程 + 跑规则"这一段评委可以自己复现（模型写说明书那一步不重跑）。案例二在 `tests/cases/case-02-power-revise/`，影响面算法见 `docs/影响面计算.md`。案例三在 `tests/cases/case-03-defect-detection/`，输入由 `scripts/make_case03.py` 从修正版夹具注入生成，五类缺陷同时存在、互不牵连。

## 项目状态

确定性工具层已经跑通：需求 IR、规则自检、USB-C 与锂电块装配、官方工具对接、读已有工程、约束账本、缺陷注入基准、三个可运行案例，以及**窄版改版**——两份 IR 的差异先算影响面，再生成改版后的新工程与变更报告，最后拿改版前的账本逐条核对（`diff.py` / `revise.py`，见案例二）。`agent.py` 把一句中文变成 IR（模型只翻译，判错和重试由代码做）；`reader.py` 反过来把已有工程读成网表——拓扑来自官方 `netlist.js`，数值来自 BOM，电压由 rails 文件显式标注。缺证据时规则不再沉默，而是判 `UNVERIFIABLE`。还缺 in-place 改版（保留原铜皮要客户端 API）与演示视频。

- [x] 需求 IR 定义与校验
- [x] 功能块接口定义
- [x] 供电类功能块定义（USB-C、锂电充电与保护）
- [x] 电气规则自检（10 条规则，三态判定，23 个规则测试）
- [x] 装配：IR → `design.json` → 官方 `build.js`（USB-C 与锂电两块均已录入，`both` 可合并）
- [x] 自然语言 → 需求 IR（`agent.py`）；真实调用 `attempts`=1，记录在 `docs/model-runs/`
- [x] 读已有工程（`reader.py`）：练习板 24 器件 / 21 网络 / 78 引脚与官方网表一致
- [x] 约束账本（`constraints.py`）：电源域 / 锁定网络 / 关键接口，改版前后逐条核对
- [x] 缺陷注入基准：14 类注入全部检出，对照组 0 误报（`docs/缺陷注入报告.md`）
- [x] MCP stdio 服务（`mcp_server.py`）：4 个工具，14 个协议与工具测试
- [x] 变更计划（`diff.py`）：两份 IR 的差异 → 块级增删 + 共享网络影响面 + 位号保留率
- [x] 窄版改版（`revise.py`）：只改电源段，产出改版工程 + 网表差异 + 变更报告 + 账本核对（案例二，0 违反）
- [x] 三个可运行案例：读懂、改版、缺陷检出（`tests/cases/`，一键复跑 4 秒内跑完）
- [x] 共计 122 个测试（23 规则 + 10 装配 + 11 agent + 14 MCP + 14 读取 + 7 基准 + 14 约束 + 9 变更计划 + 12 改版 + 8 案例三），全部通过
- [ ] 主控与外设功能块
- [ ] 电源树校验（电流、续航、成本）
- [ ] in-place 改版（保留原 PCB 铜皮，需要客户端 API）
- [ ] 多模型兼容验证

## 快速开始

```bat
:: 1. 安装本包（可编辑模式，一次）
python -m pip install -e .

:: 2. 拉官方工具（一次性）
scripts\fetch-official.cmd

:: 3. 一句中文变成需求 IR（需要模型 key，见 docs\model-runs\README.md）
set BOARDREV_API_KEY=你的key
python -m boardrev.cli plan --request "做一块 USB-C 供电的温湿度小屏" --out ir.json

:: 4. 装配成工程（锂电块示例：examples\liion_ir.json；两块合并：examples\both_ir.json）
python -m boardrev.cli build --ir ir.json --out build

:: 5. 读一块已有工程，并用同一套规则自检
python -m boardrev.cli read --project "D:\EDA project\555_breathing_led" --rails examples\555_rails.json --out board.json --check

:: 6. 抽约束账本，改版后逐条核对（改版前后各跑一次）
python -m boardrev.cli ledger-build --project "D:\EDA project\555_breathing_led" --rails examples\555_rails.json --lock "VBAT,GND,VCC_SW" --interface "usb=CC1,CC2" --out ledger.json
python -m boardrev.cli ledger-check --project "D:\EDA project\555_breathing_led" --rails examples\555_rails.json --ledger ledger.json

:: 7. 改版：先看影响面，再生成改版后的新工程（案例二的两份输入就在 tests\cases 下）
python -m boardrev.cli diff --before tests\cases\case-02-power-revise\inputs\before.json --after tests\cases\case-02-power-revise\inputs\after.json --out change-plan.json
python -m boardrev.cli revise --before tests\cases\case-02-power-revise\inputs\before.json --after tests\cases\case-02-power-revise\inputs\after.json --out build\case-02 --name boardrev --rails tests\cases\case-02-power-revise\inputs\rails.json --lock "CC1,CC2" --interface "usb=CC1,CC2"

:: 7b. 改版的工程入口：输入是已有 .eprj3 工程（先跑一次 reproduce 生成样例工程），
::     账本从该工程读出，改版后从输入/输出两个工程各自重读网表核对锁定网络
python -m boardrev.cli revise-project --project tests\cases\case-02-power-revise\actual\before\boardrev --after tests\cases\case-02-power-revise\inputs\after.json --out out\case02\pilot --name boardrev --rails tests\cases\case-02-power-revise\inputs\rails.json --lock "CC1,CC2" --interface "usb=CC1,CC2"

:: 8. 对任意网表跑规则（这里是案例三的缺陷板）
python -m boardrev.cli check --board tests\cases\case-03-defect-detection\input\broken_board.json --out report.md

:: 9. 一键复跑三个案例（不需要 key；案例一、二需要官方工具）
scripts\reproduce.cmd

:: 10. 跑测试（不需要网络，也不需要 key）
python -m unittest discover -s tests
```

产物是 `build/design.json`（电路定义）和 `build/boardrev/boardrev.eprj3`（工程，可用 easyeda-viewer 或客户端打开）；`read` 的产物是 `board.json`，同一份网表可以再交给规则层或别的工具。完整步骤见 `docs/复现说明.md`。

## 三态报告

规则不再只有"报错"和"沉默"两种状态，而是三态：

- **不通过**：检出问题，带证据与出处；
- **无法判定**：对象在，但缺判据（没标电压、BOM 没填阻值），报告里写清缺什么、补哪里能判；
- **通过**：判过了，没发现问题。

第三态是为了防一个很实际的坑：规则因为缺数据而沉默时，用户会以为"查过了没问题"。现在它会明说"判不了"，并且不会从网名去猜电压。

## 缺陷注入基准

`python scripts/bench.py` 拿一张改好的对照板，每次只破坏一处，跑全部规则：11 类真实缺陷是否检出、3 类证据缺失是否报"判不了"、有没有牵连别的规则误报。当前结果：**14 类全部命中，对照组 0 误报**，报告在 `docs/缺陷注入报告.md`，由脚本生成，可重复运行。

## 一键复跑

`scripts\reproduce.cmd`（或 `python scripts/reproduce.py`）依次跑三个案例，把产物与 `tests/cases/*/expected/` 逐字节比对：

```
一 · 读懂  通过    24 器件 / 21 网络 / 78 引脚，规则报告一致
二 · 改版  通过    四道门 0 错，账本 0 违反，三份文本一致
三 · 检出  通过    五类缺陷全部检出，报告一致

结果：3 个案例全部通过。
```

不需要模型 key，也不需要 EDA 客户端。案例一、二要用官方工具（先跑 `scripts\fetch-official.cmd`），缺工具时标记为「跳过」而不是假装通过。案例一的说明书是模型写的，复跑验证的是"读工程 + 跑规则"这段确定性链路，不重跑模型——这一点在 `tests/cases/case-01-doc-gen/README.md` 里也写明了。

## 约束账本

改版的难点不是改，是证明"没改坏"。`constraints.py` 在改版前从板上抽一份账本，改完逐条核对，只锁三类：**电源域**（网络、电压范围、上面的器件）、**锁定网络**（引脚集合必须一模一样）、**关键接口**（网络必须还在、引脚不能少）。核对只回答"还在不在、还够不够"，不比较引脚号或坐标——布局本来就会动。

点错了网名会直接报错，不会悄悄锁一个不存在的网络。练习板上抽出的账本存在 `examples/555_ledger.json`，同一块板核对结果为 0 条违反。

账本已经接进改版：`revise --rails ... --lock "CC1,CC2" --interface "usb=CC1,CC2"` 会在改版前把原工程读成网表、抽一份账本存成 `ledger.json`，改版后再把新工程读出来逐条核对，结果写进变更报告。案例二的结果是 0 条违反、工程级位号保留率 100%。反例也验过：把改版后的板换成纯锂电（USB-C 整块被删），锁定与接口核对会报出 6 条违反、退出码 1——一个从不报错的检查等于没有检查。

## MCP 接入

仓库自带零依赖 MCP stdio 服务，Claude Code、Cursor 等宿主可直接挂载：

```json
{
  "mcpServers": {
    "boardrev": {
      "command": "python",
      "args": ["-m", "boardrev.mcp_server"],
      "env": {
        "PYTHONPATH": "D:/claude/demo/boardrev/src",
        "BOARDREV_API_KEY": "只调 check_board / build_ir 时可不填"
      }
    }
  }
}
```

四个工具：`list_rules` 列出规则与出处；`check_board` 对网表逐规则给出 `pass` / `info` / `fail` / `unverifiable`；`build_ir` 把 IR 装配成工程；`plan_request` 把中文需求变成 IR。也可以直接 `boardrev mcp` 启动。

`check_board` 的网表格式：

```json
{
  "components": {"R1": {"value": "5.1kΩ", "kind": "resistor"}},
  "nets": {"CC1": [["J1", "A5"], ["R1", "1"]], "GND": [["R1", "2"]]},
  "voltages": {"VBAT": [2.4, 4.2]}
}
```

## 目录结构

```
boardrev/
├─ src/boardrev/
│  ├─ ir.py          需求 IR：自然语言与电路之间的中间表示（已实现）
│  ├─ agent.py       自然语言 → 需求 IR：一次模型调用 + 校验 + 带错误重试（已实现）
│  ├─ model.py       板级网表模型：器件、网络、引脚映射、电源范围（已实现）
│  ├─ blocks/        功能块库，一个块 = 一份验证过的电路模块（已实现 USB-C 供电、锂电充电保护）
│  ├─ checks/        电气规则自检，每条带出处（已实现 10 条）
│  ├─ emit.py        块 + IR → design.json（已实现 USB-C 与锂电两块）
│  ├─ assemble.py    调官方 build.js、收检查报告（已实现）
│  ├─ mcp_server.py  MCP stdio 服务：4 个工具（已实现）
│  ├─ cli.py         命令行入口（已实现）
│  ├─ reader.py      已有工程 → Board：网表补拓扑，BOM 补数值（已实现）
│  ├─ constraints.py 约束账本：电源域 / 锁定网络 / 关键接口（已实现）
│  ├─ fixtures.py    夹具：一张改好的对照板，缺陷注入基准的对照组（已实现）
│  ├─ revise.py      窄版改版：只改电源段 → 新工程 + 变更报告（已实现）
│  └─ diff.py        两份 IR → 变更计划（块级增删 + 影响面，已实现）
├─ examples/         可直接跑的 IR 示例 + rails 电压标注示例
├─ scripts/          fetch-official.cmd 拉官方工具；bench.py 缺陷注入；
│                    reproduce.py 一键复跑三个案例；make_case03.py 生成案例三输入
├─ tests/cases/      三个测试案例的输入与预期输出
└─ docs/             目标验收表、开发日志、复现说明、缺陷注入报告、model-runs（真实模型调用记录）
```

## 环境要求

Python 3.10 以上、Node.js 18 以上，以及官方 `easyeda-eprj3-skill`（`scripts\fetch-official.cmd` 自动拉取）。需要操作桌面客户端时，另装嘉立创EDA专业版 v4.1.118 以上与 `easyeda-cli` skill。安装与检测方式见 `docs/复现说明.md`。

## 许可

MIT

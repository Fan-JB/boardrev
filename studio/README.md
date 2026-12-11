# BoardRev Studio · 硬件交付编排器

Studio 把产品需求变为可追踪的 JSON 合同、BOM 和验证报告。它独立于 BoardRev 运行，使用 Python 标准库。未来的 EDA 阶段可将工程任务交给 BoardRev，并将电气检查结果纳入交付证据。

流程从产品合同开始，经架构规划、BOM 与成本评估、EDA 工程、验证，再生成制造包。当前 `plan` 输出合同和阶段顺序，`bom` 校验并导出合同内的 `bom_proposal`，`gate` 生成验证证据，`review` 聚合 Gate 结果给出总判定与问题列表，`report` 生成 JSON + Markdown 证据清单。架构设计、EDA 和制造包生成预留给后续阶段。

- BOM 使用十进制汇总数量与单价，等于上限时通过。
- 功耗把每次刷新周期分成活动和深睡，按时间比例加权得到平均电流，用标称容量估算续航。提供 `min_runtime_hours` 后才判定是否达标。
- DFM 根据已提供的板层数、元器件手焊适用性和可选的宽高限制判定规划数据。实际规划数据由 `bom_proposal` 中的 `board_layers`、`board_size_mm` 和各项的 `hand_solderable` 提供。
- ERC/DRC 保留外部命令入口，当前固定返回 `UNVERIFIABLE`。缺少 ERC/DRC、板层或手焊数据时对应 Gate 为 `UNVERIFIABLE`，review 不会伪造证据。
- 总状态按 `FAIL`、`UNVERIFIABLE`、`PASS` 的顺序取优先级最高的结果。review 还会把缺失的必需 Gate 记为 `UNVERIFIABLE`。CLI 成功写出 JSON 时退出 0，输入或文件操作出错时退出 2。

## review 与证据包

`review` 读取 gate 证据和合同，输出总判定 `verdict`、生成时间、工具版本、合同 SHA-256 与摘要、每个 Gate 的状态和原因，以及问题列表。`report` 在 `review` 之上写出两份证据清单：

- `evidence-pack.json`：机器可读的完整 review 结果。
- `evidence-pack.md`：包含合同哈希、Gate 快照和问题列表的 Markdown 清单。

`report --out-dir` 指定输出目录，默认 `D:\AI-Team-OS\runs\COMP-001\W3B\`。目录中任一目标文件已存在时，report 拒绝覆盖并以退出码 2 结束，不改动原文件。

在仓库根目录用 PowerShell 运行以下示例。PaperClimate 的续航目标为 8760 小时（365 天），每 20 分钟刷新一次，每次活动 2 秒。预算按活动电流 80 mA、深睡电流 50 µA 和电池标称容量 2000 mAh 估算。

```powershell
$contract = 'studio/examples/paperclimate.json'
$demo = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ('paperclimate-' + [guid]::NewGuid()))
python -m studio.cli plan --contract $contract --out "$demo/plan.json"
python -m studio.cli bom --contract $contract --out "$demo/bom.json"
python -m studio.cli gate --contract $contract --bom "$demo/bom.json" --out "$demo/evidence.json"
python -m studio.cli review --contract $contract --evidence "$demo/evidence.json" --out "$demo/review.json"
python -m studio.cli report --contract $contract --evidence "$demo/evidence.json" --out-dir "$demo/report"
Get-Content "$demo/review.json"
Get-Content "$demo/report/evidence-pack.md"
```

### PaperClimate 续航验证

- 10 分钟刷新（`refresh_interval_s = 600`）时，估算平均电流为 0.31650 mA，续航为 6319.12 小时，`power_budget` 为 `FAIL`。[完整 CLI 输出](examples/evidence/paperclimate-before.json)
- 20 分钟刷新（`refresh_interval_s = 1200`）时，估算平均电流为 0.18325 mA，续航为 10914.05 小时，`power_budget` 为 `PASS`。ERC/DRC、实际板层和手焊适用性仍缺证据，证据包总状态为 `UNVERIFIABLE`。[完整 CLI 输出](examples/evidence/paperclimate-after.json)

延长刷新间隔将每小时刷新次数从 6 次降到 3 次，屏幕上的温湿度数据最长间隔 20 分钟更新。两次运行使用相同的 8 项 BOM，估算成本仍为 96 元，低于 120 元上限。这项调整只涉及刷新调度，沿用原电池和外壳尺寸。实物续航还取决于电池可用容量、实际刷新耗时和整机静态电流。[共同使用的 BOM](examples/evidence/paperclimate-bom.json)

以下命令分别在示例的刷新间隔为 600 秒和 1200 秒时执行，两次均退出 0，表示已成功写出证据 JSON。续航判定以其中的 `power_budget.status` 为准。

```powershell
python -m studio.cli gate --contract studio/examples/paperclimate.json --bom studio/examples/evidence/paperclimate-bom.json --out studio/examples/evidence/paperclimate-before.json
python -m studio.cli gate --contract studio/examples/paperclimate.json --bom studio/examples/evidence/paperclimate-bom.json --out studio/examples/evidence/paperclimate-after.json
```

验证命令为 `python -m unittest discover -s studio/tests -v`，退出码为 0，20 项测试通过。测试覆盖 10 分钟 `FAIL` / 20 分钟 `PASS`、恰好达到 8760 小时和浮点数精度下紧邻目标但低于目标的边界、review 聚合与缺失 Gate、缺 ERC/DFM 数据时的 `UNVERIFIABLE`、证据包生成、拒绝覆盖，以及 plan → bom → gate → review → report 端到端流程。

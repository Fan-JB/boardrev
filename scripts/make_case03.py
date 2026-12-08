"""生成案例三的输入：一张故意做坏的 555 呼吸灯板。

基础是 `fixtures.practice_board()`——那张修好了、零误报的对照板。在它上面
注入五类缺陷，每一类对应一条带出处的规则：

1. 缺 CC 下拉：删掉 R4、R5（CC1/CC2 各少一颗 5.1kΩ 对地电阻）；
2. 缺锂电保护：删掉 Q1（DW01A 在，双 MOS 不在，电芯直连负载）；
3. DW01A 的 VDD 直连电芯：删掉 R10、C5，把 VDD 从 VDD_DW 挪到 VBAT；
4. 555 型号等级不符：U1 换成 TLC555QDRG4（Q 级最低 5V，供电 2.4~4.2V）；
5. 定时节点带非线性负载：R6 从 220kΩ 改成 10kΩ，基极-发射极把节点钳在约 0.99V。

五处互不牵连：保护芯片还在，所以"缺 MOS"与"VDD 缺 RC"能同时被判出来。

用法（仓库根目录）：

    python scripts/make_case03.py

产物：`tests/cases/case-03-defect-detection/input/broken_board.json`。
脚本会顺手跑一遍规则，打印命中的规则编号——五类全中才算成功。
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from boardrev.checks import run_all  # noqa: E402
from boardrev.fixtures import practice_board  # noqa: E402
from boardrev.model import Board  # noqa: E402

OUTPUT = ROOT / "tests" / "cases" / "case-03-defect-detection" / "input" / "broken_board.json"

EXPECTED_RULES = (
    "power.cc_pulldown",
    "power.protection_chain",
    "power.vdd_rc",
    "timer.supply_grade",
    "timer.timing_load",
)


def drop(board: Board, ref: str) -> None:
    """拿掉一个器件：先从所有网络里摘掉它的引脚，再删器件本身。"""
    for pins in board.nets.values():
        pins.difference_update({pin for pin in pins if pin[0] == ref})
    board.nets = {net: pins for net, pins in board.nets.items() if pins}
    board.components.pop(ref, None)


def move_pin(board: Board, ref: str, net_from: str, net_to: str, pin_name: str) -> None:
    """把一个引脚从一个网络挪到另一个网络（引脚名 → 编号由 PIN_MAP 负责）。"""
    pin = next(pin for owner, pin in board.nets[net_from] if owner == ref)
    board.nets[net_from].discard((ref, pin))
    if not board.nets[net_from]:
        del board.nets[net_from]
    board.connect(net_to, ref, pin_name)


def broken_board() -> Board:
    board = practice_board()

    # 1. 缺 CC 下拉
    drop(board, "R4")
    drop(board, "R5")

    # 2. 缺锂电保护（保护芯片在，MOS 不在）
    drop(board, "Q1")

    # 3. VDD 直连电芯：去掉串联电阻与去耦，把 VDD 并到 VBAT
    drop(board, "R10")
    drop(board, "C5")
    move_pin(board, "U3", "VDD_DW", "VBAT", "VDD")

    # 4. 555 换 Q 级（最低 5V），供电仍是 2.4~4.2V
    board.components["U1"] = replace(board.components["U1"], part="TLC555QDRG4")

    # 5. 定时节点经 10kΩ 接基极，充不到 2/3 VDD
    board.components["R6"] = replace(board.components["R6"], value="10kΩ")

    return board


def main() -> int:
    board = broken_board()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(board.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    detected = {item.rule_id for item in run_all(board) if item.outcome.value == "fail"}
    missing = [rule for rule in EXPECTED_RULES if rule not in detected]
    print(f"board: {OUTPUT}")
    print(f"器件 {len(board.components)} 个，网络 {len(board.nets)} 个")
    print(f"命中规则：{'、'.join(sorted(detected))}")
    if missing:
        print(f"失败：这五类没有全部命中，缺 {'、'.join(missing)}", file=sys.stderr)
        return 1
    print("五类缺陷全部命中。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

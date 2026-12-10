"""生成案例二的反例输入工程。

两个反例，都是**真的 `.eprj3` 工程**，不是手写的 board.json——手写的那份绕过了
reader，测的就不是"读工程"这条链路了：

1. **缺锁定网络**（默认）：把网络 `CC2` 改名成 `CCX`。改的是
   `{"type":"ATTR", ..., "key":"NET", "value":"CC2"}` 这种网络名标签，
   `key` 是 `Pin Name` 的那几条是符号引脚名，动了会改引脚而不是网络。
2. **电源引脚对换**（`--swap-pins A4B9,A1B12`）：把符号上两个
   `key":"Pin Number"` 的编号对调。器件集合、网络集合、哪几个器件挂在
   GND/VBUS 上全都不变，只有端点（位号 + 引脚）换了一对——正是"结构看起来
   一样、实际已经不是那条基线"的输入。

用法（仓库根目录，先跑一次 `python scripts/reproduce.py` 让样例工程落盘）：

    python scripts/make_case02_negative.py
    python scripts/make_case02_negative.py --swap-pins A4B9,A1B12

产物默认写到 `out/case02/neg/input-missing-cc2/boardrev/` 与
`out/case02/neg/input-swapped-pins/boardrev/`，可用参数覆盖。
目标已存在时脚本会拒绝，**不会**替你删目录。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_SOURCE = (
    ROOT / "tests" / "cases" / "case-02-power-revise" / "actual" / "before" / "boardrev"
)
NEG_DIR = ROOT / "out" / "case02" / "neg"
DEFAULT_OUTPUT = NEG_DIR / "input-missing-cc2" / "boardrev"
SWAPPED_OUTPUT = NEG_DIR / "input-swapped-pins" / "boardrev"

UNTITLED = "CC2"
RENAMED = "CCX"


def _rewrite(project: Path, mutate) -> int:
    """逐行改 `.esch2`：`mutate(lines)` 就地改并返回改了几处。"""
    changed = 0
    for path in sorted(project.rglob("*.esch2")):
        lines = path.read_bytes().decode("utf-8").split("\n")
        touched = mutate(lines)
        if touched:
            path.write_bytes("\n".join(lines).encode("utf-8"))
            changed += touched
    return changed


def rename_net(project: Path, old: str, new: str) -> int:
    """把工程里所有 `key=NET` 的网络名标签从 old 改成 new。返回改了几处。"""

    def mutate(lines: list[str]) -> int:
        hits = 0
        for index, line in enumerate(lines):
            if '"key":"NET"' not in line:
                continue
            if f'"value":"{old}"' not in line:
                continue
            lines[index] = line.replace(f'"value":"{old}"', f'"value":"{new}"')
            hits += 1
        return hits

    return _rewrite(project, mutate)


def swap_pin_numbers(project: Path, left: str, right: str) -> int:
    """对调符号上两个 `key":"Pin Number"` 的编号。返回改了几处。

    一行只改一个值，且左右两支互斥（`if`/`elif`），所以 A→B 之后不会再被
    改回 A——一次遍历就够，不需要占位符。
    """

    def mutate(lines: list[str]) -> int:
        hits = 0
        for index, line in enumerate(lines):
            if '"key":"Pin Number"' not in line:
                continue
            if f'"value":"{left}"' in line:
                lines[index] = line.replace(f'"value":"{left}"', f'"value":"{right}"')
                hits += 1
            elif f'"value":"{right}"' in line:
                lines[index] = line.replace(f'"value":"{right}"', f'"value":"{left}"')
                hits += 1
        return hits

    return _rewrite(project, mutate)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成案例二的反例输入工程")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE), help="样例工程目录")
    parser.add_argument(
        "--out",
        help="反例工程输出目录（缺省按模式取 out/case02/neg/…）",
    )
    parser.add_argument("--from", dest="old", default=UNTITLED, help="要拿掉的网络名")
    parser.add_argument("--to", dest="new", default=RENAMED, help="改名后的网络名")
    parser.add_argument(
        "--swap-pins",
        metavar="左编号,右编号",
        help="改为对调符号引脚编号，如 A4B9,A1B12",
    )
    args = parser.parse_args(argv)

    swapping = bool(args.swap_pins)
    if swapping:
        pieces = [item.strip() for item in args.swap_pins.split(",") if item.strip()]
        if len(pieces) != 2:
            print(
                f"失败：--swap-pins 要写成 左编号,右编号，收到 {args.swap_pins!r}",
                file=sys.stderr,
            )
            return 1
        left, right = pieces
        target = Path(args.out) if args.out else SWAPPED_OUTPUT
    else:
        target = Path(args.out) if args.out else DEFAULT_OUTPUT

    source = Path(args.source)
    if not source.is_dir():
        print(
            f"失败：样例工程不存在：{source}\n"
            "先跑 python scripts/reproduce.py，让案例二的样例工程落盘。",
            file=sys.stderr,
        )
        return 1

    if target.exists():
        print(
            f"拒绝：目标 {target} 已存在。\n"
            "这个脚本会把整份工程复制过去，不替调用方删目录——"
            "确实要重做该反例，请自己先删掉它再跑。",
            file=sys.stderr,
        )
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target)

    note: dict[str, object]
    if swapping:
        changed = swap_pin_numbers(target, left, right)
        what = f"引脚编号 {left} ↔ {right}"
        note = {"swappedPins": [left, right]}
        missing = f"没找到引脚编号 {left} / {right} 的属性，反例没造出来"
    else:
        changed = rename_net(target, args.old, args.new)
        what = f"网络 {args.old} → {args.new}"
        note = {"removed": args.old, "renamedTo": args.new}
        missing = f"没找到网络 {args.old} 的标签，反例没造出来"

    if not changed:
        print(f"失败：{target} 里{missing}", file=sys.stderr)
        return 1

    print(f"source: {source}")
    print(f"project: {target}")
    print(f"{what}：改了 {changed} 处")
    print(json.dumps(note, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

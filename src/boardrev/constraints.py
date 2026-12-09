"""约束账本：改版之前先把"不能动的东西"记下来。

改版的难点不是改，是证明"没改坏"。做法是改版前从板上抽一份账本，改完之后
逐条核对。只锁三类，够用且不容易误伤：

- **电源域**：哪些网络是电源、电压范围多少、上面挂了哪些器件。
- **锁定网络**：明确不许改的网络，引脚集合必须一模一样。
- **关键接口**：一组必须还在、且引脚不能少的网络（比如 Type-C 的 CC1/CC2）。

核对只回答"还在不在、还够不够"，不去比较引脚号或坐标——那是布局的事，
改版本来就会动。账本导出时排序，同一张板每次导出逐字节一致。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .model import Board, Pin


@dataclass(frozen=True)
class Violation:
    """一条违反。kind 用 rail / locked / interface，方便按类统计。"""

    kind: str
    target: str
    message: str
    evidence: tuple[str, ...] = ()


@dataclass
class Ledger:
    rails: dict[str, tuple[float, float]] = field(default_factory=dict)
    rail_members: dict[str, frozenset[str]] = field(default_factory=dict)
    locked: dict[str, frozenset[Pin]] = field(default_factory=dict)
    interfaces: dict[str, dict[str, frozenset[Pin]]] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "rails": {net: [low, high] for net, (low, high) in sorted(self.rails.items())},
            "rail_members": {net: sorted(refs) for net, refs in sorted(self.rail_members.items())},
            "locked": {
                net: [[ref, pin] for ref, pin in sorted(pins)]
                for net, pins in sorted(self.locked.items())
            },
            "interfaces": {
                name: {
                    net: [[ref, pin] for ref, pin in sorted(pins)]
                    for net, pins in sorted(nets.items())
                }
                for name, nets in sorted(self.interfaces.items())
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Ledger":
        if not isinstance(data, dict):
            raise ValueError("账本必须是一个对象")
        rails = {
            str(net): (float(span[0]), float(span[1]))
            for net, span in (data.get("rails") or {}).items()
        }
        return cls(
            rails=rails,
            rail_members={
                str(net): frozenset(refs)
                for net, refs in (data.get("rail_members") or {}).items()
            },
            locked={
                str(net): frozenset((str(ref), str(pin)) for ref, pin in pins)
                for net, pins in (data.get("locked") or {}).items()
            },
            interfaces={
                str(name): {
                    str(net): frozenset((str(ref), str(pin)) for ref, pin in pins)
                    for net, pins in nets.items()
                }
                for name, nets in (data.get("interfaces") or {}).items()
            },
        )

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n",
        )
        return target

    @classmethod
    def load(cls, path: str | Path) -> "Ledger":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def build(
    board: Board,
    *,
    locked: tuple[str, ...] = (),
    interfaces: dict[str, tuple[str, ...]] | None = None,
) -> Ledger:
    """从一张板抽账本。

    电源域来自 `Board.voltages`（没有电压标注的网络不算电源域——不猜）；
    锁定网络和关键接口由调用方点名，点名了就必须存在，否则直接报错，
    免得写错一个网名，账本看着是空的却以为锁上了。
    """
    ledger = Ledger()
    for net, span in board.voltages.items():
        ledger.rails[net] = span
        ledger.rail_members[net] = frozenset(board.components_on(net))

    for net in locked:
        if net not in board.nets:
            raise KeyError(f"锁定网络 {net!r} 不在板上")
        ledger.locked[net] = frozenset(board.pins_of(net))

    for name, nets in (interfaces or {}).items():
        group: dict[str, frozenset[Pin]] = {}
        for net in nets:
            if net not in board.nets:
                raise KeyError(f"接口 {name!r} 的网络 {net!r} 不在板上")
            group[net] = frozenset(board.pins_of(net))
        ledger.interfaces[name] = group

    return ledger


def check(ledger: Ledger, board: Board) -> list[Violation]:
    """改版后逐条核对。返回空列表才算没改坏。"""
    problems: list[Violation] = []

    for net, span in sorted(ledger.rails.items()):
        current = board.rail_range(net)
        if current is None:
            problems.append(
                Violation("rail", net, f"电源域 {net} 不见了：板上没有这个网络，也没有电压标注")
            )
            continue
        if (round(current[0], 3), round(current[1], 3)) != (round(span[0], 3), round(span[1], 3)):
            problems.append(
                Violation(
                    "rail",
                    net,
                    f"电源域 {net} 的电压范围变了：{span[0]:g}~{span[1]:g}V → "
                    f"{current[0]:g}~{current[1]:g}V",
                )
            )
        missing = ledger.rail_members.get(net, frozenset()) - board.components_on(net)
        if missing:
            problems.append(
                Violation(
                    "rail",
                    net,
                    f"电源域 {net} 上少了器件：{'、'.join(sorted(missing))}",
                    tuple(f"{ref} 原在 {net}" for ref in sorted(missing)),
                )
            )

    for net, pins in sorted(ledger.locked.items()):
        if net not in board.nets:
            problems.append(Violation("locked", net, f"锁定网络 {net} 被删掉了"))
            continue
        now = board.pins_of(net)
        if now != pins:
            lost = sorted(pins - now)
            gained = sorted(now - pins)
            parts = []
            if lost:
                parts.append("少了 " + "、".join(f"{ref}-{pin}" for ref, pin in lost))
            if gained:
                parts.append("多了 " + "、".join(f"{ref}-{pin}" for ref, pin in gained))
            problems.append(
                Violation("locked", net, f"锁定网络 {net} 动了：" + "；".join(parts))
            )

    for name, nets in sorted(ledger.interfaces.items()):
        for net, pins in sorted(nets.items()):
            if net not in board.nets:
                problems.append(
                    Violation("interface", name, f"接口 {name} 的网络 {net} 不见了")
                )
                continue
            lost = sorted(pins - board.pins_of(net))
            if lost:
                problems.append(
                    Violation(
                        "interface",
                        name,
                        f"接口 {name} 的 {net} 少了引脚："
                        + "、".join(f"{ref}-{pin}" for ref, pin in lost),
                    )
                )

    return problems


def summarize(violations: list[Violation]) -> str:
    if not violations:
        return "约束核对通过：0 条违反。"
    lines = [f"约束核对失败：{len(violations)} 条违反。"]
    for item in violations:
        lines.append(f"[{item.kind}] {item.target}：{item.message}")
        for evidence in item.evidence:
            lines.append(f"  证据：{evidence}")
    return "\n".join(lines)

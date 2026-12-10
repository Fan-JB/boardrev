"""读已有工程：工程目录 → `Board`。

两路数据源，各管一半：

- 官方 `netlist.js --dir` 给出**拓扑**——谁和谁连在同一个网络，不含数值；
- 工程自带的 BOM 给出**数值**——阻值容值、型号、封装，不含连接关系。

电压两边都没有，必须由调用方用 rails 文件显式标注（`examples/555_rails.json`）。
这条规矩从规则层一路贯彻下来：拿不到电压就不判，不从网名猜。

引脚存的是**名字**（VDD、PROG、B），不是编号。规则按名字查，名字到编号的
映射由 `model.PIN_MAP` 在 `connect` 时完成。同一器件里名字重复时（8205A 的
两个 S1、Type-C 的多个 GND），用「名字#编号」区分——否则集合会把两个引脚
并成一个，计数和连通性都会错。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .assemble import find_tool
from .model import Board, Component, pin_map_for

NETLIST_SCRIPT = Path("scripts") / "netlist.js"

# 位号前缀 → 器件类别。按长度降序匹配，避免 S 抢了 SW 的前缀。
_KIND_BY_PREFIX = (
    ("LED", "led"),
    ("SW", "other"),
    ("CN", "connector"),
    ("JP", "other"),
    ("J", "connector"),
    ("R", "resistor"),
    ("C", "capacitor"),
    ("L", "inductor"),
    ("D", "diode"),
    ("Q", "ic"),
    ("U", "ic"),
    ("Y", "other"),
)

_UNCONNECTED = re.compile(r"^\S+\s+(?P<ref>[^\s.]+)\.(?P<pin>\S+)\s+(?:\([^)]*\))?\s+at\s")


class ReadError(RuntimeError):
    """工程读不出来：缺文件、格式不认识、官方工具跑失败。"""


@dataclass
class ReadReport:
    """读工程的结果：一张板 + 几个用来核对的计数。"""

    board: Board
    components: int
    nets: int
    connected_pins: int
    unconnected: tuple[str, ...] = ()
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            f"器件: {self.components}",
            f"网络: {self.nets}",
            f"已连接引脚: {self.connected_pins}",
            f"未连接引脚: {len(self.unconnected)}"
            + (f"（{'、'.join(self.unconnected)}）" if self.unconnected else ""),
        ]
        lines.extend(f"注意：{item}" for item in self.warnings)
        return "\n".join(lines)


def read_project(
    project: str | Path,
    *,
    bom: str | Path | None = None,
    rails: str | Path | dict[str, tuple[float, float]] | None = None,
    tool: str | Path | None = None,
) -> ReadReport:
    """把 `.eprj3` 工程目录读成 `Board`。

    `bom` 不传时自动找 `exports/*BOM*.csv`；找不到就只读拓扑，并在 warnings
    里说明——没有数值，依赖阻值容值的规则会判不了，但拓扑类的规则照常工作。
    """
    project_path = Path(project)
    if not project_path.is_dir():
        raise ReadError(f"工程目录不存在：{project_path}")

    tool_path = find_tool(tool)
    sheets = _run_netlist(project_path, tool_path)
    components, warnings = _load_components(bom or _find_bom(project_path))
    board = Board()
    for component in components.values():
        board.add(component)

    counters = _pin_counts(sheets)
    for sheet in sheets:
        for net in sheet.get("nets", []):
            for pin in net.get("pins", []):
                ref = pin["ref"]
                if ref not in board.components:
                    board.add(Component(ref=ref, kind=_kind_of(ref)))
                    warnings.append(f"网表里的 {ref} 不在 BOM 中，按位号猜了类别")
                board.connect(
                    net["name"],
                    ref,
                    _pin_label(board.components[ref].part, pin, counters),
                )

    for net, span in _load_rails(rails).items():
        board.set_rail(net, span[0], span[1])

    unconnected = _run_unconnected(project_path, tool_path)
    return ReadReport(
        board=board,
        components=len(board.components),
        nets=len(board.nets),
        connected_pins=sum(len(pins) for pins in board.nets.values()),
        unconnected=unconnected,
        warnings=warnings,
    )


def _run(tool: Path, args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    """调官方脚本。cwd 固定为工具目录，所有路径必须绝对（见 HANDOFF 坑 12）。"""
    return subprocess.run(
        ["node", str(tool / NETLIST_SCRIPT), *args],
        cwd=tool,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _run_netlist(project: Path, tool: Path) -> list[dict]:
    proc = _run(tool, ["--dir", str(project.resolve()), "--json"])
    if proc.returncode != 0:
        raise ReadError(f"netlist.js 失败：{(proc.stderr or proc.stdout).strip()[:400]}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as error:
        raise ReadError(f"netlist.js 输出不是 JSON：{error.msg}") from error
    if not isinstance(data, list):
        raise ReadError("netlist.js 输出应当是数组（每个原理图一项）")
    return data


def _run_unconnected(project: Path, tool: Path) -> tuple[str, ...]:
    proc = _run(tool, ["--dir", str(project.resolve()), "--unconnected"])
    if proc.returncode != 0:
        return ()
    found: list[str] = []
    for line in proc.stdout.splitlines():
        match = _UNCONNECTED.match(line.strip())
        if match:
            found.append(f"{match.group('ref')}.{match.group('pin')}")
    return tuple(found)


def _pin_counts(sheets: list[dict]) -> dict[tuple[str, str], int]:
    """统计每个器件里同名的引脚有几个，用来决定要不要加 #编号。"""
    counts: dict[tuple[str, str], int] = {}
    for sheet in sheets:
        for net in sheet.get("nets", []):
            for pin in net.get("pins", []):
                key = (pin["ref"], pin.get("name") or pin["num"])
                counts[key] = counts.get(key, 0) + 1
    return counts


def pin_label(
    number: str,
    name: str | None,
    *,
    part: str = "",
    duplicate: bool = False,
) -> str:
    """网表引脚 → Board 里的引脚标签。**唯一实现**。

    `read_project` 读工程用它，基线比对算"应有端点"也用它——两边各写一份，
    迟早会对不上，而这一层要比的恰恰就是端点。规则：

    - 名字里的 #（STDBY#、CHRG#）去掉，BOM/规则里都写作 STDBY、CHRG；
    - PIN_MAP 认得的器件直接返回名字，connect 会换成引脚号；
    - 同名引脚用「名字#编号」区分，否则集合会把两个引脚并成一个。
    """
    raw = (name or "").strip()
    label = raw.rstrip("#").strip().upper() or str(number)
    mapping = pin_map_for(part)
    if mapping and label in mapping:
        return label
    if duplicate:
        return f"{label}#{number}"
    return label


def _pin_label(
    part: str,
    pin: dict,
    counts: dict[tuple[str, str], int],
) -> str:
    """`pin_label` 的工程侧包装：同名引脚要不要加 #编号，由 counts 决定。"""
    key = (pin["ref"], pin.get("name") or pin["num"])
    return pin_label(
        str(pin["num"]),
        pin.get("name"),
        part=part,
        duplicate=counts.get(key, 0) > 1,
    )


def _kind_of(ref: str) -> str:
    upper = ref.upper()
    for prefix, kind in _KIND_BY_PREFIX:
        if upper.startswith(prefix):
            return kind
    return "other"


def _find_bom(project: Path) -> Path | None:
    for folder in (project / "exports", project):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*BOM*.csv")):
            return path
    return None


def load_bom(path: str | Path | None) -> dict[str, Component]:
    """读 BOM。支持 UTF-16（客户端默认导出）与 UTF-8。"""
    if path is None:
        return {}
    raw = Path(path).read_bytes()
    text = _decode(raw)
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    if not reader.fieldnames or "Designator" not in reader.fieldnames:
        raise ReadError("BOM 里找不到 Designator 列，可能不是客户端导出的格式")

    components: dict[str, Component] = {}
    for row in reader:
        refs = [item.strip() for item in (row.get("Designator") or "").split(",") if item.strip()]
        value = (row.get("Value") or "").strip() or (row.get("Comment") or "").strip()
        part = (row.get("Manufacturer Part") or "").strip() or (row.get("Comment") or "").strip()
        package = (row.get("Footprint") or "").strip()
        for ref in refs:
            components[ref] = Component(
                ref=ref,
                value=value,
                part=part,
                package=package,
                kind=_kind_of(ref),
            )
    return components


def _load_components(path: Path | None) -> tuple[dict[str, Component], list[str]]:
    if path is None:
        return {}, ["没有找到 BOM，数值为空；依赖阻值容值的规则会判不了"]
    try:
        return load_bom(path), []
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return {}, [f"BOM 读取失败（{error}），数值为空"]


def _decode(raw: bytes) -> str:
    for encoding in ("utf-16", "utf-8-sig", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ReadError("BOM 的编码认不出来（试过 UTF-16 与 UTF-8）")


def _load_rails(
    rails: str | Path | dict[str, tuple[float, float]] | None,
) -> dict[str, tuple[float, float]]:
    if rails is None:
        return {}
    if isinstance(rails, (str, Path)):
        data = json.loads(Path(rails).read_text(encoding="utf-8"))
    else:
        data = rails

    result: dict[str, tuple[float, float]] = {}
    for net, span in data.items():
        if net.startswith("_"):  # _note 之类的说明字段
            continue
        if not isinstance(span, (list, tuple)) or len(span) != 2:
            raise ReadError(f"电压范围 {net} 必须写成 [最低, 最高]")
        low, high = float(span[0]), float(span[1])
        if low > high:
            raise ReadError(f"电压范围 {net} 的最低值大于最高值")
        result[str(net)] = (low, high)
    return result


@dataclass(frozen=True)
class ProjectDigest:
    """工程目录的内容指纹：文件数与整体 sha256。

    用来证明"这次运行没有动过输入工程"，比一句"我只读"有力：改版前后各算一次，
    两次相同才说明工程原样留在盘上。
    """

    files: int
    digest: str

    def summary(self) -> str:
        return f"{self.files} 个文件，sha256 {self.digest[:16]}"


def project_digest(project: str | Path) -> ProjectDigest:
    """算工程目录的指纹。只读：打开文件算哈希，不写、不改属性。

    算法：把「各文件 sha256 + 相对路径」按路径排序拼起来，再取一次 sha256。
    路径用 `/` 分隔，换机器也有可比性；文件多时结果不受遍历顺序影响。
    """
    root = Path(project)
    if not root.is_dir():
        raise ReadError(f"工程目录不存在：{root}")

    rows: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        rows.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {relative}")

    merged = hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()
    return ProjectDigest(files=len(rows), digest=merged)

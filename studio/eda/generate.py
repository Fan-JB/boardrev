"""Generate a folder-based EasyEDA Pro schematic project from JSON."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re


def uid(*parts):
    return sha256(json.dumps(parts).encode()).hexdigest()[:16]


def field(obj, key, kind):
    if not isinstance(obj, dict) or not isinstance(obj.get(key), kind) or not obj[key]:
        raise ValueError(f"{key}: expected a nonempty {kind.__name__}")
    return obj[key]


def file_name(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
        raise ValueError(f"Invalid file name: {name}")
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9]", name.upper()):
        raise ValueError(f"Reserved file name: {name}")
    return name


def read_spec(spec):
    project = file_name(field(spec, "project", str))
    sheets = defaultdict(list)
    pins = {}
    refs = set()
    for part in field(spec, "components", list):
        ref = field(part, "ref", str)
        if not re.fullmatch(r"[A-Z]+[0-9]+", ref) or ref in refs:
            raise ValueError(f"Invalid or duplicate reference: {ref}")
        refs.add(ref)
        field(part, "value", str)
        sheet = file_name(field(part, "sheet", str))
        sheets[sheet].append(part)
        for number, name in field(part, "pins", dict).items():
            if not re.fullmatch(r"[A-Za-z0-9]+", number) or not isinstance(name, str) or not name.strip():
                raise ValueError(f"Invalid pin: {ref}.{number}")
            pins[f"{ref}.{number}"] = sheet
    if len({name.casefold() for name in sheets}) != len(sheets):
        raise ValueError("Sheet names must be unique regardless of case")
    assigned = {}
    cross_sheet = set()
    for net, members in field(spec, "nets", dict).items():
        if not net.strip() or not isinstance(members, list) or len(members) < 2:
            raise ValueError(f"{net!r}: each net needs a name and at least two pins")
        for pin in members:
            if not isinstance(pin, str) or pin not in pins:
                raise ValueError(f"{net}: unknown pin {pin}")
            if pin in assigned:
                raise ValueError(f"Pin appears more than once: {pin}")
            assigned[pin] = net
        if len({pins[pin] for pin in members}) > 1:
            cross_sheet.add(net)
    nc = spec.get("no_connect", [])
    if not isinstance(nc, list):
        raise ValueError("no_connect must be a list")
    unused = set(pins) - assigned.keys()
    for pin in nc:
        if not isinstance(pin, str) or pin not in unused:
            raise ValueError(f"Invalid, connected or duplicate no-connect: {pin}")
        unused.remove(pin)
    if unused:
        raise ValueError(f"Unassigned pins: {', '.join(sorted(unused))}")
    return project, sheets, assigned, cross_sheet


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Document:
    def __init__(self, kind, uuid):
        self.kind = kind
        self.uuid = uuid
        body = dict(docType=kind, uuid=uuid, client=uid("studio"), updateTime=0,
                    version="0", editVersion="2.3.0", user={})
        self.lines = [compact({"type": "DOCHEAD"}) + "||" + compact(body) + "|\n"]

    def add(self, kind, record_id=None, **body):
        ticket = len(self.lines)
        record_id = record_id or uid(self.uuid, ticket)
        head = dict(type=kind, ticket=ticket, id=record_id)
        self.lines.append(compact(head) + "||" + compact(body) + "|\n")
        return record_id

    def attr(self, parent, key, value, x=None, y=None, align=None, **extra):
        return self.add("ATTR", parentId=parent, key=key, value=value, x=x, y=y,
                        rotation=0, color=None, fontFamily=None, fontSize=9,
                        fontWeight=False, italic=False, underline=False, align=align,
                        keyVisible=False, valueVisible=x is not None, fillColor=None,
                        zIndex=len(self.lines), **extra)


def library(namespace, title, designator, pins, port=False, mapping=None):
    symbol = Document("SYMBOL", uid(namespace, "symbol"))
    device = Document("DEVICE", uid(namespace, "device"))
    part_id = "pid" + uid(namespace, "part")
    rows = pin_rows(pins)
    bottom = -20 * (rows - 1) - 10
    width = max(90, max(map(len, pins.values())) * 7 + 10)
    symbol.add("META", "META", title=title, description="", tags=[],
               docType=19 if port else 2, source="")
    symbol.add("CANVAS", "CANVAS", originX=0, originY=0, yAxisDirection="up")
    symbol.add("PART", part_id, BBOX=[0, -7, 25, 7] if port else [-10, bottom, width, 10],
               title="")
    graphic = dict(partId=part_id, groupId="", locked=False, yAxisDirection="up")
    symbol.add("RECT", dotX1=5 if port else 0, dotY1=7 if port else 10,
               dotX2=25 if port else width, dotY2=-7 if port else bottom,
               radiusX=0, radiusY=0, rotation=0, strokeColor=None,
               strokeWidth=1, strokeStyle="SOLID", fillColor=None, fillStyle="NONE",
               zIndex=1, **graphic)
    endpoints = {}
    for index, (number, name) in enumerate(pins.items()):
        side = 1 if index >= rows else -1
        x, y = (0, 0) if port else (width + 10 if side == 1 else -10, -20 * (index % rows))
        pin = symbol.add("PIN", f"e{index + 1}", x=x, y=y, length=5 if port else 10,
                         display=True, rotation=180 if side == 1 else 0, color=None, pinShape="NONE",
                         zIndex=len(symbol.lines), **graphic)
        if port:
            symbol.attr(pin, "Pin Name", name, **graphic)
            symbol.attr(pin, "Pin Number", number, **graphic)
        else:
            symbol.attr(pin, "Pin Name", name, width - 4 if side == 1 else 4, y,
                        "RIGHT_MIDDLE" if side == 1 else "LEFT_MIDDLE", **graphic)
            symbol.attr(pin, "Pin Number", number, x - side * 3, y + 2,
                        "CENTER_BOTTOM", **graphic)
        symbol.attr(pin, "Pin Type", "Undefined", **graphic)
        endpoints[number] = (x, y, pin, side)
    attributes = dict(Symbol=symbol.uuid, Name=title, Description="",
                      SymbolName=compact(dict(name=title, uuid=symbol.uuid, source="")))
    if port:
        attributes["Global Net Name"] = title
    else:
        attributes["Designator"] = designator
    source = ""
    if mapping:
        source = mapping["source"]
        attributes.update({
            "Footprint": mapping["footprint"],
            "FootprintName": compact(dict(name=mapping["package"], uuid=mapping["footprint"],
                                          source=mapping["footprint_source"])),
            "Manufacturer Part": mapping["model"],
            "Manufacturer": mapping["manufacturer"],
            "Comment": mapping["comment"],
            "Supplier Footprint": mapping["package"],
            "Supplier": "LCSC",
            "Supplier Part": mapping["lcsc"],
            "Add into BOM": "yes",
            "Convert to PCB": "yes",
        })
    device.add("META", "META", title=title, tags=[], images=[], source=source, attributes=attributes)
    return symbol, device, part_id, endpoints


def pin_rows(pins):
    return (len(pins) + 1) // 2 if len(pins) > 12 else len(pins)


def place(page, symbol, device, part_id, x, y, title, ref=None, side=-1):
    attrs = dict(Footprints="[]", Devices="[]", FootprintName=None, DeviceName=None)
    if ref:
        attrs["DeviceName"] = compact(dict(uuid=device.uuid, name=title, source=""))
        attrs.update(pinClass={}, differentialPairClass={}, Symbols="[]")
    comp = page.add("COMPONENT", partId=part_id, x=x, y=y, rotation=180 if not ref and side < 0 else 0,
                    isMirror=False, attrs=attrs, zIndex=len(page.lines), yAxisDirection="up")
    page.attr(comp, "Symbol", symbol.uuid)
    page.attr(comp, "Device", device.uuid)
    if ref:
        page.attr(comp, "Designator", ref, x, y + 15, "LEFT_BOTTOM")
        page.attr(comp, "Name", title, x, y + 30, "LEFT_BOTTOM")
    else:
        page.attr(comp, "Global Net Name", title)
        page.attr(comp, "Name", title, x + side * 30, y,
                  "RIGHT_MIDDLE" if side < 0 else "LEFT_MIDDLE")
    return comp


def render_sheet(schematic_id, sheet_id, title, parts, assigned, cross_sheet, catalog):
    page = Document("SCH_PAGE", sheet_id)
    page.add("META", "META", title=title, schematic=schematic_id, source="", zIndex=1)
    page.add("CANVAS", "CANVAS", originX=0, originY=0, yAxisDirection="up")
    documents = []
    footprints = {}
    ports = {}
    row_y = -80
    for offset in range(0, len(parts), 4):
        row = parts[offset:offset + 4]
        for column, part in enumerate(row):
            x = 230 + 520 * column
            ref, value = part["ref"], part["value"]
            mapping = catalog["parts"][part["lcsc"]] if "lcsc" in part else None
            if mapping:
                footprint = mapping["footprint"]
                footprints[footprint] = catalog["documents"][footprint]
            symbol, device, part_id, endpoints = library(
                uid(sheet_id, ref), value, re.sub(r"[0-9]+$", "?", ref), part["pins"],
                mapping=mapping)
            documents.extend((symbol, device))
            comp = place(page, symbol, device, part_id, x, row_y, value, ref)
            for number, (dx, dy, pin_id, side) in endpoints.items():
                net = assigned.get(f"{ref}.{number}")
                pin_x, y = x + dx, row_y + dy
                if net is None:
                    page.attr(f"{comp}-{pin_id}", "NO_CONNECT", "yes", pin_x, y, "LEFT_BOTTOM")
                    continue
                end_x = pin_x + side * 25
                wire = page.add("WIRE", zIndex=len(page.lines), yAxisDirection="up")
                page.add("LINE", lineGroup=wire, startX=pin_x, startY=y, endX=end_x, endY=y,
                         yAxisDirection="up", strokeColor=None, strokeStyle=None,
                         strokeWidth=None, fillColor=None, fillStyle=None)
                if net in cross_sheet:
                    if net not in ports:
                        ports[net] = library(uid(sheet_id, net, "port"), net, None,
                                             {"1": "Pin1"}, port=True)[:3]
                        documents.extend(ports[net][:2])
                    place(page, *ports[net], end_x, y, net, side=side)
                else:
                    page.attr(wire, "NET", net, end_x + side * 5, y,
                              "RIGHT_MIDDLE" if side < 0 else "LEFT_MIDDLE")
        row_y -= 20 * max(pin_rows(part["pins"]) for part in row) + 75
    symbols = "".join(line for doc in documents if doc.kind == "SYMBOL" for line in doc.lines)
    devices = "".join(line for doc in documents if doc.kind == "DEVICE" for line in doc.lines)
    return symbols + "".join(footprints.values()) + devices + "".join(page.lines)


def generate(spec, output):
    project, sheets, assigned, cross_sheet = read_spec(spec)
    catalog = {}
    if any("lcsc" in part for parts in sheets.values() for part in parts):
        catalog = json.loads(Path(__file__).with_name("footprints.json").read_text(encoding="utf-8"))
        for parts in sheets.values():
            for part in parts:
                if "lcsc" not in part:
                    continue
                mapping = catalog["parts"].get(field(part, "lcsc", str))
                if mapping is None or set(part["pins"]) != set(mapping["pads"]):
                    raise ValueError(f'{part["ref"]}: no matching footprint for {part["lcsc"]}')
    board, schematic = uid(project, "board"), uid(project, "schematic")
    folder = Path("sch") / "Schematic1"
    profile = dict(boards={board: dict(uuid=board, title="Board1", zIndex=1)},
                   schematics={schematic: dict(uuid=schematic, name="Schematic1", board=board,
                                               source="", version="0", updateTime=0)},
                   sheets={}, pcbs={}, panels={}, blockSymbols={}, owner={"uuid": ""},
                   simSchematics={}, simulations={})
    config = Document("SCH", schematic)
    config.add("META", "META", title="Schematic1", source="", board=board, zIndex=None)
    files = {folder / "Schematic1.ecfg": "".join(config.lines),
             folder / "Schematic1.evar": ""}
    for index, (title, parts) in enumerate(sheets.items(), 1):
        sheet_id = uid(project, "sheet", title)
        profile["sheets"][sheet_id] = dict(uuid=sheet_id, title=title, schematic_uuid=schematic,
                                          zIndex=index, source="", version="0", updateTime=0)
        files[folder / f"{title}.esch2"] = render_sheet(
            schematic, sheet_id, title, parts, assigned, cross_sheet, catalog)
    index_file = Path(f"{project}.eprj3")
    default_sheet = next(iter(profile["sheets"]))
    files[index_file] = json.dumps(dict(name=project, format="folder", profile=profile,
                                       ticket=1, g_ticket=1, pcb_count=0, boards=[],
                                       default_sheet=default_sheet,
                                       config=dict(defaultSheet=default_sheet, settings={})),
                                   indent=2) + "\n"
    # Require a new directory so an input project or previous result cannot be overwritten.
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    for relative, content in files.items():
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    return output / index_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        project = generate(json.loads(args.spec.read_text(encoding="utf-8")), args.output)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(project)


if __name__ == "__main__":
    main()

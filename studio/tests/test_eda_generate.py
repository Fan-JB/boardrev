import copy
import json
from pathlib import Path
import tempfile
import unittest

from studio.eda.generate import generate


SPEC = Path(__file__).resolve().parents[1] / "eda" / "paperclimate.json"


def documents(path):
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        head, body = line[:-1].split("||", 1)
        head, body = json.loads(head), json.loads(body)
        if head["type"] == "DOCHEAD":
            current = result[body["uuid"]] = []
        else:
            current.append((head["type"], head["id"], body))
    return result


def attrs(records, parent):
    return {body["key"]: body["value"] for kind, _, body in records
            if kind == "ATTR" and body["parentId"] == parent}


class EdaGenerateTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads(SPEC.read_text(encoding="utf-8"))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / "project"

    def test_generates_reproducible_folder_index_and_pages(self):
        project = generate(self.spec, self.output)
        profile = json.loads(project.read_text(encoding="utf-8"))["profile"]
        self.assertEqual({sheet["title"] for sheet in profile["sheets"].values()},
                         {"Power", "Controller"})
        for uuid, sheet in profile["sheets"].items():
            schematic = sheet["schematic_uuid"]
            directory = self.output / "sch" / profile["schematics"][schematic]["name"]
            self.assertIn(schematic, documents(directory / "Schematic1.ecfg"))
            page = documents(directory / f'{sheet["title"]}.esch2')[uuid]
            self.assertEqual(page[0][2]["schematic"], schematic)
            self.assertEqual(page[1][0], "CANVAS")
        second = generate(self.spec, self.output.with_name("copy"))
        for path in self.output.rglob("*.*"):
            self.assertEqual(path.read_bytes(),
                             (second.parent / path.relative_to(self.output)).read_bytes())

    def test_rejects_missing_fields_before_output(self):
        del self.spec["components"][0]["pins"]
        with self.assertRaisesRegex(ValueError, "pins"):
            generate(self.spec, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_bad_net_references(self):
        for endpoint, message in [("J1.X", "unknown pin"), ("J1.A5", "more than once")]:
            with self.subTest(endpoint=endpoint):
                spec = copy.deepcopy(self.spec)
                spec["nets"]["USB_5V"].append(endpoint)
                with self.assertRaisesRegex(ValueError, message):
                    generate(spec, self.output)
                self.assertFalse(self.output.exists())

    def test_rejects_existing_output_without_modifying_it(self):
        self.output.mkdir()
        original = self.output / "PaperClimate.eprj3"
        original.write_bytes(b"existing project")
        with self.assertRaises(FileExistsError):
            generate(self.spec, self.output)
        self.assertEqual(original.read_bytes(), b"existing project")

    def test_embeds_a_matching_footprint_for_each_device(self):
        generate(self.spec, self.output)
        parts = {part["ref"]: part for part in self.spec["components"]}
        seen = set()
        for path in self.output.rglob("*.esch2"):
            docs = documents(path)
            page = next(reversed(docs.values()))
            for kind, record_id, _ in page:
                if kind != "COMPONENT":
                    continue
                values = attrs(page, record_id)
                if "Global Net Name" in values:
                    continue
                ref = values["Designator"]
                part = parts[ref]
                device = docs[values["Device"]][0][2]["attributes"]
                self.assertEqual(device["Supplier Part"], part["lcsc"])
                self.assertTrue(device["Manufacturer"])
                self.assertTrue(device["Comment"])
                footprint = docs[device["Footprint"]]
                self.assertEqual({pad["num"] for kind, _, pad in footprint
                                  if kind == "PAD" and pad.get("num")}, set(part["pins"]))
                seen.add(ref)
        self.assertEqual(seen, set(parts))

    def test_emitted_symbol_pins_resolve_to_expected_nets(self):
        generate(self.spec, self.output)
        actual = {}
        no_connect = set()
        parts = {part["ref"]: part for part in self.spec["components"]}
        for path in self.output.rglob("*.esch2"):
            docs = documents(path)
            page = next(reversed(docs.values()))
            positions = {}
            ports = {}
            for kind, record_id, body in page:
                if kind != "COMPONENT":
                    continue
                values = attrs(page, record_id)
                symbol = docs[values["Symbol"]]
                self.assertIn(values["Device"], docs)
                if "Global Net Name" in values:
                    ports[(body["x"], body["y"])] = values["Global Net Name"]
                    continue
                ref = values["Designator"]
                self.assertEqual(values["Name"], parts[ref]["value"])
                for pin_kind, pin_id, pin in symbol:
                    if pin_kind != "PIN":
                        continue
                    values = attrs(symbol, pin_id)
                    number = values["Pin Number"]
                    self.assertEqual(values["Pin Name"], parts[ref]["pins"][number])
                    endpoint = f"{ref}.{number}"
                    position = body["x"] + pin["x"], body["y"] + pin["y"]
                    self.assertNotIn(position, positions)
                    positions[position] = endpoint
                    if attrs(page, f"{record_id}-{pin_id}").get("NO_CONNECT") == "yes":
                        no_connect.add(endpoint)
            wires = {record_id for kind, record_id, _ in page if kind == "WIRE"}
            for kind, _, line in page:
                if kind != "LINE":
                    continue
                self.assertIn(line["lineGroup"], wires)
                pin = positions[line["startX"], line["startY"]]
                self.assertNotIn(pin, actual)
                label = attrs(page, line["lineGroup"]).get("NET")
                actual[pin] = label if label else ports[line["endX"], line["endY"]]
        self.assertEqual(actual, {pin: net for net, members in self.spec["nets"].items()
                                  for pin in members})
        self.assertEqual(no_connect, set(self.spec["no_connect"]))

from dataclasses import replace
import json
from math import nextafter
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from studio.gates import BomCostGate, DfmGate, ErcDrcGate, PowerBudgetGate
from studio.models import (BomItem, BomPart, BomPlan, EvidencePack, GateResult, GateStatus,
                           ProductContract)
from studio.reviewer import contract_snapshot, review


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "studio" / "examples" / "paperclimate.json"

TEN_MINUTE_CONTRACT = ProductContract(
    "PaperClimate", 120, 600, 2000, 50, 2, True,
    active_current_ma=80, active_duration_s=2, min_runtime_hours=8760,
)
TWENTY_MINUTE_CONTRACT = replace(TEN_MINUTE_CONTRACT, refresh_interval_s=1200)


class StudioTests(unittest.TestCase):
    contract = ProductContract("PaperClimate", 120, 600, 2000, 50, 2, True)
    bom = BomPlan((BomItem("module", 3, 0.1, True),), 2)

    def test_rejects_zero_refresh_interval(self):
        with self.assertRaises(ValueError):
            replace(self.contract, refresh_interval_s=0)

    def test_rejects_invalid_bom_quantity(self):
        with self.assertRaises(ValueError):
            BomItem("module", True, 10)

    def test_rejects_incomplete_active_phase(self):
        with self.assertRaises(ValueError):
            replace(self.contract, active_current_ma=80)

    def test_exact_cost_at_limit(self):
        result = BomCostGate().evaluate(replace(self.contract, bom_limit_cny=0.3), self.bom)
        self.assertEqual(result.status, GateStatus.PASS)
        self.assertEqual(result.metrics["total_cost_cny"], 0.3)

    def test_cost_above_limit(self):
        result = BomCostGate().evaluate(replace(self.contract, bom_limit_cny=0.29), self.bom)
        self.assertEqual(result.status, GateStatus.FAIL)

    def test_power_budget_formula(self):
        contract = replace(self.contract, active_current_ma=80, active_duration_s=2,
                           min_runtime_hours=6000)
        result = PowerBudgetGate().evaluate(contract, self.bom)
        average = (80 * 2 + 0.05 * 598) / 600
        self.assertAlmostEqual(result.metrics["average_current_ma"], average)
        self.assertAlmostEqual(result.metrics["runtime_hours"], 2000 / average)
        self.assertEqual(result.status, GateStatus.PASS)
        self.assertEqual(PowerBudgetGate().evaluate(
            replace(contract, min_runtime_hours=7000), self.bom).status, GateStatus.FAIL)

    def test_ten_minute_refresh_fails_one_year_target(self):
        result = PowerBudgetGate().evaluate(TEN_MINUTE_CONTRACT, self.bom)
        self.assertAlmostEqual(result.metrics["runtime_hours"], 6319.11532385466, places=6)
        self.assertEqual(result.status, GateStatus.FAIL)

    def test_twenty_minute_refresh_passes_one_year_target(self):
        result = PowerBudgetGate().evaluate(TWENTY_MINUTE_CONTRACT, self.bom)
        self.assertAlmostEqual(result.metrics["runtime_hours"], 10914.051841746248, places=6)
        self.assertEqual(result.status, GateStatus.PASS)

    def test_power_budget_boundary_at_one_year(self):
        # This duty cycle and current pair give exactly 0.25 mA on average.
        contract = replace(self.contract, refresh_interval_s=4, active_current_ma=0.625,
                           active_duration_s=1, sleep_current_ua=125,
                           battery_capacity_mah=2190, min_runtime_hours=8760)
        gate = PowerBudgetGate()
        at_target = gate.evaluate(contract, self.bom)
        self.assertEqual(at_target.metrics["runtime_hours"], 8760)
        self.assertEqual(at_target.status, GateStatus.PASS)

        just_below = gate.evaluate(
            replace(contract, battery_capacity_mah=nextafter(2190, 0)), self.bom)
        self.assertEqual(just_below.metrics["runtime_hours"], nextafter(8760, 0))
        self.assertEqual(just_below.status, GateStatus.FAIL)

    def test_missing_active_phase(self):
        self.assertEqual(PowerBudgetGate().evaluate(self.contract, self.bom).status,
                         GateStatus.UNVERIFIABLE)

    def test_erc_drc_command_is_a_placeholder(self):
        result = ErcDrcGate(("nonexistent-tool",)).evaluate(self.contract, self.bom)
        self.assertEqual(result.status, GateStatus.UNVERIFIABLE)

    def test_native_erc_gate_distinguishes_strict_failures_from_missing_pcb_drc(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "erc.json"
            gate = ErcDrcGate(native_erc=path)
            for violations, expected in (
                ([], GateStatus.UNVERIFIABLE),
                ([{"type": "warn"}], GateStatus.FAIL),
                ([{"type": "fatalError"}, {"type": "error"}], GateStatus.FAIL),
            ):
                with self.subTest(violations=violations):
                    path.write_text(json.dumps({"ok": True, "value": {"result": violations}}),
                                    encoding="utf-8")
                    result = gate.evaluate(self.contract, self.bom)
                    self.assertEqual(result.status, expected)
                    self.assertEqual(sum(result.metrics.values()), len(violations))

    def test_native_erc_gate_rejects_incomplete_results(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "erc.json"
            gate = ErcDrcGate(native_erc=path)
            for payload in (
                {"ok": False, "value": {"result": []}},
                {"ok": True, "value": {"result": False}},
                {"ok": True, "value": {"result": [{"type": "unknown"}]}},
            ):
                with self.subTest(payload=payload):
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        gate.evaluate(self.contract, self.bom)

    def test_dfm_three_states(self):
        contract = replace(self.contract, max_board_size_mm=(50, 75))
        gate = DfmGate()
        self.assertEqual(gate.evaluate(contract, self.bom).status, GateStatus.UNVERIFIABLE)
        self.assertEqual(gate.evaluate(contract, replace(self.bom, board_size_mm=(50, 75))).status,
                         GateStatus.PASS)
        self.assertEqual(gate.evaluate(contract, replace(self.bom, board_size_mm=(51, 75))).status,
                         GateStatus.FAIL)
        self.assertEqual(gate.evaluate(contract, replace(self.bom, board_layers=4)).status,
                         GateStatus.FAIL)
        unsuitable = replace(self.bom, items=(BomItem("module", 1, 1, False),))
        self.assertEqual(gate.evaluate(contract, unsuitable).status, GateStatus.FAIL)

    def test_dfm_checks_components_within_a_priced_group(self):
        parts = (BomPart("R1", True), BomPart("U1", False), BomPart("Q1"))
        bom = BomPlan((BomItem("group", 1, 1, parts=parts),), 2)
        result = DfmGate().evaluate(self.contract, bom)
        self.assertEqual(result.status, GateStatus.FAIL)
        self.assertIn("unsuitable for hand soldering: U1", result.message)
        self.assertIn("hand-solder suitability: Q1", result.message)
        self.assertNotIn("R1", result.message)

    def test_contract_snapshot_hashes_file_without_proposal(self):
        digest, summary = contract_snapshot(EXAMPLE)
        self.assertEqual(len(digest), 64)
        self.assertNotIn("bom_proposal", summary)
        self.assertEqual(summary["refresh_interval_s"], 1200)
        self.assertEqual(summary["min_runtime_hours"], 8760)

    def test_review_aggregates_gate_results(self):
        pack = EvidencePack("PaperClimate", (
            GateResult("erc_drc", GateStatus.UNVERIFIABLE, "missing ERC/DRC", {}),
            GateResult("bom_cost", GateStatus.PASS, "Within the BOM cap.",
                       {"total_cost_cny": 96.0}),
            GateResult("power_budget", GateStatus.PASS, "Estimated runtime meets target.", {}),
            GateResult("dfm", GateStatus.UNVERIFIABLE, "Missing board layer count", {}),
        ))
        report = review(pack, contract_sha256="a" * 64, contract_summary={"name": "PaperClimate"},
                        generated_at="2026-12-11T00:00:00+00:00")
        self.assertEqual(report.verdict, GateStatus.UNVERIFIABLE)
        self.assertEqual(len(report.gates), 4)
        self.assertEqual(report.generated_at, "2026-12-11T00:00:00+00:00")
        self.assertIn("erc_drc: UNVERIFIABLE - missing ERC/DRC", report.issues)
        self.assertIn("dfm: UNVERIFIABLE - Missing board layer count", report.issues)
        self.assertFalse(any(issue.startswith("bom_cost") for issue in report.issues))

    def test_review_fail_outranks_unverifiable(self):
        pack = EvidencePack("PaperClimate", (
            GateResult("erc_drc", GateStatus.UNVERIFIABLE, "missing ERC/DRC", {}),
            GateResult("bom_cost", GateStatus.FAIL, "BOM cap exceeded.", {}),
            GateResult("power_budget", GateStatus.PASS, "Estimated runtime meets target.", {}),
            GateResult("dfm", GateStatus.PASS, "Supplied planning data meets DFM rules.", {}),
        ))
        report = review(pack, contract_sha256="b" * 64, contract_summary={})
        self.assertEqual(report.verdict, GateStatus.FAIL)
        self.assertIn("bom_cost: FAIL - BOM cap exceeded.", report.issues)

    def test_review_missing_required_gate_is_unverifiable(self):
        pack = EvidencePack("PaperClimate", (
            GateResult("bom_cost", GateStatus.PASS, "Within the BOM cap.", {}),
        ))
        report = review(pack, contract_sha256="c" * 64, contract_summary={})
        self.assertEqual(report.verdict, GateStatus.UNVERIFIABLE)
        joined = " ".join(report.issues)
        for name in ("erc_drc", "power_budget", "dfm"):
            self.assertIn(f"{name}: UNVERIFIABLE - required gate result is missing", joined)

    def test_missing_erc_and_dfm_data_is_unverifiable(self):
        bom = BomPlan((BomItem("module", 3, 0.1),))
        gates = (ErcDrcGate(), BomCostGate(), PowerBudgetGate(), DfmGate())
        pack = EvidencePack("PaperClimate",
                            tuple(gate.evaluate(TWENTY_MINUTE_CONTRACT, bom) for gate in gates))
        report = review(pack, contract_sha256="d" * 64, contract_summary={})
        statuses = {gate.gate: gate.status for gate in report.gates}
        self.assertEqual(statuses["erc_drc"], GateStatus.UNVERIFIABLE)
        self.assertEqual(statuses["dfm"], GateStatus.UNVERIFIABLE)
        self.assertEqual(statuses["power_budget"], GateStatus.PASS)
        self.assertEqual(report.verdict, GateStatus.UNVERIFIABLE)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "studio.cli", *args], cwd=ROOT,
                              capture_output=True, text=True)

    def test_commands_end_to_end(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            plan, bom, evidence, reviewed = (base / f"{name}.json" for name in
                                             ("plan", "bom", "evidence", "review"))
            report_dir = base / "report"
            for args in (
                ("plan", "--contract", EXAMPLE, "--out", plan),
                ("bom", "--contract", EXAMPLE, "--out", bom),
                ("gate", "--contract", EXAMPLE, "--bom", bom, "--out", evidence),
                ("review", "--contract", EXAMPLE, "--evidence", evidence, "--out", reviewed),
                ("report", "--contract", EXAMPLE, "--evidence", evidence, "--out-dir", report_dir),
            ):
                proc = self.cli(*args)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(plan.read_text(encoding="utf-8"))["contract"]["name"],
                             "PaperClimate")
            self.assertEqual(len(json.loads(bom.read_text(encoding="utf-8"))["items"]), 8)

            pack = json.loads(evidence.read_text(encoding="utf-8"))
            self.assertEqual(pack["results"][1]["metrics"]["total_cost_cny"], 96)
            power_budget = next(result for result in pack["results"]
                                if result["gate"] == "power_budget")
            self.assertEqual(power_budget["metrics"]["min_runtime_hours"], 8760)
            self.assertEqual(power_budget["status"], "PASS")
            self.assertAlmostEqual(power_budget["metrics"]["runtime_hours"], 10914.051841746248)
            self.assertEqual(pack["status"], "UNVERIFIABLE")

            reviewed_pack = json.loads(reviewed.read_text(encoding="utf-8"))
            self.assertEqual(reviewed_pack["verdict"], "UNVERIFIABLE")
            self.assertEqual(len(reviewed_pack["gates"]), 4)
            self.assertEqual(len(reviewed_pack["contract"]["sha256"]), 64)

            report = json.loads((report_dir / "evidence-pack.json").read_text(encoding="utf-8"))
            self.assertEqual(report["verdict"], "UNVERIFIABLE")
            self.assertEqual(report["contract"]["summary"]["refresh_interval_s"], 1200)
            self.assertEqual(len(report["contract"]["sha256"]), 64)
            markdown = (report_dir / "evidence-pack.md").read_text(encoding="utf-8")
            self.assertIn(report["contract"]["sha256"], markdown)
            self.assertIn("power_budget", markdown)
            self.assertIn("evidence.json", markdown)

    def test_cli_refuses_to_overwrite_input(self):
        with tempfile.TemporaryDirectory() as directory:
            contract = Path(directory) / "contract.json"
            original = EXAMPLE.read_bytes()
            contract.write_bytes(original)
            proc = self.cli("bom", "--contract", contract, "--out", contract)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("output path must differ", proc.stderr)
            self.assertEqual(contract.read_bytes(), original)

    def test_report_refuses_to_overwrite_existing_pack(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            bom, evidence = base / "bom.json", base / "evidence.json"
            self.assertEqual(self.cli("bom", "--contract", EXAMPLE, "--out", bom).returncode, 0)
            self.assertEqual(self.cli("gate", "--contract", EXAMPLE, "--bom", bom,
                                      "--out", evidence).returncode, 0)
            report_dir = base / "report"
            report_dir.mkdir()
            existing = report_dir / "evidence-pack.json"
            existing.write_text("original\n", encoding="utf-8")
            proc = self.cli("report", "--contract", EXAMPLE, "--evidence", evidence,
                            "--out-dir", report_dir)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("refusing to overwrite existing file", proc.stderr)
            self.assertEqual(existing.read_text(encoding="utf-8"), "original\n")
            self.assertFalse((report_dir / "evidence-pack.md").exists())

"""Offline verification gates for planning inputs."""

from abc import ABC, abstractmethod
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from .models import BomPlan, GateResult, GateStatus, ProductContract


class Gate(ABC):
    @abstractmethod
    def evaluate(self, contract: ProductContract, bom: BomPlan) -> GateResult:
        """Evaluate supplied evidence without performing external operations."""


class ErcDrcGate(Gate):
    def __init__(self, command: tuple[str, ...] | None = None, *, native_erc: Path | None = None):
        self.command = command
        self.native_erc = native_erc

    def evaluate(self, contract, bom):
        if self.native_erc is None:
            return GateResult("erc_drc", GateStatus.UNVERIFIABLE,
                              "ERC/DRC requires an external tool and its results.", {})

        source = self.native_erc.read_bytes()
        evidence = json.loads(source.decode("utf-8"))
        if not isinstance(evidence, dict) or evidence.get("ok") is not True:
            raise ValueError("Native ERC evidence requires a successful JLCEDA invoke.")
        value = evidence.get("value")
        if not isinstance(value, dict) or not isinstance(value.get("result"), list):
            raise ValueError("Native ERC evidence requires a structured result array.")
        counts = {"fatalError": 0, "error": 0, "warn": 0}
        for violation in value["result"]:
            if not isinstance(violation, dict) or not isinstance(violation.get("type"), str):
                raise ValueError("Native ERC violations require a severity.")
            severity = violation["type"]
            if severity not in counts:
                raise ValueError(f"Unknown native ERC severity: {severity}")
            counts[severity] += 1
        failed = any(counts.values())
        message = ("JLCEDA schematic ERC reported violations in strict mode." if failed
                   else "JLCEDA schematic ERC returned no violations. PCB DRC evidence is required.")
        message += f" Source {self.native_erc.name}, SHA-256 {hashlib.sha256(source).hexdigest()}."
        return GateResult("erc_drc", GateStatus.FAIL if failed else GateStatus.UNVERIFIABLE,
                          message, {"erc_fatal_errors": counts["fatalError"],
                                    "erc_errors": counts["error"], "erc_warnings": counts["warn"]})


class BomCostGate(Gate):
    def evaluate(self, contract, bom):
        total = bom.total_cost_cny
        passed = total <= Decimal(str(contract.bom_limit_cny))
        return GateResult(
            "bom_cost", GateStatus.PASS if passed else GateStatus.FAIL,
            "Within the BOM cap." if passed else "BOM cap exceeded.",
            {"total_cost_cny": float(total), "limit_cny": contract.bom_limit_cny},
        )


class PowerBudgetGate(Gate):
    def evaluate(self, contract, bom):
        if contract.active_current_ma is None:
            return GateResult("power_budget", GateStatus.UNVERIFIABLE,
                              "Active current and duration are required.", {})
        duty = contract.active_duration_s / contract.refresh_interval_s
        average = duty * contract.active_current_ma + (1 - duty) * contract.sleep_current_ua / 1000
        metrics = {"duty_cycle": duty, "average_current_ma": average}
        if average == 0:
            return GateResult("power_budget", GateStatus.UNVERIFIABLE,
                              "Zero average current cannot produce a finite runtime estimate.", metrics)
        runtime = contract.battery_capacity_mah / average
        metrics["runtime_hours"] = runtime
        if contract.min_runtime_hours is None:
            return GateResult("power_budget", GateStatus.UNVERIFIABLE,
                              "Estimated runtime requires a minimum target for comparison.", metrics)
        metrics["min_runtime_hours"] = contract.min_runtime_hours
        passed = runtime >= contract.min_runtime_hours
        return GateResult("power_budget", GateStatus.PASS if passed else GateStatus.FAIL,
                          "Estimated runtime meets target." if passed else "Estimated runtime is below target.",
                          metrics)


class DfmGate(Gate):
    def evaluate(self, contract, bom):
        failures = []
        missing = []
        metrics = {}
        if bom.board_layers is None:
            missing.append("board layer count")
        else:
            metrics["planned_board_layers"] = bom.board_layers
            if bom.board_layers > contract.max_board_layers:
                failures.append("layer cap exceeded")
        if contract.hand_solder:
            assembly = [(part.ref, part.hand_solderable)
                        for item in bom.items for part in item.parts]
            assembly.extend((item.name, item.hand_solderable) for item in bom.items
                            if not item.parts or item.hand_solderable is False)
            unsuitable = [name for name, suitability in assembly if suitability is False]
            unconfirmed = [name for name, suitability in assembly if suitability is None]
            if unsuitable:
                failures.append("unsuitable for hand soldering: " + ", ".join(unsuitable))
            if unconfirmed:
                missing.append("hand-solder suitability: " + ", ".join(unconfirmed))
        if contract.max_board_size_mm is not None:
            if bom.board_size_mm is None:
                missing.append("board dimensions")
            elif any(actual > limit for actual, limit in
                     zip(bom.board_size_mm, contract.max_board_size_mm)):
                failures.append("board dimensions exceed limit")
        if failures:
            message = ", ".join(failures)
            if missing:
                message += ". Missing " + ", ".join(missing)
            return GateResult("dfm", GateStatus.FAIL, message, metrics)
        if missing:
            return GateResult("dfm", GateStatus.UNVERIFIABLE, "Missing " + ", ".join(missing), metrics)
        return GateResult("dfm", GateStatus.PASS, "Supplied planning data meets DFM rules.", metrics)

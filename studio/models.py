"""Validated JSON-facing models for hardware delivery planning."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from math import isfinite


def number(name, value, *, positive=False):
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite nonnegative number")
    if positive and value == 0:
        raise ValueError(f"{name} must be positive")


def integer(name, value):
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def nonempty(name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")


@dataclass(frozen=True)
class BomPart:
    ref: str
    hand_solderable: bool | None = None

    def __post_init__(self):
        nonempty("reference designator", self.ref)
        if self.hand_solderable is not None and type(self.hand_solderable) is not bool:
            raise ValueError("hand_solderable must be a boolean")


@dataclass(frozen=True)
class BomItem:
    name: str
    quantity: int
    unit_cost_cny: float
    hand_solderable: bool | None = None
    parts: tuple[BomPart, ...] = ()

    def __post_init__(self):
        nonempty("name", self.name)
        integer("quantity", self.quantity)
        number("unit_cost_cny", self.unit_cost_cny)
        if self.hand_solderable is not None and type(self.hand_solderable) is not bool:
            raise ValueError("hand_solderable must be a boolean")
        if not isinstance(self.parts, tuple) or not all(isinstance(part, BomPart) for part in self.parts):
            raise ValueError("parts must be a tuple of BomPart")

    @property
    def cost_cny(self):
        return self.quantity * Decimal(str(self.unit_cost_cny))


@dataclass(frozen=True)
class BomPlan:
    items: tuple[BomItem, ...]
    board_layers: int | None = None
    board_size_mm: tuple[float, float] | None = None

    def __post_init__(self):
        if not isinstance(self.items, tuple) or not self.items or not all(
            isinstance(item, BomItem) for item in self.items
        ):
            raise ValueError("items must contain at least one BomItem")
        if self.board_layers is not None:
            integer("board_layers", self.board_layers)
        if self.board_size_mm is not None:
            dimensions("board_size_mm", self.board_size_mm)

    @property
    def total_cost_cny(self):
        return sum(item.cost_cny for item in self.items)


def dimensions(name, value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{name} must contain width and height")
    for dimension in value:
        number(name, dimension, positive=True)


@dataclass(frozen=True)
class ProductContract:
    name: str
    bom_limit_cny: float
    refresh_interval_s: float
    battery_capacity_mah: float
    sleep_current_ua: float
    max_board_layers: int
    hand_solder: bool
    active_current_ma: float | None = None
    active_duration_s: float | None = None
    min_runtime_hours: float | None = None
    max_board_size_mm: tuple[float, float] | None = None

    def __post_init__(self):
        nonempty("name", self.name)
        number("bom_limit_cny", self.bom_limit_cny, positive=True)
        number("refresh_interval_s", self.refresh_interval_s, positive=True)
        number("battery_capacity_mah", self.battery_capacity_mah, positive=True)
        number("sleep_current_ua", self.sleep_current_ua)
        integer("max_board_layers", self.max_board_layers)
        if type(self.hand_solder) is not bool:
            raise ValueError("hand_solder must be a boolean")
        if (self.active_current_ma is None) != (self.active_duration_s is None):
            raise ValueError("active current and duration must be provided together")
        if self.active_current_ma is not None:
            number("active_current_ma", self.active_current_ma)
            number("active_duration_s", self.active_duration_s, positive=True)
            if self.active_duration_s > self.refresh_interval_s:
                raise ValueError("active duration cannot exceed the refresh interval")
        if self.min_runtime_hours is not None:
            number("min_runtime_hours", self.min_runtime_hours, positive=True)
        if self.max_board_size_mm is not None:
            dimensions("max_board_size_mm", self.max_board_size_mm)


class GateStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNVERIFIABLE = "UNVERIFIABLE"


@dataclass(frozen=True)
class GateResult:
    gate: str
    status: GateStatus
    message: str
    metrics: dict[str, float]

    def __post_init__(self):
        nonempty("gate", self.gate)
        nonempty("message", self.message)
        if not isinstance(self.status, GateStatus):
            raise ValueError("invalid gate status")
        if not isinstance(self.metrics, dict):
            raise ValueError("metrics must be a dictionary")
        for key, value in self.metrics.items():
            nonempty("metric name", key)
            number(key, value)


@dataclass(frozen=True)
class EvidencePack:
    product: str
    results: tuple[GateResult, ...]

    def __post_init__(self):
        nonempty("product", self.product)
        if not isinstance(self.results, tuple) or not self.results or not all(
            isinstance(result, GateResult) for result in self.results
        ):
            raise ValueError("results must contain at least one GateResult")
        if len({result.gate for result in self.results}) != len(self.results):
            raise ValueError("gate names must be unique")

    @property
    def status(self):
        statuses = {result.status for result in self.results}
        if GateStatus.FAIL in statuses:
            return GateStatus.FAIL
        if GateStatus.UNVERIFIABLE in statuses:
            return GateStatus.UNVERIFIABLE
        return GateStatus.PASS

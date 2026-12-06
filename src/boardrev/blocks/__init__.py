"""功能块库。

块是 BoardRev 的"词汇表"：IR 描述要什么，块库提供能拼出它的零件。
新增品类是往 REGISTRY 里加块，装配逻辑不需要改。
"""

from __future__ import annotations

from .base import BlockDef, Bus, BusPort, PowerPort
from .power_liion import POWER_LIION
from .power_usb import POWER_USB_C

ALL_BLOCKS: tuple[BlockDef, ...] = (POWER_USB_C, POWER_LIION)

REGISTRY: dict[str, BlockDef] = {block.key: block for block in ALL_BLOCKS}

__all__ = [
    "ALL_BLOCKS",
    "REGISTRY",
    "BlockDef",
    "Bus",
    "BusPort",
    "PowerPort",
]

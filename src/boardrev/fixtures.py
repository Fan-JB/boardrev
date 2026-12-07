"""夹具：一张"改好了"的 555 呼吸灯板。

它不是练习板本身，而是同拓扑的修正版——练习板上那三处已知缺陷都修掉了：

- DW01A 的 VDD 经 330Ω 接电芯，并配 0.1µF 去耦；
- CS 经 1kΩ 接地；
- 555 换成 C 级（TLC555CDR，2V 起），定时电阻 R6 增到 220kΩ，不起振的问题消失；
- 定时电容改用非陶瓷封装（薄膜/钽），偏压降容不适用；
- 555 的 VCC_SW 补 0.1µF 去耦。

这张板是缺陷注入基准的对照组：不注入任何缺陷时，它应当零误报。
改动它之前先想清楚——基准报告里的数字都建立在这张板上。

注意：它和 `tests/test_checks.py` 里的 `build_practice_board()` 不是同一张。
那个是**有缺陷的原始设计**，用来验证"该报的报了"；这个修好了，用来验证
"不该报的没报"。两张都要留着。
"""

from __future__ import annotations

from .model import Board, Component


def practice_board() -> Board:
    board = Board()
    # 电芯 2.4V（DW01A 过放点）~4.2V（TP4056 充满）；开关之后同一电压域。
    board.set_rail("VBAT", 2.4, 4.2)
    board.set_rail("VCC_SW", 2.4, 4.2)

    board.add(Component("J1", part="TYPE-C-31-M-12", kind="connector"))
    board.add(Component("J2", part="XH2.54-2P", kind="connector"))
    board.add(Component("SW1", part="SS-12D00-G3", kind="other"))

    board.add(Component("U2", part="TP4056-42-ESOP8", kind="ic"))
    board.add(Component("U3", part="DW01A", kind="ic"))
    board.add(Component("Q1", part="8205A", kind="ic"))
    board.add(Component("U1", part="TLC555CDR", kind="ic"))
    board.add(Component("Q2", part="S8050", kind="ic"))

    board.add(Component("R1", value="10kΩ", package="R0603", kind="resistor"))
    board.add(Component("R2", value="100kΩ", package="R0603", kind="resistor"))
    board.add(Component("R3", value="2.4kΩ", package="R0603", kind="resistor"))
    board.add(Component("R4", value="5.1kΩ", package="R0603", kind="resistor"))
    board.add(Component("R5", value="5.1kΩ", package="R0603", kind="resistor"))
    board.add(Component("R6", value="220kΩ", package="R0603", kind="resistor"))
    board.add(Component("R7", value="100Ω", package="R0603", kind="resistor"))
    board.add(Component("R10", value="330Ω", package="R0603", kind="resistor"))
    board.add(Component("R11", value="1kΩ", package="R0603", kind="resistor"))

    board.add(Component("C1", value="10uF", package="CAP-TH_10uF", kind="capacitor"))
    board.add(Component("C2", value="10uF", package="C0603", kind="capacitor"))
    board.add(Component("C3", value="10uF", package="C0603", kind="capacitor"))
    board.add(Component("C4", value="10nF", package="C0603", kind="capacitor"))
    board.add(Component("C5", value="0.1uF", package="C0603", kind="capacitor"))
    board.add(Component("C6", value="0.1uF", package="C0603", kind="capacitor"))

    board.add(Component("LED1", part="KT-0603R", kind="led"))

    # 输入与充电
    for pin in ("VBUS", "GND", "CC1", "CC2"):
        board.connect({"VBUS": "VBUS", "GND": "GND", "CC1": "CC1", "CC2": "CC2"}[pin], "J1", pin)
    board.connect("CC1", "R4", "1")
    board.connect("GND", "R4", "2")
    board.connect("CC2", "R5", "1")
    board.connect("GND", "R5", "2")
    board.connect("VBUS", "U2", "VCC")
    board.connect("VBUS", "U2", "CE")
    board.connect("VBUS", "C2", "1")
    board.connect("GND", "C2", "2")
    board.connect("PROG", "U2", "PROG")
    board.connect("PROG", "R3", "1")
    board.connect("GND", "R3", "2")
    board.connect("GND", "U2", "TEMP")
    board.connect("GND", "U2", "GND")

    # 电池与保护（VDD 经 R10 接电芯，CS 经 R11 接地——练习板上缺的就是这两处）
    board.connect("VBAT", "U2", "BAT")
    board.connect("VBAT", "J2", "BAT+")
    board.connect("VBAT", "C3", "1")
    board.connect("GND", "C3", "2")
    board.connect("VBAT", "R10", "2")
    board.connect("VDD_DW", "R10", "1")
    board.connect("VDD_DW", "U3", "VDD")
    board.connect("VDD_DW", "C5", "1")
    board.connect("GND", "C5", "2")
    board.connect("BM", "J2", "BM")
    board.connect("BM", "U3", "VSS")
    board.connect("BM", "Q1", "S1")
    board.connect("GND", "Q1", "S2")
    board.connect("CS", "U3", "CSI")
    board.connect("CS", "R11", "1")
    board.connect("GND", "R11", "2")

    # 555 定时与驱动
    board.connect("VBAT", "SW1", "1")
    board.connect("VCC_SW", "SW1", "2")
    board.connect("VCC_SW", "U1", "VDD")
    board.connect("VCC_SW", "U1", "RESET")
    board.connect("VCC_SW", "C6", "1")
    board.connect("GND", "C6", "2")
    board.connect("VCC_SW", "R1", "1")
    board.connect("DISCH", "R1", "2")
    board.connect("DISCH", "U1", "DISCH")
    board.connect("DISCH", "R2", "1")
    board.connect("TRI", "R2", "2")
    board.connect("TRI", "U1", "TRIG")
    board.connect("TRI", "U1", "THRES")
    board.connect("TRI", "C1", "1")
    board.connect("GND", "C1", "2")
    board.connect("TRI", "R6", "1")
    board.connect("BASE", "R6", "2")
    board.connect("BASE", "Q2", "B")
    board.connect("GND", "Q2", "E")
    board.connect("GND", "U1", "GND")
    board.connect("LEDA", "R7", "2")
    board.connect("VBAT", "R7", "1")
    board.connect("LEDA", "LED1", "A")
    board.connect("LEDC", "LED1", "K")
    board.connect("LEDC", "Q2", "C")

    return board

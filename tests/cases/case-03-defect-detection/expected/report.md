不通过 8 条，无法判定 0 条，通过 3 条规则。

== 不通过 ==
[error] power.cc_pulldown USB-C 受电端 CC 下拉
  CC1 上没有 5.1kΩ 下拉到 GND，主机不会给这块板供电
  证据：J1-CC1
  出处：USB Type-C 规范：受电设备（sink）在 CC1 与 CC2 上各接 5.1kΩ 下拉（Rd）；主机靠它识别出「对面是一台要电的设备」，缺了就不供电

[error] power.cc_pulldown USB-C 受电端 CC 下拉
  CC2 上没有 5.1kΩ 下拉到 GND，主机不会给这块板供电
  证据：J1-CC2
  出处：USB Type-C 规范：受电设备（sink）在 CC1 与 CC2 上各接 5.1kΩ 下拉（Rd）；主机靠它识别出「对面是一台要电的设备」，缺了就不供电

[error] power.protection_chain 锂电保护链路
  检测到电池网络，但缺少 8205A 类双 MOS 开关，电芯可能直接带负载
  证据：VBAT：C3-1、J2-BAT+、R7-1、SW1-1、U2-5、U3-5
  出处：单节锂电保护方案（DW01A + 8205A 典型应用）：保护芯片监测电芯，双 MOS 串在电芯与负载之间；裸电芯直接带负载会过放损坏

[error] power.vdd_rc 保护芯片 VDD 的 RC
  U3 的 VDD 直接接在 VBAT 上，与电芯之间没有 330Ω 串联电阻；手册要求 VDD 经 330Ω 接电芯正极
  证据：C3-1
  证据：J2-BAT+
  证据：R7-1
  证据：SW1-1
  证据：U2-5
  证据：U3-5
  出处：DW01A 数据手册 典型应用电路：VDD 经 330Ω 接电芯正极，并在 VDD 与 GND 之间接 0.1µF；两者缺一，芯片可能误动作或被浪涌打坏

[error] timer.supply_grade 555 供电与型号等级
  U1（TLC555QDRG4，Q 级，−40~125°C）的最低供电是 5V，而 VCC_SW 的范围是 2.4~4.2V，全程低于数据手册下限
  证据：U1-VDD 在 VCC_SW
  证据：供电范围 2.4~4.2V
  出处：TI TLC555 数据手册 SLFS043K §5.3 推荐工作条件：TLC555C 最低 2V、I 级 3V、M/Q 级 5V；NE555 最低 4.5V。等级由型号后缀决定

[error] timer.timing_load 定时节点上的非线性负载
  TRI 经 R6=10kΩ 接 Q2 基极，基极-发射极把节点钳在约 0.99V（4.2V 供电），低于上阈值 2/3×4.2V=2.80V，定时电容充不到阈值，555 不起振。要让节点升到阈值，R6 至少需要 165kΩ（按 Vbe≈0.7V 估），或改用缓冲/运放取三角波
  证据：R6-1 在 TRI
  证据：充电电阻 110kΩ
  证据：Q2 基极经 R6 接定时节点
  出处：TI TLC555 数据手册 §6.3.2：无稳态公式默认定时节点没有额外直流负载。节点经电阻接三极管基极时，基极-发射极二极管会把节点钳住；充不到 2/3 VDD 就不起振

[info] charger.temp_grounded TP4056 温度检测状态
  U2 的 TEMP 接在 GND 上，温度检测已关闭。这是没有 NTC 时的常规做法，不是缺陷；若需要过温保护，应在 TEMP 与 GND 之间接 NTC
  证据：U2-TEMP → GND
  出处：TP4056 数据手册：TEMP 接 GND 时关闭温度检测；没有 NTC 的设计都这么做，属有意选择，不应计为缺陷

[info] charger.prog_current TP4056 充电电流
  R3=2.4kΩ，按手册公式得恒流充电电流约 500 mA（设定值，非实测）
  证据：R3-1
  证据：U2-2
  出处：TP4056 数据手册：恒流充电电流 Ibat ≈ 1.2 / Rprog(kΩ)；该值只反映设定值，实际电流受输入电压、电池电压与散热影响

== 通过 ==
- passive.ceramic_dc_bias 定时电容的直流偏压降容
- power.cs_resistor 保护芯片 CS 的串联电阻
- timer.vdd_decoupling 555 的电源去耦

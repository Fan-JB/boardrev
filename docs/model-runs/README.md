# 真实模型调用记录

这个目录存的是「真的调过一次模型」的证据，不是测试。测试用假模型跑，谁都能离线复现；
这里存的是某天、某个厂商、某个模型名、哪句话进去、原文什么样子出来。

## 怎么产生一条记录

在 Windows 的 cmd 里（桌面 App 的沙箱连不上模型接口也推不了 git）：

```bat
cd /d D:\claude\demo\boardrev
set BOARDREV_API_KEY=你的key
python -m boardrev.cli plan ^
  --request "做一块 USB-C 供电的温湿度小屏" ^
  --out docs\model-runs\2026-12-07-deepseek-ir.json ^
  --trace docs\model-runs\2026-12-07-deepseek-run.json
```

`--trace` 写出的文件包含：时间、模型名、接口地址、需求原文、尝试次数、每一版模型原文
与它被判出的问题、最终 IR。**不含 API key**，可以放心提交。

## 命名

`YYYY-MM-DD-<厂商>-<模型>-run.json`，IR 同名前缀加 `-ir.json`。换一个厂商就多一条，
`多模型兼容` 是赛事的加分项，按实测通过的厂商数计分。

## 现在有什么

- **2026-12-07 · DeepSeek（`deepseek-chat`）· 一次通过。** 命令与文件：`2026-12-07-deepseek-ir.json`、`2026-12-07-deepseek-run.json`。输入「做一块 USB-C 供电的温湿度小屏」，`attempts` 为 1，模型直接给出合法 IR：`usb_c` 供电、两个外设（I2C 温湿度、SPI 屏）。`attrs` 全空是刻意的——需求没说传感器型号，型号不定就定不了 I2C 地址，提示词要求"没说的不猜"，所以没有编一个地址出来。

看记录时注意什么：`attempts` 大于 1 说明第一次输出不合格、带着错误重问了一次。这不是丑事，是这套设计的
正常工作方式：模型负责翻译，规则负责判对错，判不过就带着具体错误重来，两次还不行
就退出，不把错的 IR 写进文件。

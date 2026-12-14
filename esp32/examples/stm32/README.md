# STM32F405 三相示波器测试

本示例位于 ESP32 仓库的 `examples/stm32/`。两种程序都生成幅值为 1、周期约 3 秒、相差 120° 的三路正弦波。示波器通过 SWD 读取软件变量，无需模拟采样电路。

| 用途 | 运行文件 | 示波器符号文件 | 断电后 | RTT |
| --- | --- | --- | --- | --- |
| 验证 Flash 烧录 | [f405_rtt.hex](three_phase/f405_rtt.hex) 或 [f405_rtt.bin](three_phase/f405_rtt.bin) | [f405_rtt.axf](three_phase/f405_rtt.axf) | 保留 | 支持 |
| 临时观察波形 | [three_phase.axf](three_phase/three_phase.axf) | 同一文件 | 丢失 | 无 |

## Flash 烧录和 RTT

仅用于 STM32F405，默认从内部 Flash 启动。烧录会擦除首扇区，覆盖原程序或引导程序，请先备份需要保留的固件。

1. 网页选择设备，在“固件烧录”选 OpenOCD 和内置 stm32f4x.cfg，SWD 100 kHz。未接 NRST 时不勾选复位线。点击“连接目标”。
2. 加载 f405_rtt.hex，勾选校验后复位，点击“开始烧录并校验”。也可使用同版 f405_rtt.bin（地址 0x08000000），二选一。
3. 在“RTT 终端”填 0x20000000，Up 和 Down 均为 0，点“按地址启动”。每秒输出 F405 running 和秒数，发送一行文字可测试回显。
4. 在“AXF 解析”加载同版 f405_rtt.axf，查找 phase_a、phase_b、phase_c，按 f32 添加到变量示波器。不要点击“运行三相演示”，该按钮会切换到 RAM 版本。

## 临时 RAM 演示

将 `esp32` 和 `server` 并排放置。STM32F405 上电后，在网页选择探针 UID。如果目标已经连接，先断开目标。在“变量示波器”点击“运行三相演示”。程序从 SRAM 运行，复位后回到 Flash 中的应用。

## 重新构建

仓库已附带可用文件。修改代码后，将 Arm GNU Toolchain 的 `bin` 目录加入 PATH，在 ESP32 仓库根目录运行以下命令。

```powershell
.\examples\stm32\build.ps1
```

输出位于 `examples/stm32/three_phase/`。重新编译后变量地址可能改变，请重新上传对应 AXF 并更新示波器通道。

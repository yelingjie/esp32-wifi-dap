# ESP32 无线 STM32 调试工作台

电脑运行网页上位机，ESP32 通过 Wi-Fi 主动连接电脑，通过 SWD 访问 STM32。支持固件烧录与校验、内存读写调试、AXF 符号解析、变量示波器和 RTT 终端。

| 目录 | 内容 |
| --- | --- |
| [esp32](esp32/README.md) | 探针固件、接线、配网和完整使用流程 |
| [esp32/examples/stm32](esp32/examples/stm32/README.md) | STM32F405 三相波形与 RTT 示例，由 ESP32 仓库管理 |
| [server](server/README.md) | Python 网页上位机、端口配置和烧录引擎 |

将 `esp32` 和 `server` 两个仓库并排放置。在本目录打开 PowerShell，执行以下命令启动上位机。

```powershell
.\server\start.ps1 -Port 8765 -DevicePort 4443
```

电脑打开 [网页上位机](http://127.0.0.1:8765/)。首次使用请先阅读 [接线与配网说明](esp32/README.md)。如果已经烧录了 Flash 版示例，请用同一次构建的 [f405_rtt.axf](esp32/examples/stm32/three_phase/f405_rtt.axf) 配置示波器。

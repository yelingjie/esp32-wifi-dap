# 验证记录 · 2026-12-12

## 已完成

- COM3 读取确认：ESP32-D0WD-V3 revision 3.0，4 MB Flash，40 MHz 晶振。
- 原 Flash 全量备份：`../esp32/runtime/backups/esp32_before_dap_20261212.bin`，4,194,304 字节。文件 MD5 与备份时芯片全量 MD5 一致：`6fb1dcb5e8c6bdd4f91584b36fd2af77`。
- ESP-IDF 6.1 最终编译通过；最终应用已写入 ESP32，并由 esptool 校验写入内容。
- 串口启动日志确认：热点 `ESP32-DAP-175D`、地址 `192.168.4.1`、TCP 端口 `4441`，SWDIO=25、SWCLK=26、NRESET=27。日志：`../esp32/runtime/esp32_boot.log`。
- 网页服务位于 `http://127.0.0.1:8765`。浏览器验证了页面显示、FLM 设置切换、波形通道添加，以及默认关闭 NRST 选项和默认通用 Cortex-M 配置。浏览器未发现脚本错误。
- 自动测试 **23 passed**。覆盖真实 OpenOCD dummy 后端的 Tcl RPC、模拟探针、RTT、FLM、网页 API 和三相采集。
- 2026-12-13，电脑热点模式下通过 pyOCD 验证 STM32F405 内存读写和 RAM 三相程序。采集 566 组数据，周期 2.996 秒，三相间隔约 120°。

## 待实板验证

- 指定目标与用户固件的真实擦除、写入、读回校验。
- 目标已集成 RTT 时的收发。

## 当前接线

GPIO25 → SWDIO，GPIO26 → SWCLK，GND → GND。目标板单独供电，3.3V 调试电平。目标板没有引出 NRST，因此 GPIO27 留空，网页不勾选 NRST，默认使用 SWD 软件复位。

## 网络

探针支持 AP+STA。网页服务默认监听 `127.0.0.1:8765`，启动端口配置见 README。

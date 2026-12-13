# ESP32 WiFi DAP

## 已连接硬件

- COM3 / CP210x USB 转串口。
- ESP32-D0WD-V3 revision 3.0，40 MHz 晶振，4 MB Flash。
- USB 用于给 ESP32 供电和更新它的固件。目标调试数据经 Wi-Fi 传输。

## 接线

| ESP32 | STM32 板 SWD 接口 |
| --- | --- |
| GPIO25 | SWDIO，许多型号为 PA13，以芯片手册为准 |
| GPIO26 | SWCLK，许多型号为 PA14，以芯片手册为准 |
| GND | GND |
| GPIO27（可选） | NRST |

目标板单独供电，双方共地。直接接线仅适用于 3.3V 调试电平；不要接目标 5V，不要将两块已供电板的电源输出相连。初次使用短于 10cm 的线，500 kHz 起步，不稳定时降到 100 kHz。

没有 NRST 时让 GPIO27 留空，网页不要勾选“已连接 NRST”，引擎使用 Cortex-M SYSRESETREQ 软件复位。无法使用 connect-under-reset；若固件关闭 SWD 或进入低功耗，可能需要手动复位或按该芯片的恢复方式处理。不要连接 ESP32 自身的 EN/RST。

## 手机配网

1. 手机连接探针热点 `ESP32-DAP-xxxx`，默认密码为 `esp32dap123`。如提示无互联网，请保持连接。
2. 打开 http://192.168.4.1/ ，扫描附近的 2.4 GHz 网络或手动输入名称。填写密码，点击“连接并保存”。
3. 获得 IP 后，探针在 NVS 保存最多 3 组 Wi-Fi 名称和密码，兼容原有单网络记录。点击已保存网络即可切换，无须重输密码。手动连接成功后排到首位，同名更新，第 4 个挤掉末位。开机或掉线后按顺序轮询，自动回退不改变首选。切换信道时如手机掉线，重新连接探针热点查看状态。
4. 在电脑上启动新版 server，打开网页，确认设备端口。手机配网页面下方点击“查找局域网服务器”，选择发现的地址，或直接输入域名、网址或 IPv4 地址。
5. 填写电脑网页显示的设备端口（默认 TCP 4443）。免配对版本仅限可信局域网，请核对服务器地址。点击“保存并连接服务器”。服务器配置保存在 NVS，失败后每隔约 5 秒重试。手机页面显示连接状态和设备 UID。
6. 在电脑网页选择对应 UID，再点“连接目标”访问 STM32。设备主动发起连接。局域网查找使用 UDP 4443，手动填写时只需要设备 TCP 端口可达。

手机配网页面仅通过探针热点提供。原 CMSIS-DAP 直连端口 TCP 4441 仍可用于可信局域网内的独立调试工具，同一时刻仅允许一个调试客户端使用 SWD。

## ESP32 固件

固件目录为 `firmware`，已用本机 ESP-IDF 6.1 编译。`scripts/build.ps1` 对应此电脑安装路径；其他电脑可在其 ESP-IDF 终端直接执行 `idf.py build`。

```powershell
.\scripts\build.ps1
# 会覆盖 ESP32 的探针固件，先保留原固件备份：
.\scripts\build.ps1 -Flash -Port COM3
```

上电默认启动 WPA2 热点 `ESP32-DAP-xxxx`，密码 `esp32dap123`，探针地址 `192.168.4.1:4441`。电脑连入热点后，网页仍在本机 `127.0.0.1:8765` 打开。

本次已刷入的开发板实际热点为 **ESP32-DAP-175D**。备份、启动和测试结果见 [验证记录](../server/VERIFICATION.md)。

原 ESP32 固件备份为 `runtime/backups/esp32_before_dap_20261212.bin`。需要恢复时，在有 esptool 的终端使用 `python -m esptool --chip esp32 --port COM3 --baud 115200 write-flash 0 runtime/backups/esp32_before_dap_20261212.bin`，会覆盖整个 ESP32 Flash。

也可以在 ESP-IDF `menuconfig → WiFi DAP settings` 填写路由器 SSID/密码后重编译。固件使用 AP+STA，串口打印路由器分配的 IP；热点继续保留。用户提供 Wi-Fi 信息前工程不含私人网络凭据。

GPIO 和 Wi-Fi 配置可在同一菜单修改；不要选 SPI Flash、启动绑带或板载外设占用的 GPIO。默认 25/26/27 适用于已检测到的经典 ESP32，仍需按实际开发板核对。

## 第三方源码

`vendor/cmsis_dap_core` 来自 [bkuschak/cmsis_dap_tcp_esp32](https://github.com/bkuschak/cmsis_dap_tcp_esp32)，保留 Apache-2.0 许可证及源文件声明。下载归档的 SHA256 位于 `UPSTREAM_ARCHIVE_SHA256`。

本工程只编译其 CMSIS-DAP/SWD 核心与 TCP 服务器。TCP 服务器增加了帧长度、保留字段、可变长度 DAP 请求与响应容量检查；检查函数位于 `firmware/components/dap/dap_packet_guard.c`。Wi-Fi 入口、网页上位机和电脑 TCP 适配由本工程提供。

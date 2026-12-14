# ESP32 WiFi DAP 无线调试探针

用 ESP32 把电脑上的 OpenOCD 或 pyOCD 连接到 STM32 的 SWD 接口。固件保存在电脑上，烧录时通过 ESP32 分批传输，不占用 ESP32 的 Flash 存放目标镜像。当前 USB 接口用于供电和更新探针固件。

```text
电脑浏览器 ── HTTP 8765 ── 上位机服务
                              ↑  ESP32 主动连接 TCP 4443
手机配网 ── 192.168.4.1 ── ESP32 探针
                              ↕  SWDIO / SWCLK / GND
                           STM32 目标板
```

## 目录和准备工作

将本仓库命名为 `esp32`，和 [server 上位机](../server/README.md) 放在同一父目录。下文命令均从本仓库根目录执行。

| 路径 | 内容 |
| --- | --- |
| [firmware/main](firmware/main/) | ESP-IDF 主程序、手机配网页面、服务器连接 |
| [scripts](scripts/) | ESP32 编译、烧录与备份工具 |
| [examples/stm32](examples/stm32/README.md) | STM32F405 测试程序、烧录镜像和调试符号 |
| [vendor/cmsis_dap_core](vendor/cmsis_dap_core/) | CMSIS-DAP 协议与 SWD 实现 |

首次使用时先接线，给空白 ESP32 [烧录探针固件](#esp32-固件)，再启动电脑服务并用手机配网。已经刷过探针固件的板子可直接上电。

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

目标板单独供电，双方共地。直接接线仅适用于 3.3 V 调试电平。不要接目标 5 V，不要将两块已供电板的电源输出相连。建议使用短于 10 cm 的线，首次连接从 100 kHz 开始。

没有 NRST 时让 GPIO27 留空，网页不要勾选“已连接 NRST”，引擎使用 Cortex-M SYSRESETREQ 软件复位。无法使用 connect-under-reset；若固件关闭 SWD 或进入低功耗，可能需要手动复位或按该芯片的恢复方式处理。不要连接 ESP32 自身的 EN/RST。

## 启动上位机

Windows 上使用 Python 3.11。启动脚本会按需创建虚拟环境并安装依赖。使用内置 CFG 烧录时，需要支持 CMSIS-DAP TCP 的 OpenOCD，详见 [上位机安装说明](../server/README.md)。

```powershell
..\server\start.ps1 -Port 8765 -DevicePort 4443
```

保持终端运行，电脑打开 [调试工作台](http://127.0.0.1:8765/)。

| 端口 | 用途 |
| --- | --- |
| TCP 8765 | 本机网页，用 `-Port` 修改 |
| TCP 4443 | ESP32 连接电脑的设备端口，用 `-DevicePort` 修改 |
| UDP 4443 | 局域网发现，固定端口，手动输入服务器时可跳过 |

当前免配对版本使用加密传输，不验证对端身份。请在可信局域网内使用，避免将调试端口暴露到公网。仅加载来源可信、与目标芯片匹配的 CFG 和 FLM。

## 手机配网

1. 手机连接探针热点 `ESP32-DAP-xxxx`，默认密码为 `esp32dap123`。如提示无互联网，请保持连接。
2. 打开 http://192.168.4.1/ ，扫描附近的 2.4 GHz 网络或手动输入名称。填写密码，点击“连接并保存”。
3. 获得 IP 后，探针在 NVS 保存最多 3 组 Wi-Fi 名称和密码，兼容原有单网络记录。点击已保存网络即可切换，无须重输密码。手动连接成功后排到首位，同名更新，第 4 个挤掉末位。开机或掉线后按顺序轮询，自动回退不改变首选。切换信道时如手机掉线，重新连接探针热点查看状态。
4. 在电脑上启动新版 server，打开网页，确认设备端口。手机配网页面下方点击“查找局域网服务器”，选择发现的地址，或直接输入域名、网址或 IPv4 地址。
5. 填写电脑网页显示的设备端口（默认 TCP 4443）。免配对版本仅限可信局域网，请核对服务器地址。点击“保存并连接服务器”。服务器配置保存在 NVS，失败后每隔约 5 秒重试。手机页面显示连接状态和设备 UID。
6. 在电脑网页选择对应 UID，再点“连接目标”访问 STM32。设备主动发起连接。局域网查找使用 UDP 4443，手动填写时只需要设备 TCP 端口可达。

手机配网页面仅通过探针热点提供。原 CMSIS-DAP 直连端口 TCP 4441 仍可用于可信局域网内的独立调试工具，同一时刻仅允许一个调试客户端使用 SWD。

## ESP32 缓存采样

新版固件与上位机配合使用。在“变量示波器”勾选“ESP32 缓存采样”。使用 SWD 访问 MEM-AP 0，每组最多 10 个对齐的 SRAM 变量，按地址顺序添加相邻变量可减少传输。定时器目标周期 1 ms，队列最多 200 组，按 100 ms 批量发送。Wi-Fi 抖动、SWD 速度和变量布局都会影响实测速率。缓存模式独占 SWD，请先停止 RTT。退出时恢复访问端口寄存器并发送剩余记录。

[接线图](docs/swd-wiring.svg) · [示波器实板回放](../server/docs/scope.png) · [RTT 实板回放](../server/docs/rtt.png)

## STM32F405 快速验证

网页显示 UID 在线说明探针已连接服务器。点击“连接目标”才会访问 STM32。示例提供两条独立的验证路径，其他芯片需要使用对应的程序和算法。

### 临时看波形

在目标未连接时选择 UID，进入“变量示波器”并点击“运行三相演示”。上位机会将 `three_phase.axf` 加载到 SRAM 并启动采样。此操作会复位目标并覆盖运行中的 RAM 数据，复位后从原 Flash 程序启动。

### 烧录和校验

> 烧录会擦除受影响的 Flash 扇区。示例从 `0x08000000` 开始，可能覆盖原程序或引导程序。请先备份需要保留的内容。

1. 选择 UID，设置 SWD 速率为 100 kHz，点击“连接目标”。
2. 在“固件烧录”选择 OpenOCD，点击“STM32F405 · 使用 stm32f4x.cfg”。也可选择匹配芯片的 Keil FLM 并填写实际可用 RAM 范围。修改算法无需断开目标。
3. 加载 [f405_rtt.hex](examples/stm32/three_phase/f405_rtt.hex)，勾选“校验成功后复位运行”，点击“开始烧录并校验”。HEX 自带地址。使用同版 BIN 时填 `0x08000000`。
4. 进度条按阶段更新。烧录会停止 RTT 和波形采集，成功后按需重新启动。

### 变量示波器和 RTT

- **示波器**　进入“AXF 解析”，上传 [f405_rtt.axf](examples/stm32/three_phase/f405_rtt.axf)。搜索 `phase_`，将 `phase_a`、`phase_b`、`phase_c` 分别“加到示波器”。保留这三路，类型选 `f32`，周期设为 30 ms，点击“开始采样”。预期三路正弦波幅值约为 1，周期约 3 秒，相差 120°。实际采样间隔受网络和 SWD 速度影响。
- **RTT**　打开“RTT 终端”，控制块地址填 `0x20000000`，Up 和 Down 通道均为 0，点击“按地址启动”。每秒应出现一行 `F405 running … s`。点击“发送 + 换行”可测试回显。地址未知时可填写 RAM 搜索起点和长度，点击“搜索并启动”。

## 常见问题

| 现象 | 排查方法 |
| --- | --- |
| 手机提示服务器不可达 | 检查服务是否运行。手动输入电脑的局域网地址和设备端口，不能填 `127.0.0.1`。检查两端网络是否互通、电脑是否允许设备端口入站。 |
| 探针在线但 STM32 连不上 | 确认目标供电、共地、SWDIO 和 SWCLK 顺序，断开其他调试器。没有 NRST 时取消勾选复位线。 |
| 烧录后波形是直线 | 确认程序正在运行。停止采样并移除旧通道，用与烧录镜像同次构建的 AXF 重新添加变量。RAM 和 Flash 示例变量同名，地址不同。 |
| RTT 搜索不到 | 确认运行的是 Flash 版示例。RAM 演示没有 RTT。复位后重新启动 RTT。 |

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

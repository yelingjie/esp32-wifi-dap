# ESP32 WiFi DAP 调试工作台

经典 ESP32 运行通用 SWD / CMSIS-DAP TCP 探针；电脑运行本地网页上位机，负责 Flash 算法、固件烧录、内存读取、RTT 和变量波形。浏览器通过本地 Python 服务转发，ESP32 不需要了解 STM32 的 Flash 控制器。

```text
浏览器 http://127.0.0.1:8765
             │ HTTP / 事件轮询
电脑服务 → OpenOCD / pyOCD → 本地单客户端 TCP 转发
             │ ESP32 主动建立加密 TCP 连接，默认 :4443
ESP32-D0WD-V3 → GPIO SWD → 目标 Cortex-M
```

实际数据方向：OpenOCD / pyOCD 连接电脑本地转发端口，该端口将 CMSIS-DAP 帧转发给 ESP32。一次只允许一个调试引擎持有探针。

## AI 调用

[本地 MCP 服务与 Codex Skill](MCP.md) 复用本机网页工作台。使用 `setup-mcp.ps1` 安装可选依赖，普通网页用户无需安装 MCP。默认不添加网络监听端口。

## 启动网页上位机

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start.ps1
```

打开 http://127.0.0.1:8765 。页面只在本机监听，没有公网服务或外部 CDN 依赖。上传文件保存在 `runtime/uploads`。`.cfg` 会由 OpenOCD 作为 Tcl 脚本执行，FLM 会在目标芯片运行，请加载可信且匹配芯片的文件。

OpenOCD 可通过 `OPENOCD` 环境变量指定可执行文件路径；程序也会查找 PATH 和 `C:/Espressif/tools/openocd-esp32`。需要带 **CMSIS-DAP TCP backend** 的版本，旧版 0.12.0 不一定支持。当前电脑已验证 `v0.12.0-esp32-20260703` 支持该后端。

## 选择设备

1. 启动新版服务，打开网页，确认设备端口（默认 TCP 4443）。
2. 手机连接 ESP32 热点，打开 http://192.168.4.1/ 。让 ESP32 加入 Wi-Fi，再点击“查找局域网服务器”，或填写服务器域名或 IPv4 地址。填写设备端口，点击“保存并连接服务器”。
3. 手机显示“服务器已连接，UID 已登记”后，在电脑网页选择 ESP32 的 UID。UID 为 ESP32 出厂 STA MAC 的 12 位十六进制表示。
4. 点击“连接目标”后才通过 SWD 连接 STM32。“断开目标”会释放调试接口，设备继续在线。运行三相演示时直接选 UID 后点击“运行三相演示”。

仅限可信局域网，勿将设备端口暴露到公网。双方使用临时 X25519 密钥协商和 AES-GCM 加密，无身份验证。UID 只用于选择设备，可能被冒用。断线后 ESP32 自动重连，原调试会话结束，需重新连接目标。

## 端口配置与服务器访问

在 server 目录中启动。网页默认监听 127.0.0.1:8765。命令行参数优先于环境变量，允许 1 至 65535。

```powershell
.\start.ps1 -Port 9000 -DevicePort 4443
# 或者为当前终端设置默认端口
$env:DAP_SERVER_PORT = '9000'
.\start.ps1
```

直接运行 Python 时可用 `python -m host.server --port 9000`。浏览器打开 http://127.0.0.1:9000/ 。

设备服务监听所有 IPv4 网卡的 TCP 4443。可用 `-DevicePort`、Python 参数 `--device-port` 或环境变量 `DAP_DEVICE_PORT` 修改。手机填入的服务器网址只提取主机名，设备端口按网页显示填写。服务器需允许 ESP32 访问该 TCP 端口。局域网发现固定使用 UDP 4443，跨网段时手动填写服务器地址。

服务器上保留网页本地监听，在自己的电脑执行 `ssh -N -L 9000:127.0.0.1:9000 user@server`，再访问上述地址。左侧 9000 是电脑端口，右侧 9000 与服务器网页启动端口一致。服务允许执行上传的调试脚本，远程访问应仅授权可信用户。

将 `server` 和 `esp32` 两个仓库并排放置。网页的“运行三相演示”会用 pyOCD 加载 [STM32 示例](../esp32/examples/stm32/README.md) 中的 `three_phase/three_phase.axf`。如果已经烧录 Flash 版，请使用同目录的 `f405_rtt.axf` 解析变量，直接开始采样。

## 烧录

1. ESP32 连接目标 SWD，目标板上电，在网页选择在线 ESP32 的 UID。
2. 点击“连接目标”建立通用 SWD 调试连接。连接前后都能选择烧录引擎和算法。STM32F405 可点击快捷按钮选用内置 stm32f4x.cfg。
3. 加载 `.bin`、`.hex`、`.elf` 或 `.axf` 固件。BIN 必须填写起始地址；HEX/ELF 按文件中的地址。
4. 点击“开始烧录并校验”。服务自动切换到所选引擎，沿用当前设备、速率及复位线设置。切换失败会尝试恢复原引擎。只在校验成功后报告完成，可选择复位运行。烧录会暂停 RTT 和波形采样，需要手动重新启动采集。

### OpenOCD CFG

默认 pyOCD 用于通用 Cortex-M 连接、内存读取、RTT 和波形，不定义 Flash 驱动。需要烧录时改用匹配芯片的配置或 FLM。连接时会读取 CPUID 验证目标确实可访问。

选择安装目录中的 `target/*.cfg`，例如 `stm32f1x.cfg`、`stm32f4x.cfg`，或加载自己的完整目标 `.cfg`。自定义配置应定义目标与 Flash 驱动，不要重新选择 adapter driver。依赖的标准 `source [find ...]` 从 OpenOCD 脚本目录解析；当前仅上传单个 CFG，不打包其旁边的其他自定义文件。

### Keil FLM

加载 `.FLM` 后会解析 FlashDevice 信息、Flash 地址/大小、页大小与扇区布局。填写**目标芯片真实可用的 RAM 起始地址和大小**，这些信息不能仅从 FLM 可靠推断。页面默认值只是可编辑示例，并非自动识别结果。

FLM 引擎使用 pyOCD 的 Cortex-M 发现流程、FlashRegion 和 FlashLoader，将算法载入指定 RAM。支持标准 Keil ARM FLM 格式，单次一个 Flash 区域；不自动执行设备包中的特殊时钟、外部存储初始化或安全域解锁序列。需要这些步骤的目标，请用完整 OpenOCD 配置或进一步适配。固件段超出算法区域时会拒绝烧录，不会自动更换算法。FLM 烧录按受影响扇区擦除，随后读回比较。

## 内存 / RTT / 示波器

- **内存**：按地址读取、十六进制查看、导出 BIN；可选择先暂停 CPU，读取后保持暂停。运行中读取不保证一致快照。单次最多 1 MB。
- **RTT**：目标需集成并初始化 SEGGER RTT。支持按控制块地址连接，或在指定 RAM 范围搜索；Up 文本输出、Down 文本输入。适用于 32 位小端 Cortex-M 标准 RTT 描述符。缓冲区写满会报告实际发送字节数。
- **变量示波器** 支持 1–10 通道、u8/i8/u16/i16/u32/i32/f32/f64 和 CSV 导出。普通轮询最短请求周期 20 ms，横轴使用电脑时间。可与 RTT 串行使用。烧录和复位会停止普通采集。
- **ESP32 缓存采样** 需要同步更新探针固件。先停止 RTT 和普通采样，再勾选缓存模式。目标每 1 ms 采一组，按 100 ms 批量上传，使用探针微秒时间戳计算间隔。采样独占 SWD，停止后可以拖动进度条回放 100 ms 窗口。浏览器保留最近 10,000 组，实时图显示最近 4,000 组，普通轮询显示最近 400 组。请根据实测组速率和漏采计数调整 SWD 速度及通道数。
- 目标芯片的读保护、TrustZone、安全配置和调试权限仍然生效。工程不会自动解除保护或执行全片解锁擦除。

## 验证

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

测试覆盖 TCP 分包与坏帧、单客户端转发、pyOCD TCP 适配器握手/DP 读取、RTT 环形缓冲区跨界、网页上传/内存导出、变量类型解析和烧录失败状态。测试中的模拟探针仅用于协议验证，网页不会填入模拟硬件数据。

固件编译通过和模拟测试通过，不等于所有 STM32 实板通过；实际 Flash、RTT 和变量读取需用对应芯片与目标固件验证。

GPIO 软件模拟 SWD 的时钟尚未用逻辑分析仪校准，页面填写的是请求频率，实际频率会受 GPIO 实现与指令开销影响。



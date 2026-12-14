# 用 MCP 和 Skill 调试 STM32

`dap_mcp.py` 是一个本地 stdio 服务。MCP 客户端启动它，服务通过 `127.0.0.1` 调用现有网页上位机。浏览器可以同时打开，所有客户端共用目标连接、已加载文件和采集任务。电脑端网页服务仍须运行。此功能无需更新 ESP32 固件，使用缓存采样时另需支持该模式的探针固件。

## Windows 快速安装

在仓库根目录使用 PowerShell 和 Python 3.11。请先确认信任该仓库和 MCP 客户端。

```powershell
.\server\setup-mcp.ps1 -RegisterCodex
.\server\start.ps1
```

`-RegisterCodex` 会调用 `codex mcp add` 写入当前用户的 MCP 配置，需要在 PATH 中找到 Codex CLI。如果只需安装依赖和显示启动路径，请省略这个开关。不要把 `start.ps1` 用作 MCP 命令。更新前关闭旧版上位机，避免重复启动。

在另一个终端执行 `codex mcp list` 检查注册结果。在仓库根目录重新打开 Codex 会话，使用 [项目 Skill](../.agents/skills/esp32-wifi-dap/SKILL.md)。若另一个项目也需要该 Skill，可将整个 `.agents/skills/esp32-wifi-dap` 目录复制到该项目的 `.agents/skills/` 下。删除本机注册可用 `codex mcp remove esp32-wifi-dap`。

### 自定义端口和固件目录

```powershell
.\server\setup-mcp.ps1 -RegisterCodex -Port 9000 -Files 'D:\Firmware\Release'
.\server\start.ps1 -Port 9000 -DevicePort 4443
```

- `DAP_SERVER_PORT` 是网页端口，默认 8765。无需让 MCP 访问设备端口 4443。
- `DAP_MCP_FILES` 指定唯一可直接上传的目录，默认指向仓库的 `esp32/examples/stm32/three_phase`。推荐专用构建输出目录。上传参数使用相对路径。文件先保存在上位机的 `runtime/uploads/`，供网页和 MCP 共用。
- 导出的 BIN 和 CSV 写入 `server/runtime/exports/`，工具返回绝对路径。上传及导出目录均由 Git 忽略。移动仓库后需更新客户端配置中的绝对路径。

### 其他 stdio 客户端

先运行 `.\server\setup-mcp.ps1`，按脚本输出替换路径。下面是支持 `mcpServers` 配置的客户端示例。

```json
{
  "mcpServers": {
    "esp32-wifi-dap": {
      "command": "D:/esp32-wifi-dap/server/.venv/Scripts/python.exe",
      "args": ["-X", "utf8", "D:/esp32-wifi-dap/server/dap_mcp.py"],
      "env": {
        "DAP_SERVER_PORT": "8765",
        "DAP_MCP_FILES": "D:/esp32-wifi-dap/esp32/examples/stm32/three_phase"
      }
    }
  }
}
```

如需手工安装，在 `server` 下建立虚拟环境，使用该环境的 `python -m pip install -r requirements.txt -r requirements-mcp.txt`。客户端使用同一解释器启动 `dap_mcp.py`。网页服务的 OpenOCD 依赖和配网方法见 [上位机文档](README.md)。

## 工具速查

| 工具 | 输入和结果 |
| --- | --- |
| `dap_status` | 设备 UID、活动会话、采集配置、最近一次烧录和事件游标 |
| `list_artifacts` | 可选 `query`，查找固件、算法和内置 CFG |
| `upload_artifact` | `relative_path` 支持 HEX、BIN、ELF、AXF 和 FLM，返回文件 ID 与 SHA-256 |
| `find_symbols` | `file_id` 和 `query`，返回地址、类型和大小 |
| `connect_target` | 在线 `uid`，可选 `speed_khz` 和 `nreset`，返回 `session_id` |
| `disconnect_target` | 按会话断开 STM32 并停止采集，ESP32 保持在线 |
| `control_target` | `session_id` 和 `action`，可选 `halt`、`resume` 或 `reset` |
| `read_memory` | `session_id`、`address` 和 `length`，可选 `export_bin=true`。运行中读取，直接返回最多 4096 字节，导出最多 1 MiB |
| `run_ram_demo` | 传 `uid`，复位 STM32F405 并改写 SRAM，返回会话和采集 ID |
| `prepare_flash` | `session_id`、`firmware_id` 和 `target_cfg` 或 `algorithm_id`，生成一次性计划 |
| `execute_flash` | `plan_id` 与 `confirm_erase=true`，提交任务并返回 `job_id` |
| `flash_status` | 按 `job_id` 查询，只有 `complete` 代表写入并校验成功 |
| `start_scope` | `session_id`、1–10 个 `channels`、`interval_ms` 和 `buffered`，返回 `scope_id` 和游标 |
| `stop_scope` | `session_id` 和 `scope_id`，防止误停另一次采样 |
| `export_scope_csv` | `session_id` 和 `scope_id`，导出服务端仍保留的最多 4000 组，列顺序同输入通道 |
| `start_rtt` | `session_id`、`address`，可选 `search_bytes`、`up_channel`、`down_channel` |
| `send_rtt` | `session_id`、`text` 和 `newline`，默认追加换行，返回实际写入字节数 |
| `stop_rtt` | 结束当前会话的 RTT 采集 |
| `read_events` | `kind` 选 `sample`、`rtt`、`flash`、`acquisition_error` 或 `log`。除全局日志外传 `session_id`，波形可指定 `scope_id` |

## 示例流程

### 只解析文件，无需设备

调用 `upload_artifact({"relative_path":"f405_rtt.axf"})`。将返回的 `id` 用作 `find_symbols` 的 `file_id`，填 `query="phase_"`。此步骤只向电脑端加载文件。

### 观察三相波形和 RTT

在 `dap_status` 中确认目标及程序。如果网页已经连接，复用会话。否则用明确的 UID 调用 `connect_target`。对运行 Flash 示例的目标，按同版 AXF 的解析结果调用 `start_scope`。下例地址只适用于当前附带的示例，重新编译后请重新解析。

```json
{
  "session_id": "<替换为本次连接的 ID>",
  "interval_ms": 30,
  "buffered": false,
  "channels": [
    {"name":"phase_a","type":"f32","address":"0x2000054c"},
    {"name":"phase_b","type":"f32","address":"0x20000550"},
    {"name":"phase_c","type":"f32","address":"0x20000554"}
  ]
}
```

用 `read_events` 取 `sample`，传入启动时返回的 `after`，之后沿用 `cursor`。省略 `after` 返回最新记录。`gap` 表示发生记录淘汰，`truncated` 表示本页未包含所有匹配项。服务端事件队列由各类事件共享，与浏览器保留的 10,000 点不同。结束时先停止自己启动的采集，再导出 CSV。

普通模式可同时用 `start_rtt` 读取示例的 `0x20000000`，通过 `read_events` 获取 `rtt`。启用 `buffered=true` 时目标周期固定为 1 ms，探针每 100 ms 上传，需先停止 RTT。切换模式前停止原采集。

### 烧录前确认

先用 `prepare_flash` 预览 STM32F405 的 `f405_rtt.hex`，选择 `target_cfg="stm32f4x.cfg"`。BIN 需明确 `bin_address`。使用 FLM 时改传 `algorithm_id`、`ram_start` 和 `ram_size`。旧版上传文件缺少摘要时需重新上传。自定义 CFG 只能由用户从网页加载。

检查 UID、目标型号、镜像摘要、地址、受影响扇区与复位设置。预览不会写入目标。仅在授权明确后执行 `execute_flash`，再用 `flash_status` 检查结果。新预览替换前一计划，计划在同一 MCP 进程内有效 5 分钟，用后失效。上位机重启、重连或其他烧录发生后重新检查目标。超时后勿自动重写。

## 权限和测试

本机 MCP 客户端可读取目标内存、执行用户已加载的调试算法及控制设备。确认参数是防误操作措施，不能代替客户端的人工审批。请只授权可信客户端，保留对擦除、复位、RTT 发送等操作的审批。设备输出、符号、文件名及日志均按外部数据处理。

在 `server` 目录用虚拟环境执行 `python -m pip install -r requirements-dev.txt` 和 `python -m pytest -q`。`tests/test_mcp.py` 使用真实 stdio 客户端、临时本机 HTTP 服务和模拟硬件。它不会操作实际探针。

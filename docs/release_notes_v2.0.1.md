# ESP-WLE-Debug v2.0.1

发布日期：2026-12-28

## 下载附件

- **ESP-WLE-Client.exe** — Windows 10/11 x64 单文件客户端（Python + PySide6，约 45 MB，无需安装 Python）。
- **ESP-WLE-ESP32S3-Flasher-v2.0.1.zip** — ESP32-S3 固件串口烧录工具包，解压后包含 `flash_esp32s3.bat`、`firmware-esp32s3` 镜像与烧录说明，无需安装 Python。
- **ESP-WLE-ESP8266-Flasher-v1.0.0.zip** — ESP8266 固件串口烧录工具包（ESP-01S 1MB / ESP-01 512KB / ESP-12E/F 4MB 三个容量变体），解压后包含 `flash_esp8266.bat`、`firmware-esp8266` 镜像与烧录说明。

## 更新内容

- **Python 客户端**：以白色为主、六个独立页面的 PySide6 桌面客户端，涵盖设备发现 / 独占连接、芯片调试、HEX / BIN / FLM 无线烧录、串口终端、TCP / COM 桥接与 Keil 接入。
- **Keil 烧录修复**：修复 CMSIS-DAP `MATCH_MASK` 跨包状态丢失导致的 `RDDI-DAP Error` / `Erase Failed!` / `Flash Download failed - "Cortex-M3"`。固件原生修复，32 位桥接 DLL 同时加入对已烧录旧固件的兼容处理，无需先给 ESP32 重新烧录也可直接修复 Keil 下载。
- **共享内存修复**：未连接设备的第二客户端或测试进程关闭时，不再清空当前活动会话的 `target_ip`。
- **ESP32-S3 烧录工具**：`flash_esp32s3.bat` 自动检测支持 ESP32-S3 的 esptool，校验串口与固件文件，提供标准四段烧录、完整整包烧录和仅应用更新三种模式。
- **ESP8266 移植固件**：新增 `firmware-esp8266` 工程，支持 ESP-01 / ESP-01S / ESP-12E/F，与现有 PC 客户端及 Keil 桥接协议兼容；提供 `flash_esp8266.bat`（标准烧录 / 恢复出厂，按容量选择固件）；修复客户端断开后设备独占占用不释放的问题。

## 验证

- Python 自动化测试 10 项通过，覆盖协议、HEX / BIN、真实 Keil FLM 解析、TOOLS.INI 无损注册、虚拟 ESP32-S3 / STM32F103C8 端到端烧录与校验、GUI 及 COM 桥接模拟。
- Keil MDK 5.43a + STM32F103C8 工程使用 `ESP-WLE-Debug` 调试器实际 `Download` 通过：`Erase Done.` → `Programming Done.` → `Verify OK.` → `Flash Load finished`。
- `flash_esp32s3.bat` 三种模式的 `--check` 检查路径、参数校验及无设备失败路径已测试。

## 说明

- ESP32-S3 串口烧录需要 esptool 4.x 及以上。脚本会优先查找 Arduino ESP32 核心自带的 `esptool.exe`（本次为 5.3.1），也可通过环境变量 `ESPTOOL_EXE` 指定。
- 目前真实硬件台架验证环境为 STM32F103C8 + Keil MDK 5.43a；其他芯片 / 开发板请先在 **芯片调试** 页确认 SWD 识别，再选择对应 FLM 或内置引擎。
- 旧 C++ 客户端不再包含在当前仓库或 Release 中。

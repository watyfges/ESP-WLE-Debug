# ESP-WLE-Debug — ESP32-S3 / ESP8266 无线 SWD 调试器与串口透传套件

一套基于 **ESP32-S3-DevKitC-1** 的无线调试器方案：通过 Wi-Fi 提供 **SWD 烧录 / 在线调试 + 硬件 UART 全双工透传**，并支持一键接入 **Keil MDK（ESP-WLE-Debug）**。另提供 **ESP8266（ESP-01 / ESP-01S / ESP-12E/F）** 移植固件，协议与 PC 客户端完全兼容，见[第三部分](#三esp8266-固件串口烧录与接线flash_esp8266bat)。

**Windows 客户端已从 C++ ImGui 重构为 Python + PySide6（v2.0.1）**：以纯白卡片为主的现代化浅色界面、六个独立功能页面、后台线程 I/O、单文件 exe 打包。旧 C++ 客户端已停止维护并从当前仓库移除。

---

## 下载

GitHub Releases: <https://github.com/watyfges/ESP-WLE-Debug/releases/latest>

| Release 附件 | 说明 |
| :--- | :--- |
| `ESP-WLE-Client.exe` | Windows 10 / 11 x64 单文件客户端（Python + PySide6，无需安装 Python） |
| `ESP-WLE-ESP32S3-Flasher-v2.0.1.zip` | ESP32-S3 固件串口烧录工具包：`flash_esp32s3.bat` + `firmware-esp32s3` 固件镜像，解压即用 |
| `ESP-WLE-ESP8266-Flasher-v1.0.0.zip` | ESP8266 固件串口烧录工具包：`flash_esp8266.bat` + `firmware-esp8266` 三种容量镜像（ESP-01S 1MB / ESP-01 512KB / ESP-12E/F 4MB），解压即用 |

仓库只保存源码、文档与测试；`dist/` 下的 exe、固件构建输出和烧录工具压缩包通过 GitHub Releases 发布，不提交到 Git 历史。

---

## 界面预览

> 截图来自真实 Python 客户端，使用仓库内的虚拟 ESP32-S3 / STM32F103C8 服务器（演示数据）。

![概览页](docs/screenshots/overview.png)

| 页面 | 内容 |
| :--- | :--- |
| ![设备连接](docs/screenshots/devices.png) | **设备连接**：局域网设备列表、信号 / 延迟 / 占用状态、手动 IP 直连、独占会话管理 |
| ![芯片调试](docs/screenshots/chip.png) | **芯片调试**：SWD 自动识别内核、芯片型号、Flash / SRAM、96 位 UID、硬件复位 |
| ![固件烧录](docs/screenshots/firmware.png) | **固件烧录**：拖入 HEX / BIN、内置 STM32F1 引擎或 Keil FLM、回读校验与实时日志 |
| ![串口终端](docs/screenshots/serial.png) | **串口终端**：HEX / 文本收发、时间戳、参数同步、本地 TCP 串口、虚拟 COM 桥接 |
| ![Keil 接入](docs/screenshots/keil.png) | **Keil 接入**：无损添加 / 移除调试器、共享内存烧录进度与在线调试遥测 |

### 这次重构解决了什么

- **界面**：由深色单窗口 ImGui 改为白色为主、浅灰蓝背景的卡片式 UI；左侧导航 + 六个独立页面；内容过长时可滚动，不再挤在一个窗口里。
- **稳定性**：设备扫描、连接握手、芯片识别、固件烧录全部移出 UI 线程；读写使用长度明确的 TCP 组帧与超时控制；断开、关闭窗口、烧录中退出均有保护与清理。
- **可用性**：BIN 起始地址校验、固件地址与 Flash 范围校验、拖放加载、进度 / 速率 / 日志、自动匹配 FLM、更清晰的错误提示。
- **可维护性**：协议、网络会话、SWD、FLM、烧录、Keil 管理拆分为独立 Python 模块，并覆盖自动化测试。
- **零安装运行**：最终产物是 `ESP-WLE-Client.exe`，单文件、无需本机 Python 环境，不写注册表、不留后台服务。

### v2.0.1 Keil 烧录修复

修复了 Keil 5.43a 下载时出现 `RDDI-DAP Error`、`Erase Failed!`、`Flash Download failed - "Cortex-M3"` 的问题。根因是原固件把 CMSIS-DAP 的 `MATCH_MASK` 当作单次 `DAP_Transfer` 局部变量，而 Keil 会在一个包中设置 `MATCH_MASK=0x00010000`，在后续的 `MATCH_VALUE` 轮询包中使用它；掩码丢失后 Flash 算法寄存器写入被一直判为 MISMATCH，擦除阶段因此失败。

- **固件源码已修复**：`swd_dap_engine.cpp` 现在跨包保存 `MATCH_MASK`，并已重新构建发布用的应用与整包镜像。ESP32-S3 通过 UART 重新烧录新固件后即可原生使用。
- **当前已连接的旧固件也无需重刷**：32 位桥接 DLL 增加了向后兼容的协议垫片，会在需要时把已保存的掩码注入同一 `DAP_Transfer` 包，并校正响应计数。`keil-driver/build/CMSIS_DAP.dll`、客户端内嵌资源与当前 Keil 目录均已更新为修复版。
- 已用 Keil MDK 5.43a + `STM32F103C8` 的 ST-Link→ESP-WLE-Debug 工程实际执行 `Download`：`Erase Done.` → `Programming Done.` → `Verify OK.` → `Flash Load finished`。
- 同时修复了共享内存的会话归属：未连接设备的第二客户端或测试进程关闭时，不会清空当前正在使用客户端发布的 `target_ip`。

---

## 一、快速使用

1. 从 Releases 下载并双击运行 `ESP-WLE-Client.exe`（Windows 10 / 11 x64）。首次启动会自动扫描局域网设备。
2. 在 **设备连接** 页选择空闲的 ESP-WLE 设备（或输入 IP 直连），点击 **连接所选设备**。连接成功后自动通过 SWD 识别目标芯片。
3. 在 **固件烧录** 页拖入 `.hex` / `.ihex` / `.bin`，选择烧录算法，点击 **开始无线烧录**。默认烧录后全量回读校验并复位运行。
4. 在 **串口终端** 页收发 UART 数据；可开启 `127.0.0.1:3242` 本地 TCP 串口，或绑定系统 COM 端口。
5. 在 **Keil 接入** 页点击 **添加调试器**。之后在 Keil `Options for Target → Debug` 中选择 `ESP-WLE-Debug`，即可按 `F8` 下载或 `Ctrl+F5` 在线调试。
6. 不再使用时在 **Keil 接入** 页点击 **删除调试器**，会恢复 `TOOLS.INI` 并清理 `ARM\ESP_WLE` 目录。

> 一台 ESP-WLE 服务器同一时间只允许一个客户端建立独占会话。断开连接或关闭客户端会释放独占锁。

---

## 二、ESP32-S3 固件串口烧录（flash_esp32s3.bat）

需要离线给 ESP32-S3 开发板刷写本项目的 USB 无线调试固件时，解压 Releases 中的 `ESP-WLE-ESP32S3-Flasher-v2.0.1.zip` 并双击 [`flash_esp32s3.bat`](flash_esp32s3.bat)（仓库根目录也有脚本源码）。脚本会自动查找 Arduino ESP32 核心附带的 `esptool.exe`，列出当前串口，按提示输入 COM 口和烧录方式即可。

```text
直接用鼠标双击:                    flash_esp32s3.bat
命令行指定串口和方式:             flash_esp32s3.bat COM5 1
只检查文件与命令，不连接串口:      flash_esp32s3.bat COM5 1 --check
```

| 方式 | 写入内容与地址 | 适用场景 |
| :---: | :--- | :--- |
| **1（推荐）** | 标准四段镜像：`bootloader@0x0`、`partitions@0x8000`、`boot_app0@0xe000`、`app@0x10000` | 首次烧录或常规升级；**保留 NVS 中的 Wi-Fi / 设备配置** |
| **2** | `firmware-esp32s3.ino.merged.bin @ 0x0`（完整 4 MB 整包） | 首次烧录或救砖；**会清空 NVS，烧录后需要重新配网**，脚本会二次确认 |
| **3** | 仅应用 `firmware-esp32s3.ino.bin @ 0x10000` | 已烧过本项目固件的设备做应用升级；最快，保留 bootloader / 分区表 / NVS |

接线与下载模式：

1. 推荐使用 ESP32-S3-DevKitC-1 上标有 **UART / COM** 的 USB 口。若电脑没有识别串口，先检查 USB 数据线和 USB 转串口驱动。
2. 如果 esptool 无法自动连接，手动进入下载模式：**按住 BOOT（GPIO0）→ 点按一下 RESET/EN → 松开 BOOT**，然后运行脚本。
3. 默认烧录波特率 `921600`。个别 USB 转串口不稳定时，可先设置环境变量 `WLE_FLASH_BAUD=115200` 再运行。
4. 脚本需要支持 ESP32-S3 的 esptool（4.x 及以上）。当前机器自动找到的是 Arduino ESP32 核心自带的 `5.3.1`；也可通过环境变量 `ESPTOOL_EXE` 指定完整 exe 路径，或安装 Arduino ESP32 核心 / `python -m pip install esptool`。
5. 发布包里的脚本会自动读取同目录下的 `firmware-esp32s3` 镜像文件（包含 `boot_app0.bin`）；仓库中该目录位于 `dist/firmware-esp32s3`。重新打包请运行 [`scripts/build_all.ps1`](scripts/build_all.ps1)。

烧录完成后设备自动复位。首次使用 / 未配网时，等待约 20 秒后连接热点 `ESP-WLE-XXXX`，浏览器访问 `http://192.168.4.1` 配网；已配网设备会连回原 Wi-Fi，可在客户端重新扫描。

---

## 三、ESP8266 固件串口烧录与接线（flash_esp8266.bat）

[`firmware-esp8266/`](firmware-esp8266/) 是将本固件移植到 **ESP8266** 的 PlatformIO 工程（Arduino ESP8266 core 3.1.2，默认环境 `esp01_1m`）。它直接复用 [`protocol/wle_protocol.h`](protocol/wle_protocol.h)：UDP `32400` 发现、TCP `3240` DAP/SWD、TCP `3241` 独占会话与 UART 透传均与 ESP32-S3 版一致，**PC 客户端与 Keil 桥接驱动无需改动**；`firmware-esp32s3/` 保持原样未动。

受 ESP8266 单核与资源限制，行为与 ESP32-S3 版有以下差异：

- 单核协作式主循环替代 FreeRTOS 三任务。
- **配对方式**：连上路由器（STA）时只开调试服务（UDP 32400、TCP 3240/3241），**HTTP 配网页关闭**；进入 AP 配网模式时只开 `http://192.168.4.1` 配网页。在配网页保存新 WiFi 后会切回 STA 尝试，20 秒连不上重新回到 AP 模式。
- **SWD 时钟**默认 2 MHz，最高 4 MHz（按请求频率分频并留出余量，实际时钟不高于设定值）。
- **DAP 单包上限 1024 字节**（PC 客户端 `swd.py` 按 240 words 分块，UART 帧按 1024 字节分块，兼容）。
- **UART** 使用 UART0（GPIO1 TX / GPIO3 RX），固件已关闭串口调试输出；在 ESP-12E/F 等模组上可把 UART0 交换到 GPIO15(TX)/GPIO13(RX)。
- **配置存储**由 NVS 改为模拟 EEPROM（512 字节，带 magic / 版本 / CRC32），扇区位置随 Flash 容量而不同，因此**必须按模组容量选择对应固件变体**。
- **会话释放**：PC 客户端正常断开 / 退出时立即释放独占锁；电脑异常断电或断网时，设备在心跳超时（约 12 秒）后自动释放占用；ESP8266 掉线重连也会强制清锁。

### 烧录

Releases 中的 `ESP-WLE-ESP8266-Flasher-v1.0.0.zip` 已包含 `flash_esp8266.bat`、三个容量变体镜像与 `README-FLASH.txt`，解压即用；也可从仓库根目录直接运行脚本（自动读取 `dist/firmware-esp8266` 或本地 PlatformIO 构建结果）。

```text
双击交互式选择:                          flash_esp8266.bat
指定串口（默认方式 1、1MB ESP-01S）:     flash_esp8266.bat COM5 1
指定 512KB ESP-01:                       flash_esp8266.bat COM5 1 2
恢复出厂并烧录（清空配网，1MB）:         flash_esp8266.bat COM5 2 1
只检查文件与命令，不连接串口:            flash_esp8266.bat COM5 1 1 --check
```

参数格式：`flash_esp8266.bat [COM端口] [烧录方式 1/2] [Flash容量 1/2/3] [--check]`

| 容量选项 | 模组 | 编译环境 | 固件文件（`dist/firmware-esp8266/`） | EEPROM 配置扇区 |
| :---: | :--- | :---: | :--- | :---: |
| **1（默认）** | 1 MB ESP-01S | `esp01_1m` | `firmware-esp01_1m.bin` | `0xFB000` |
| **2** | 512 KB ESP-01 | `esp01` | `firmware-esp01.bin` | `0x7B000` |
| **3** | 4 MB ESP-12E / ESP-12F | `esp12e` | `firmware-esp12e.bin` | `0x3FB000` |

| 方式 | 行为 | 适用场景 |
| :---: | :--- | :--- |
| **1（推荐）** | `write_flash` 固件 `@ 0x0`（`dout`、40 MHz、`flash_size detect`） | 常规升级；**保留 EEPROM 中的 WiFi / 引脚配置** |
| **2** | 先 `erase_region` 擦除 EEPROM 配置扇区 4 KB，再 `write_flash` 固件 `@ 0x0` | 恢复出厂 / 清空配网信息；脚本会二次确认 |

烧录要点：

1. **接线（ESP-01 / ESP-01S 8 脚）**：`VCC`、`CH_PD(EN)` 接 3.3V（电源需 ≥500 mA，**切勿接 5V**），`GND` 与烧录器共地，模块 `TX` 接烧录器 `RX`、模块 `RX` 接烧录器 `TX`。
2. **进入下载模式**：`GPIO0` 接 `GND` 后上电（或点按 `RST`）再运行脚本；烧录完成后断开 `GPIO0` 与 `GND`，按 `RST` 或重新上电启动。烧录前关闭串口监视器 / Keil / PlatformIO 等占用串口的程序，并先断开目标板 SWCLK/SWDIO 连线。
3. 默认波特率 `460800`；USB 转串口不稳定时设置环境变量 `WLE_FLASH_BAUD=115200` 重试。
4. 脚本优先使用 PlatformIO 自带的 `penv\Scripts\python.exe` + `tool-esptoolpy\esptool.py`（esptool 3.0 即可），也可用 `ESPTOOL_EXE` 指定 esptool；`WLE_FW_BIN` 可指定单个固件完整路径。
5. 固件镜像查找顺序：`firmware-esp8266\firmware-espXX.bin`（发布包布局）→ `dist\firmware-esp8266\firmware-espXX.bin`（仓库布局）→ `firmware-esp8266\.pio\build\<环境>\firmware.bin`。
6. 重新构建：在 `firmware-esp8266` 目录执行 `pio run -e esp01_1m`（或 `-e esp01`、`-e esp12e`）；`scripts/build_all.ps1` 会把三个变体复制到 `dist/firmware-esp8266/` 并复制 `flash_esp8266.bat` 到 `dist/`。

### ESP8266 硬件接线

| 功能 | ESP-01 / ESP-01S 引脚 | ESP8266 GPIO | 说明 |
| :--- | :---: | :---: | :--- |
| **VCC** | `VCC` | — | 3.3V 供电（峰值约 300 mA，建议 ≥500 mA 电源） |
| **GND** | `GND` | — | 与目标板、烧录器共地 |
| **CH_PD（使能）** | `CH_PD` | — | 接 3.3V 使能芯片 |
| **SWCLK** | `IO2` | **GPIO 2** | 接目标 `SWCLK`；也是启动脚，上电时必须为高电平 |
| **SWDIO** | `IO0` | **GPIO 0** | 接目标 `SWDIO`；也是下载模式选择脚，上电时必须为高电平，**被拉低会进入下载模式而不启动固件** |
| **TX（串口发）** | `TXD` | **GPIO 1** | 接目标板 `RX`；与烧录口共用，固件已关闭调试输出 |
| **RX（串口收）** | `RXD` | **GPIO 3** | 接目标板 `TX` |
| **RST** | `RST` | — | 低电平复位（可选） |
| **NRST** | — | — | ESP-01 8 脚未引出可用复位脚，默认 `NRST=未接（255）`，走软复位 |
| **状态灯** | — | — | ESP-01 无可编程 LED，默认不启用（配网页可选单色灯引脚） |

注意事项：

- **启动脚冲突**：GPIO0 / GPIO2 上电时必须为高电平。如果目标板把 SWDIO / SWCLK 拉低，ESP-01 会无法启动或误入下载模式。建议先给 ESP-01 上电（或复位）让其启动完成后再连接目标板，或确认目标板这两个脚在复位期间为高阻并在 SWCLK/SWDIO 上加 10 kΩ 上拉。
- **ESP-12E / ESP-12F 等模组**：可通过配网页修改 SWCLK/SWDIO/TX/RX/NRST 引脚（GPIO 6–11 为 Flash 专用，不可选；GPIO16 仅支持慢速输出，不建议做 SWCLK），并支持把 UART0 交换到 GPIO15(TX)/GPIO13(RX)。
- **首次配网**：上电后尝试连接已保存 WiFi，首次或 20 秒未连上则进入 AP 配网模式；手机/电脑连接热点 `ESP-WLE-XXXX`（无密码），浏览器打开 `http://192.168.4.1` 扫描 WiFi、设置设备名 / 引脚 / 波特率并保存。保存后设备切回 STA；连上路由器后即可在 PC 客户端搜索到设备，HTTP 管理页自动关闭。
- **重新配网**：用 `flash_esp8266.bat COMx 2 <容量>` 擦除 EEPROM 重新烧录，或从配网页重新触发；设备上电 20 秒连不上原 WiFi 时也会自动回到 AP 配网热点（设备名后缀取 MAC 末两字节）。

---

## 四、目录结构

```text
ESP-WLE-Debug\
├── flash_esp32s3.bat               # ★ 一键烧录 ESP32-S3 固件的批处理脚本
├── flash_esp8266.bat               # ★ 一键烧录 ESP8266（ESP-01/01S/12E）固件的批处理脚本
├── pc-client\                      # ★ 新的 Python Windows 客户端
│   ├── main.py                     # PyInstaller / 源码入口
│   ├── ESP-WLE-Client.spec         # 单文件打包配置（含版本资源、图标）
│   ├── requirements.txt            # 运行时依赖
│   ├── requirements-dev.txt        # 构建 / 测试 / 截图依赖
│   ├── wle_client\
│   │   ├── protocol.py             # 与 wle_protocol.h 一致的帧与结构体
│   │   ├── network.py              # UDP 发现、独占会话、UART、TCP / COM 桥
│   │   ├── swd.py                  # TCP CMSIS-DAP、MEM-AP、芯片识别
│   │   ├── firmware.py             # Intel HEX / BIN / ELF32 FLM 解析
│   │   ├── flash.py                # 内置 STM32F1 引擎 + FLM 烧录执行
│   │   ├── keil.py                 # TOOLS.INI 无损注册、驱动部署
│   │   ├── shared_state.py         # 与 32 位 Keil 驱动的共享内存
│   │   ├── style.py / icons.py / widgets.py
│   │   ├── main_window.py          # 导航、页面协调、后台任务
│   │   ├── pages\                  # 六个功能页面
│   │   └── assets\                 # 图标、应用 ICO、内嵌 32 位 Keil DLL
│   └── tools\
│       ├── generate_assets.py      # 图标生成 / 驱动资源同步
│       └── capture_screenshots.py  # 虚拟设备驱动下的界面截图
├── firmware-esp32s3\               # ESP32-S3 固件工程（PlatformIO / Arduino IDE）
├── firmware-esp8266\               # ESP8266 移植固件（PlatformIO：esp01_1m / esp01 / esp12e）
│   ├── platformio.ini
│   ├── firmware-esp8266.ino
│   └── src\                        # 单核 loop、EEPROM 配置、SWD/DAP、TCP/UDP、Web 配网门户
├── keil-driver\                    # 32 位 Keil 无线桥接 DLL 源码与预编译产物
│   └── build\CMSIS_DAP.dll         # 修复版 32 位桥接驱动（构建客户端时作为资源内嵌）
├── protocol\wle_protocol.h         # 跨端协议定义（唯一真源）
├── tests\
│   ├── mock_esp32_server.py        # 虚拟 ESP32-S3 + 虚拟 STM32F103C8
│   ├── test_python_client.py       # Python 单元 / 集成 / GUI 测试
│   └── run_verification.py         # 一键验证（pytest + 打包 exe 冒烟）
├── scripts\build_all.ps1           # 一键安装依赖、打包 exe、冒烟测试
├── docs\screenshots\               # README 界面截图
└── docs\release_notes_v2.0.1.md    # v2.0.1 Release 说明
```

Keil 的工具链要求调试器 DLL 必须是 32 位，因此 `keil-driver` 仍保留原有 C 语言桥接驱动；**Windows 客户端侧已完全由 Python 实现**，并内嵌该预编译 DLL，由 Python 在“添加调试器”时写出。

本地打包会在 `dist/` 生成 `ESP-WLE-Client.exe`、`flash_esp32s3.bat`、`firmware-esp32s3/`，以及 `flash_esp8266.bat` 和 `firmware-esp8266/`（三个 ESP8266 容量变体）；`dist/` 已加入 `.gitignore`，Release 附件由打包脚本输出后上传。

---

## 五、六页面功能

| 页面 | 主要能力 |
| :--- | :--- |
| **概览** | 当前连接、RSSI、目标芯片、当前会话四个指标；快捷入口与三步上手说明 |
| **设备连接** | UDP 广播发现、设备表格（信号 / 占用 / 延迟）、双击连接、手动 IP、独占会话状态与安全断开 |
| **芯片调试** | SWD 识别（Cortex-M0/M0+/M3/M4/M7/M23/M33/M55）、STM32F1/F0/F2/F3/F4/F7/G0/G4/H7/L4 器件表、Flash / SRAM / UID、硬件复位 |
| **固件烧录** | 拖放 / 选择 HEX、IHEX、BIN；多段 HEX；内置 STM32F1 / GD32F1 半字编程引擎；外部 `.FLM`；擦除 / 编程 / 校验 / 复位；速率与日志 |
| **串口终端** | 文本 / HEX 收发、HEX 显示、时间戳、自动滚屏、波特率 / 校验 / 停止位同步；RX/TX 计数；`127.0.0.1:3242` 零驱动 TCP 串口；绑定已有 COM 端口 |
| **Keil 接入** | 自动检测 Keil 根目录；无损添加 / 删除 `ESP-WLE-Debug`；显示烧录阶段、SWD 时钟、DPIDR、本次写入、累计收发 |

### 使用提示

- **BIN 起始地址** 默认 `0x08000000`（STM32 主 Flash）。HEX 使用文件内的地址；BIN 必须填写正确地址，否则可能烧错位置。客户端会在烧录前校验地址是否位于目标 Flash 范围内。
- **算法**：默认内置引擎只适用于 STM32F1 / GD32F1 等价 Flash 控制器。其他芯片请在算法下拉框选择对应 Keil `.FLM`，或点击 **加载外部 .FLM**。识别到 STM32F1 且扫描到 Keil Packs 时，界面会自动匹配 `STM32F10x_xxx.FLM`，也可手动切回内置引擎。
- **虚拟 COM 桥接**：需要先用虚拟串口工具（例如 com0com / VSPD）创建一对互联的 COM 端口，再把其中一端绑定到客户端。已有真实串口也可绑定，但串口参数固定为 8N1，不受 Keil 占用影响。
- **Keil 接入**：安装/删除前请关闭 Keil uVision；若文件被占用，客户端会提示关闭后重试。删除不会改动 Keil 原生 `ARM\BIN` 下的文件，只清理它创建的 `ARM\ESP_WLE` 目录与 `TOOLS.INI` 中的注册项。
- **在线调试**：Keil 调试期间客户端可直接查看实时遥测；建议此时不要同时在客户端点击“识别芯片”，因为两者都会占用 DAP 通道。

---

## 六、乐鑫 44 引脚标准版（ESP32-S3-DevKitC-1）硬件接线

将开发板 **USB 接口朝下**，所有对外供电、SWD 调试与透传串口均集中在左侧 `J1` 排针。

| 接口功能 | 板载丝印 | ESP32-S3 GPIO | 排针物理位置（USB 朝下） | 连接目标板说明 |
| :--- | :---: | :---: | :--- | :--- |
| **VCC 3.3V** | `3V3` | — | 左侧 J1 第 1 / 2 脚 | 3.3V 电源输出 |
| **SWCLK** | `4` | **GPIO 4** | 左侧 J1 第 4 脚 | 接目标芯片 `SWCLK` |
| **SWDIO** | `5` | **GPIO 5** | 左侧 J1 第 5 脚 | 接目标芯片 `SWDIO` |
| **NRST（可选）** | `6` | **GPIO 6** | 左侧 J1 第 6 脚 | 接目标芯片 `NRST`（不接亦支持软复位） |
| **TX（串口发）** | `17` | **GPIO 17** | 左侧 J1 第 10 脚 | 接目标板 `RX` |
| **RX（串口收）** | `18` | **GPIO 18** | 左侧 J1 第 11 脚 | 接目标板 `TX` |
| **VCC 5V** | `5V` | — | 左侧 J1 第 21 脚 | 5V 电源输出（IO 逻辑电平为 3.3V） |
| **GND** | `G` | — | 左侧 J1 第 22 脚 | 共地引脚 |
| **板载状态灯** | `48` / `38` | **GPIO 48 + 38** | 板载 WS2812 RGB 彩灯 | 自动兼容 v1.0（IO48）与 v1.1（IO38） |

### 配网与状态灯逻辑

1. **首次启动 / 20 秒超时自动配网**：上电后尝试连接 WiFi，首次未配置或 20 秒未连上时，状态灯以橙色 2Hz 快闪，并发射开放热点（默认 `ESP-WLE-XXXX`，内置 DHCP 与 Web 引导）。
2. **Web 后台**：连上热点后访问 `http://192.168.4.1`，可扫描并配置路由器 WiFi、修改设备名称、查看占用状态、调整引脚。
3. **正常在线**：连入路由器后绿色常亮；SWD 烧录或串口收发时蓝青色高频闪烁。

---

## 七、开发、测试与打包

环境：Windows 10/11 x64，Python 3.10–3.13（本次在 **Python 3.13.9**、**PySide6 6.9.2**、**PyInstaller 6.22.3** 下构建与验证）。

```powershell
# 1. 源码运行（不打包）
python -m pip install -r pc-client\requirements-dev.txt
python pc-client\main.py

# 2. 自动化测试 + 打包 exe 冒烟
python tests\run_verification.py

# 3. 一键构建 dist\ESP-WLE-Client.exe
powershell -ExecutionPolicy Bypass -File scripts\build_all.ps1

# 4. 重新生成文档截图（需要虚拟设备模拟器）
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = 'C:\Windows\Fonts'
python pc-client\tools\capture_screenshots.py
```

### 已覆盖的验证

- 协议结构体尺寸 / 打包 / 解析、十六进制输入校验。
- Intel HEX（多段、校验和错误）、原始 BIN 解析；真实 Keil `STM32F10x_128.FLM` 的 ELF32 解析。
- 使用真实 `C:\Keil_v5\TOOLS.INI` 与 DLL 的**沙箱副本**验证：添加调试器 → 状态检查 → 删除后 `TOOLS.INI` 字节级还原、驱动目录完全清理。
- 虚拟 ESP32-S3 + STM32F103C8 端到端：UDP 发现、独占锁（第二个客户端被拒）、UART 动态波特率回显、SWD 识别（Cortex-M3 / STM32F103C8 / 64KB / 96 位 UID）、多段 HEX 内置引擎烧录 + 全量校验 + 复位、断开后独占锁释放、`127.0.0.1:3242` 本地 TCP 串口收发。
- 虚拟 COM 桥接：使用模拟 pyserial 端口对象验证 COM → 无线 → 回显 → COM 的双向线程收发与停止清理；另验证 Windows SERIALCOMM 枚举。
- 真实窗口 / 线程池集成：扫描 → 连接 → 自动识别 → 选择 HEX → 烧录成功 → 串口回显 → 断开。
- 六个页面离屏渲染与页面切换；打包后的 `ESP-WLE-Client.exe --smoke-test <json>` 验证 Qt 平台、字体、六个页面与内嵌 Keil 驱动资源。

**未在真实 ESP32-S3 + 真实目标板 + 真实 Keil F8 调试会话上做台架验证**（当前环境只有虚拟设备模拟器与 Keil 安装）。SWD / Flash 相关实现按原 C++ 逻辑移植并经过虚拟目标验证；首次接实物时建议先用“识别芯片”和内置引擎烧录确认接线、供电与读保护状态。真实虚拟 COM 端口对也需要额外驱动（如 com0com / VSPD），本机未用真实端口对做环回。

---

## 八、协议端口速查

| 通道 | 协议 / 端口 | 说明 |
| :--- | :--- | :--- |
| 局域网发现 | UDP `32400` 广播 → 单播响应 | 多网卡定向广播 + `127.0.0.1` + `192.168.4.1` |
| 独占会话 / UART | TCP `3241`，`[type u8][len u16_le][payload]` | 认证请求 / 响应、UART 数据、配置、心跳、目标复位 |
| DAP / SWD | TCP `3240`，`WL` + `len u16_le` + CMSIS-DAP 包 | elaphureLink 兼容握手与 WLE 帧批处理 |
| 本地 TCP 串口 | TCP `127.0.0.1:3242` | 无驱动，双向透传当前无线 UART |
| Keil 遥测 | Windows Local 共享内存 `Local\ESP_WLE_Debug_SharedState_v1` | 64 位 Python 客户端 ↔ 32 位 Keil DLL，200 字节 pack(1) |

更详细的字段定义请直接参考 [`protocol/wle_protocol.h`](protocol/wle_protocol.h)。

# ESP-WLE-Debug v2.1.0

发布日期：2026-12-29

## 下载附件

- **ESP-WLE-Client.exe** — Windows 10/11 x64 单文件客户端（Python + PySide6，约 45 MB，内置 32 位 Keil 桥接驱动 `CMSIS_DAP.dll`，无需安装 Python）。
- **ESP-WLE-ESP32S3-Flasher-v2.1.0.zip** — ESP32-S3 固件串口烧录工具包（含 `flash_esp32s3.bat`、`firmware-esp32s3` 镜像与说明）。
- **ESP-WLE-ESP8266-Flasher-v2.1.0.zip** — ESP8266 固件串口烧录工具包（含 ESP-01S 1MB / ESP-01 512KB / ESP-12E/F 4MB 三种变体、`flash_esp8266.bat` 与说明）。

## 更新内容

### SWD 与 Keil 稳定性修复（实测抓包定位）
- **修复 Keil 偶发 `RDDI-DAP Error` / 烧录中断**：通过真实抓包定位到 `ID_DAP_Transfer` 中 `MATCH_VALUE` 轮询 `DHCSR` 的 priming AP read 被误做奇偶校验导致假 `ACK=0x08` 中断。现仅在有效数据读取（`data != nullptr`）时校验奇偶位，并为 `MATCH_VALUE` 与幂等 DP 读增加重试、协议错自动执行 `swdInlineLineReset()`（56-bit Line Reset + 读 `DPIDR` + 清 sticky）。
- **ESP32-S3 波形与时钟优化**：`SWCLK`/`SWDIO` 驱动强度从 `GPIO_DRIVE_CAP_0` 提升至 `GPIO_DRIVE_CAP_1`（10 mA），去除 `halfTicks - 6` 提速偏移，确保实际时钟不高于标称频率。
- **共享内存时钟上限联动**：在保持 200 字节 `wle_shared_state_t` ABI 兼容的前提下，将 `reserved0` 复用为 `swd_clock_cap_khz`，自动将客户端选定或协商出的安全 SWD 时钟同步给 Keil 桥接驱动。
- **Keil 桥接驱动加固**（`CMSIS_DAP.dll`）：自动钳位 `ID_DAP_SWJ_Clock`（默认上限 1 MHz 并跟随客户端上限）、强制 `idle >= 4` / `waitRetry >= 200`、限制 `ID_DAP_SWJ_Pins` 等待时间上限（200 ms）、TCP 超时提升至 8000 ms。
- **两线抗干扰与回读诊断**：客户端支持自动降频（`1 MHz → 50 kHz`）、两线 `VC_CORERESET` 软复位停机、回读校验自适应缩块（`128 → 64 → 32 → 16` 字）并降频重试，失败时输出确切地址与错误原因（奇偶错 / `WAIT` / `FAULT` / TCP 断开）。
- **内置 STM32F1 烧录引擎加固**：运行 SRAM stub / FLM 前置 `PRIMASK=1` 屏蔽中断，自动确保 `HSI` 开启、冻结 `IWDG`/`WWDG`、每块校验 `FLASH_SR` 错误位并在收尾先清 `PG` 再加锁。
- **ESP8266 细节修复**：优化 `sendAll()` 应对大包回传时的瞬时缓冲背压（不再直接断开 TCP），修复未接 `nRESET` 时 `ID_DAP_SWJ_Pins` 死等/看门狗风险，低频块传输与重试循环补充 `yield()`，确保 `ID_DAP_Disconnect` 后重新切回 `SWCLK` 输出。

### Web 管理后台与在线升级 (Web OTA)
- **ESP8266 轻量 STA 管理后台**：复用 TCP `:3240` 自动识别 HTTP 请求，无需额外 lwIP 监听槽；连上路由器后随时打开 `http://<设备IP>:3240/` 即可修改 WiFi、改名、释放占用、重启、恢复出厂或一键切回 AP 配网模式。
- **ESP8266 & ESP32-S3 在线 `.bin` 升级 (OTA)**：支持浏览器直接上传升级并显示实时进度条，自动校验 `0xE9` 文件头与可用分区大小并自动重启。ESP-01/01S (`esp01_1m`) 切换至 `eagle.flash.1m.ld` 链接脚本，预留约 600 KB OTA 空间。
  - ESP32-S3：访问 `http://<设备IP>/`，选择 `firmware-esp32s3.ino.bin`（**不要**上传 `merged.bin`）。
  - ESP8266：访问 `http://<设备IP>:3240/` 或 AP `http://192.168.4.1/`，ESP-01/01S 选 `firmware-esp01_1m.bin`，ESP-12E/F 选 `firmware-esp12e.bin`（512KB ESP-01 受限于硬件容量不支持双分区 OTA）。

### PC 客户端优化
- **新增「接线图」页面**：内嵌矢量绘制 ESP32-S3（44 脚标准板）、ESP-01/01S、ESP-12E/NodeMCU 引脚图与接线表，连接后自动匹配对应板型。
- **「打开后台」快捷按钮**：在「设备连接 → 当前会话」一键打开当前调试器 Web 后台（ESP8266 自动带 `:3240` 端口）。
- **Keil 接入页提示完善**：增加 `Port = SW`、`Reset = SYSRESETREQ` 与时钟跟随说明，优化 kHz 显示。

## 升级提示

1. 若此前设备运行的是 v2.0.1（无 Web OTA），请先通过本 Release 的串口烧录工具包升级一次固件（同时让 ESP-01/01S 启用新的 1 MB Flash 布局），后续更新即可直接在网页端上传 `.bin`。
2. 请关闭 Keil 后，运行新版 `ESP-WLE-Client.exe`，在「Keil 接入」点击**「重新安装调试器」**以更新 `C:\Keil_v5\ARM\ESP_WLE\CMSIS_DAP.dll`。

## 验证

- `pytest tests/test_python_client.py -v`：11 项全部通过。
- `ESP-WLE-Client.exe --smoke-test` 通过（`version=2.1.0`，`pages=7`，内置 `CMSIS_DAP.dll` 98,816 B）。
- ESP32-S3 与 ESP8266 全部目标（`esp01_1m` / `esp01` / `esp12e`）编译通过。

@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title ESP-WLE-Debug ESP8266 固件一键烧录工具
cd /d "%~dp0"

rem ==========================================================================
rem  ESP-WLE-Debug ESP8266 (ESP-01 / ESP-01S / ESP-12E/F) 串口烧录脚本
rem  用法: flash_esp8266.bat [COM端口] [烧录方式 1/2] [Flash容量 1/2/3] [--check]
rem    方式 1: 标准烧录（推荐） 只写固件@0x0，保留 EEPROM 中的 WiFi/设备配置
rem    方式 2: 恢复出厂并烧录 先擦除 EEPROM 配置扇区，再写固件@0x0
rem    Flash容量: 1 = 1MB (ESP-01S, 默认)   2 = 512KB (ESP-01)   3 = 4MB (ESP-12E/F)
rem  --check: 只检查文件和打印命令，不连接串口、不写入 Flash
rem ==========================================================================

set "SCRIPT_DIR=%~dp0"

set "BAUD=460800"
if defined WLE_FLASH_BAUD set "BAUD=%WLE_FLASH_BAUD%"

if /i "%~1"=="--help" goto USAGE
if /i "%~1"=="/?" goto USAGE

echo ========================================================
echo         ESP-WLE-Debug ESP8266 固件烧录工具
echo ========================================================
echo.
echo  [接线与下载模式 - ESP-01 / ESP-01S (8 脚)]
echo    1. 使用 3.3V 稳定电源(500mA 及以上) 或 ESP-01 专用 USB 烧录器, 切勿接 5V。
echo    2. CH_PD(EN) 接 3.3V, GND 与烧录器共地, TX 接烧录器 RX, RX 接烧录器 TX。
echo    3. 进入下载模式: GPIO0 接 GND 后上电(或点按 RST), 烧录完成后断开 GPIO0 与 GND,
echo       再复位(或重新上电)即可启动固件。
echo    4. 烧录前请关闭串口监视器、Keil、PlatformIO 等占用串口的程序。
echo    5. 请先断开 SWCLK/SWDIO 上的目标板连线, 避免 GPIO0/GPIO2 启动电平和目标互相干扰。
echo.

rem ---------------------------------------------------------------- esptool
set "ESPTOOL_RUN="
if defined ESPTOOL_EXE goto VERIFY_ESPTOOL_EXE

set "PIO_PY=%USERPROFILE%\.platformio\penv\Scripts\python.exe"
set "PIO_ESPTOOL=%USERPROFILE%\.platformio\packages\tool-esptoolpy\esptool.py"
if exist "%PIO_PY%" if exist "%PIO_ESPTOOL%" set ESPTOOL_RUN="%PIO_PY%" "%PIO_ESPTOOL%"
if defined ESPTOOL_RUN goto VERIFY_ESPTOOL_RUN

for /f "delims=" %%E in ('where esptool.exe 2^>nul') do if not defined ESPTOOL_EXE set "ESPTOOL_EXE=%%E"
if defined ESPTOOL_EXE goto VERIFY_ESPTOOL_EXE
for /f "delims=" %%E in ('where esptool.py 2^>nul') do if not defined ESPTOOL_PY_PATH set "ESPTOOL_PY_PATH=%%E"
if defined ESPTOOL_PY_PATH set ESPTOOL_RUN="python" "%ESPTOOL_PY_PATH%"
if defined ESPTOOL_RUN goto VERIFY_ESPTOOL_RUN
goto NO_ESPTOOL

:VERIFY_ESPTOOL_EXE
if not exist "%ESPTOOL_EXE%" goto NO_ESPTOOL
set ESPTOOL_RUN="%ESPTOOL_EXE%"
:VERIFY_ESPTOOL_RUN
%ESPTOOL_RUN% version >nul 2>nul
if errorlevel 1 goto NO_ESPTOOL
echo [信息] esptool: %ESPTOOL_RUN%
echo.

rem ------------------------------------------------------------------- port
set "COM_PORT=%~1"
if defined COM_PORT goto VALIDATE_PORT

echo  [当前检测到的串口]
powershell.exe -NoProfile -Command "[System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object { [int]($_ -replace '[^0-9]','') }" 2>nul
echo.
echo  如果没有看到 COM 端口, 请检查数据线和 USB 转串口驱动。
set "INPUT_PORT="
set /p "INPUT_PORT=请输入 ESP8266 的串口号 (例如 COM5): "
if not defined INPUT_PORT goto NO_PORT
set "COM_PORT=%INPUT_PORT%"

:VALIDATE_PORT
set "COM_PORT=%COM_PORT: =%"
echo %COM_PORT%| findstr /r /i "^COM[0-9][0-9]*$" >nul
if errorlevel 1 goto BAD_PORT

rem ------------------------------------------------------------------- mode
set "MODE=%~2"
set "CAP=%~3"
set "DRY_RUN=0"
if /i "%~3"=="--check" set "CAP="
if /i "%~3"=="--dry-run" set "CAP="
if /i "%~3"=="--check" set "DRY_RUN=1"
if /i "%~3"=="--dry-run" set "DRY_RUN=1"
if /i "%~4"=="--check" set "DRY_RUN=1"
if /i "%~4"=="--dry-run" set "DRY_RUN=1"
if defined MODE goto VALIDATE_MODE

echo.
echo  [烧录方式]
echo    1. 标准烧录（推荐）: 写入固件@0x0, 保留 EEPROM 中的 WiFi/设备配置
echo    2. 恢复出厂并烧录: 先擦除 EEPROM 配置扇区, 再写入固件 (会清空配网信息)
echo.
set "INPUT_MODE="
set /p "INPUT_MODE=请选择烧录方式 [1/2, 直接回车默认 1]: "
if not defined INPUT_MODE set "INPUT_MODE=1"
set "MODE=%INPUT_MODE%"

:VALIDATE_MODE
if not "%MODE%"=="1" if not "%MODE%"=="2" goto BAD_MODE

rem ------------------------------------------------------- flash capacity / firmware variant
if defined CAP goto CAP_READY
if not "%DRY_RUN%"=="1" goto ASK_CAP
if "%~3"=="2" set "CAP=2"
if "%~3"=="3" set "CAP=3"
goto CAP_DEFAULT
:ASK_CAP
echo.
echo  [模块 Flash 容量]
echo    1. 1MB  (ESP-01S, 默认)
echo    2. 512KB (ESP-01 老版)
echo    3. 4MB  (ESP-12E / ESP-12F)
echo.
set "INPUT_CAP="
set /p "INPUT_CAP=请选择 [1/2/3, 直接回车默认 1]: "
if not defined INPUT_CAP set "INPUT_CAP=1"
set "CAP=%INPUT_CAP%"
goto CAP_READY
:CAP_DEFAULT
if not defined CAP set "CAP=1"
goto CAP_READY

:CAP_READY
if "%CAP%"=="1" set "EEPROM_ADDR=0xFB000" & set "CAP_NAME=1MB (ESP-01S)" & set "FW_ENV=esp01_1m" & set "FW_FILE=firmware-esp01_1m.bin"
if "%CAP%"=="2" set "EEPROM_ADDR=0x7B000" & set "CAP_NAME=512KB (ESP-01)" & set "FW_ENV=esp01" & set "FW_FILE=firmware-esp01.bin"
if "%CAP%"=="3" set "EEPROM_ADDR=0x3FB000" & set "CAP_NAME=4MB (ESP-12E/F)" & set "FW_ENV=esp12e" & set "FW_FILE=firmware-esp12e.bin"
if not defined EEPROM_ADDR goto BAD_CAP

rem ----------------------------------------------------------- firmware file
set "FW_BIN="
if defined WLE_FW_BIN set "FW_BIN=%WLE_FW_BIN%"
if defined FW_BIN goto FW_FOUND_OVERRIDE
if exist "%SCRIPT_DIR%firmware-esp8266\%FW_FILE%" set "FW_BIN=%SCRIPT_DIR%firmware-esp8266\%FW_FILE%"
if defined FW_BIN goto FW_FOUND
if exist "%SCRIPT_DIR%dist\firmware-esp8266\%FW_FILE%" set "FW_BIN=%SCRIPT_DIR%dist\firmware-esp8266\%FW_FILE%"
if defined FW_BIN goto FW_FOUND
if exist "%SCRIPT_DIR%firmware-esp8266\.pio\build\%FW_ENV%\firmware.bin" set "FW_BIN=%SCRIPT_DIR%firmware-esp8266\.pio\build\%FW_ENV%\firmware.bin"
if defined FW_BIN goto FW_FOUND
rem 兼容只放了单个 firmware.bin 的目录 (仅推荐 1MB 模块使用)
if exist "%SCRIPT_DIR%firmware-esp8266\firmware.bin" set "FW_BIN=%SCRIPT_DIR%firmware-esp8266\firmware.bin"
if defined FW_BIN goto FW_FOUND
if exist "%SCRIPT_DIR%dist\firmware-esp8266\firmware.bin" set "FW_BIN=%SCRIPT_DIR%dist\firmware-esp8266\firmware.bin"
if defined FW_BIN goto FW_FOUND
goto MISSING_FW

:FW_FOUND_OVERRIDE
if not exist "%FW_BIN%" goto MISSING_FW
:FW_FOUND
for %%F in ("%FW_BIN%") do set "FW_SIZE=%%~zF"
echo [信息] 模块型号: %CAP_NAME%  (编译环境 %FW_ENV%)
echo [信息] 固件文件: %FW_BIN%  (%FW_SIZE% 字节)
goto MODE_READY

:MISSING_FW
echo.
echo [错误] 找不到对应 %CAP_NAME% 的固件镜像。
echo        可在 firmware-esp8266 目录执行: pio run -e %FW_ENV%
echo        或设置环境变量 WLE_FW_BIN 指向 firmware.bin 的完整路径。
goto FAIL_PAUSE

:MODE_READY
echo.
echo --------------------------------------------------------
if "%MODE%"=="1" echo  烧录方式: 标准烧录 (固件 @ 0x0, 保留 EEPROM 配置)
if "%MODE%"=="2" echo  烧录方式: 恢复出厂并烧录 (擦除 EEPROM 扇区 %EEPROM_ADDR%, 再写固件)
echo  串口: %COM_PORT%    波特率: %BAUD%
echo --------------------------------------------------------
echo.
if "%MODE%"=="1" goto FLASH_MODE_1

rem ------------------------------------------------------------ mode 2
if "%DRY_RUN%"=="1" goto DRY_MODE_2
echo [警告] 将擦除 EEPROM 配置扇区 %EEPROM_ADDR% (4KB), 设备会回到未配网状态。
echo        模块容量按 %CAP_NAME% 处理; 若选错容量, 配置不会被清空(但固件仍会正常写入)。
set "CONFIRM="
set /p "CONFIRM=输入 Y 确认继续, 其他任意键取消: "
if /i not "%CONFIRM%"=="Y" goto CANCELLED
echo.
echo 步骤 1/2: 擦除 EEPROM 配置扇区...
%ESPTOOL_RUN% --chip esp8266 --port "%COM_PORT%" --baud %BAUD% --before default_reset --after no_reset erase_region %EEPROM_ADDR% 0x1000
if errorlevel 1 goto FLASH_FAIL
echo 步骤 2/2: 写入固件...
%ESPTOOL_RUN% --chip esp8266 --port "%COM_PORT%" --baud %BAUD% --before no_reset --after hard_reset write_flash -z --flash_mode dout --flash_freq 40m --flash_size detect 0x0 "%FW_BIN%"
if errorlevel 1 goto FLASH_FAIL
goto SUCCESS

rem ------------------------------------------------------------ mode 1
:FLASH_MODE_1
if "%DRY_RUN%"=="1" goto DRY_MODE_1
echo 正在烧录固件, 请勿断电或拔线...
echo.
%ESPTOOL_RUN% --chip esp8266 --port "%COM_PORT%" --baud %BAUD% --before default_reset --after hard_reset write_flash -z --flash_mode dout --flash_freq 40m --flash_size detect 0x0 "%FW_BIN%"
if errorlevel 1 goto FLASH_FAIL
goto SUCCESS

:DRY_MODE_1
echo [检查模式] 将执行以下命令, 不会连接串口:
echo %ESPTOOL_RUN% --chip esp8266 --port "%COM_PORT%" --baud %BAUD% --before default_reset --after hard_reset write_flash -z --flash_mode dout --flash_freq 40m --flash_size detect 0x0 "%FW_BIN%"
goto DRY_SUCCESS

:DRY_MODE_2
echo [检查模式] 将执行以下命令, 不会连接串口:
echo %ESPTOOL_RUN% --chip esp8266 --port "%COM_PORT%" --baud %BAUD% --before default_reset --after no_reset erase_region %EEPROM_ADDR% 0x1000
echo %ESPTOOL_RUN% --chip esp8266 --port "%COM_PORT%" --baud %BAUD% --before no_reset --after hard_reset write_flash -z --flash_mode dout --flash_freq 40m --flash_size detect 0x0 "%FW_BIN%"
goto DRY_SUCCESS

:DRY_SUCCESS
echo.
echo [检查通过] esptool、串口格式与固件文件均有效; 本次没有写入 Flash。
exit /b 0

:SUCCESS
echo.
echo ========================================================
echo  [烧录成功!] esptool 已完成写入并校验。
echo  请断开 GPIO0 与 GND 的连接, 然后按一下 RST 或重新上电。
echo.
echo  首次使用或未配网:
echo    等待约 20 秒, 手机/电脑连接热点 ESP-WLE-XXXX (无密码),
echo    浏览器访问 http://192.168.4.1 完成 Wi-Fi 配置。
echo  已配网设备:
echo    会自动连回原 Wi-Fi, 在 PC 客户端点击“搜索局域网设备”即可。
echo    (ESP8266 连上路由器后 HTTP 管理页自动关闭, 调试端口 3240/3241 生效)
echo ========================================================
echo.
if not defined WLE_FLASH_NO_PAUSE pause
exit /b 0

:FLASH_FAIL
echo.
echo ========================================================
echo  [烧录失败] 请检查:
echo    1. 串口号是否正确, 在设备管理器中查看“端口 (COM 和 LPT)”。
echo    2. 是否已进入下载模式: GPIO0 接 GND 后上电或点按 RST, 再运行本脚本。
echo    3. 3.3V 电源是否足够 (ESP8266 发射峰值电流约 300mA), 不要接 5V。
echo    4. TX/RX 是否交叉连接 (模块 TX -> 烧录器 RX), CH_PD(EN) 是否接 3.3V。
echo    5. 是否已断开目标板的 SWCLK/SWDIO 连线 (GPIO0/GPIO2 被拉低会无法启动)。
echo    6. 尝试用环境变量 WLE_FLASH_BAUD=115200 降低波特率后重试。
echo ========================================================
echo.
if not defined WLE_FLASH_NO_PAUSE pause
exit /b 1

:NO_ESPTOOL
echo [错误] 未找到可用的 esptool。
echo.
echo 解决方法（任选其一）:
echo   1. 安装 PlatformIO (本机 %USERPROFILE%\.platformio\packages\tool-esptoolpy\esptool.py)。
echo   2. 执行: python -m pip install esptool
echo      然后设置环境变量 ESPTOOL_EXE 指向 esptool.exe 的完整路径。
echo   3. 将 esptool.exe 所在目录加入 PATH。
echo.
goto FAIL_PAUSE

:NO_PORT
echo.
echo [已取消] 没有输入串口号。
if not defined WLE_FLASH_NO_PAUSE pause
exit /b 1

:BAD_PORT
echo.
echo [错误] 串口号格式无效: "%COM_PORT%"
echo        正确格式类似 COM3、COM5、COM12。
goto FAIL_PAUSE

:BAD_MODE
echo.
echo [错误] 烧录方式无效: "%MODE%"
echo        请输入 1 或 2。
goto FAIL_PAUSE

:BAD_CAP
echo.
echo [错误] Flash 容量选项无效: "%CAP%"
echo        请输入 1 (1MB)、2 (512KB) 或 3 (4MB)。
goto FAIL_PAUSE

:CANCELLED
echo.
echo [已取消] 未进行任何烧录操作。
if not defined WLE_FLASH_NO_PAUSE pause
exit /b 1

:FAIL_PAUSE
echo.
if not defined WLE_FLASH_NO_PAUSE pause
exit /b 1

:USAGE
echo 用法: flash_esp8266.bat [COM端口] [烧录方式 1/2] [Flash容量 1/2/3] [--check]
echo.
echo   flash_esp8266.bat                     交互式选择串口、烧录方式和模块容量
echo   flash_esp8266.bat COM5                指定串口, 其余交互式选择
echo   flash_esp8266.bat COM5 1              标准烧录（推荐, 1MB ESP-01S, 保留配置）
echo   flash_esp8266.bat COM5 1 1            标准烧录, 1MB (ESP-01S)
echo   flash_esp8266.bat COM5 1 2            标准烧录, 512KB (ESP-01)
echo   flash_esp8266.bat COM5 1 3            标准烧录, 4MB (ESP-12E/F)
echo   flash_esp8266.bat COM5 2 1            恢复出厂并烧录, 1MB (清空配置)
echo   flash_esp8266.bat COM5 1 1 --check    只检查文件和打印命令, 不烧录
echo.
echo 可选环境变量:
echo   ESPTOOL_EXE        指定 esptool.exe 完整路径
echo   WLE_FW_BIN         指定 firmware.bin 完整路径
echo   WLE_FLASH_BAUD     覆盖烧录波特率, 默认 460800
echo.
exit /b 0
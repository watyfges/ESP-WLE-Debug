@echo off
chcp 65001 >nul
setlocal EnableExtensions
title ESP-WLE-Debug ESP32-S3 固件一键烧录工具
cd /d "%~dp0"

rem ==========================================================================
rem  ESP-WLE-Debug ESP32-S3 串口烧录脚本
rem  用法: flash_esp32s3.bat [COM端口] [烧录方式 1/2/3] [--check]
rem    方式 1: 标准烧录（推荐） bootloader + 分区表 + boot_app0 + app，保留 NVS
rem    方式 2: 完整整包烧录   merged.bin 写到 0x0，清空 NVS 配网信息
rem    方式 3: 仅更新应用     app.bin 写到 0x10000，保留 bootloader / 分区表 / NVS
rem  --check: 只检查文件和打印命令，不连接串口、不写入 Flash
rem ==========================================================================

set "SCRIPT_DIR=%~dp0"
set "FW_DIR=%SCRIPT_DIR%dist\firmware-esp32s3"
if exist "%SCRIPT_DIR%firmware-esp32s3\firmware-esp32s3.ino.merged.bin" set "FW_DIR=%SCRIPT_DIR%firmware-esp32s3"
set "BOOTLOADER=%FW_DIR%\firmware-esp32s3.ino.bootloader.bin"
set "PARTITIONS=%FW_DIR%\firmware-esp32s3.ino.partitions.bin"
set "BOOT_APP0=%FW_DIR%\boot_app0.bin"
set "APP_BIN=%FW_DIR%\firmware-esp32s3.ino.bin"
set "MERGED_BIN=%FW_DIR%\firmware-esp32s3.ino.merged.bin"

set "BAUD=921600"
if defined WLE_FLASH_BAUD set "BAUD=%WLE_FLASH_BAUD%"

if /i "%~1"=="--help" goto USAGE
if /i "%~1"=="/?" goto USAGE

echo ========================================================
echo          ESP-WLE-Debug ESP32-S3 固件烧录工具
echo ========================================================
echo.
echo  [接线提示]
echo    1. 推荐使用 ESP32-S3-DevKitC-1 上标有 UART / COM 的 USB 口。
echo    2. 若无法自动进入下载模式: 按住 BOOT, 点按一下 RESET/EN,
echo       松开 BOOT 后再执行本脚本。
echo    3. 烧录前请关闭串口监视器、Keil、PlatformIO 等占用串口的程序。
echo.

rem ---------------------------------------------------------------- esptool
if defined ESPTOOL_EXE goto VERIFY_ESPTOOL
if not defined LOCALAPPDATA goto FIND_ESPTOOL_PATH
for /d %%D in ("%LOCALAPPDATA%\Arduino15\packages\esp32\tools\esptool_py\*") do (
    if exist "%%~fD\esptool.exe" set "ESPTOOL_EXE=%%~fD\esptool.exe"
)
if defined ESPTOOL_EXE goto VERIFY_ESPTOOL

:FIND_ESPTOOL_PATH
for /f "delims=" %%E in ('where esptool.exe 2^>nul') do if not defined ESPTOOL_EXE set "ESPTOOL_EXE=%%E"
if not defined ESPTOOL_EXE goto NO_ESPTOOL

:VERIFY_ESPTOOL
if not exist "%ESPTOOL_EXE%" goto NO_ESPTOOL
"%ESPTOOL_EXE%" --chip esp32s3 version >nul 2>nul
if errorlevel 1 goto OLD_ESPTOOL
echo [信息] esptool: "%ESPTOOL_EXE%"
echo.

rem ------------------------------------------------------------------- port
set "COM_PORT=%~1"
if defined COM_PORT goto VALIDATE_PORT

echo  [当前检测到的串口]
powershell.exe -NoProfile -Command "[System.IO.Ports.SerialPort]::GetPortNames() | Sort-Object { [int]($_ -replace '[^0-9]','') }" 2>nul
echo.
echo  如果没有看到 COM 端口, 请检查数据线和 USB 转串口驱动。
set "INPUT_PORT="
set /p "INPUT_PORT=请输入 ESP32-S3 的串口号 (例如 COM5): "
if not defined INPUT_PORT goto NO_PORT
set "COM_PORT=%INPUT_PORT%"

:VALIDATE_PORT
set "COM_PORT=%COM_PORT: =%"
echo %COM_PORT%| findstr /r /i "^COM[0-9][0-9]*$" >nul
if errorlevel 1 goto BAD_PORT

rem ------------------------------------------------------------------- mode
set "MODE=%~2"
set "DRY_RUN=0"
if /i "%~3"=="--check" set "DRY_RUN=1"
if /i "%~3"=="--dry-run" set "DRY_RUN=1"
if defined MODE goto VALIDATE_MODE

echo.
echo  [烧录方式]
echo    1. 标准烧录（推荐）: bootloader + 分区表 + 应用, 保留 NVS 中的 Wi-Fi 配置
echo    2. 完整整包烧录: merged.bin 写到 0x0, 用于首次烧录或救砖, 会清空 NVS 配网信息
echo    3. 仅更新应用: app.bin 写到 0x10000, 保留 bootloader / 分区表 / NVS, 速度最快
echo.
set "INPUT_MODE="
set /p "INPUT_MODE=请选择烧录方式 [1/2/3, 直接回车默认 1]: "
if not defined INPUT_MODE set "INPUT_MODE=1"
set "MODE=%INPUT_MODE%"

:VALIDATE_MODE
if not "%MODE%"=="1" if not "%MODE%"=="2" if not "%MODE%"=="3" goto BAD_MODE

rem ----------------------------------------------------------- firmware files
if "%MODE%"=="1" goto CHECK_STANDARD
if "%MODE%"=="2" goto CHECK_MERGED
goto CHECK_APP_ONLY

:CHECK_STANDARD
if not exist "%BOOTLOADER%" echo [错误] 缺少文件: %BOOTLOADER%
if not exist "%PARTITIONS%" echo [错误] 缺少文件: %PARTITIONS%
if not exist "%BOOT_APP0%" echo [错误] 缺少文件: %BOOT_APP0%
if not exist "%APP_BIN%" echo [错误] 缺少文件: %APP_BIN%
if not exist "%BOOTLOADER%" goto MISSING_FW
if not exist "%PARTITIONS%" goto MISSING_FW
if not exist "%BOOT_APP0%" goto MISSING_FW
if not exist "%APP_BIN%" goto MISSING_FW
goto MODE_READY

:CHECK_MERGED
if not exist "%MERGED_BIN%" echo [错误] 缺少文件: %MERGED_BIN%
if not exist "%MERGED_BIN%" goto MISSING_FW
goto MODE_READY

:CHECK_APP_ONLY
if not exist "%APP_BIN%" echo [错误] 缺少文件: %APP_BIN%
if not exist "%APP_BIN%" goto MISSING_FW
goto MODE_READY

:MISSING_FW
echo.
echo 请确认固件目录中的文件完整: %FW_DIR%
echo 可在项目根目录重新运行 scripts\build_all.ps1 生成 dist 包, 或重新构建 ESP32-S3 固件。
goto FAIL_PAUSE

rem ------------------------------------------------------- confirm full image
if "%MODE%"=="2" goto CONFIRM_FULL
goto MODE_READY

:CONFIRM_FULL
if "%DRY_RUN%"=="1" goto MODE_READY
echo.
echo [警告] 完整整包烧录会把 merged.bin 从 0x0 写入 4MB 区域,
echo        覆盖 NVS 中的 Wi-Fi 配网信息, 烧录后需要重新配网。
set "CONFIRM="
set /p "CONFIRM=输入 Y 确认继续, 其他任意键取消: "
if /i not "%CONFIRM%"=="Y" goto CANCELLED

:MODE_READY
echo.
echo --------------------------------------------------------
if "%MODE%"=="1" echo  烧录方式: 标准烧录（四段镜像）
if "%MODE%"=="2" echo  烧录方式: 完整整包烧录（merged.bin）
if "%MODE%"=="3" echo  烧录方式: 仅更新应用（app.bin）
echo  串口: %COM_PORT%    波特率: %BAUD%
if "%MODE%"=="1" echo  地址: bootloader@0x0, partitions@0x8000, boot_app0@0xe000, app@0x10000
if "%MODE%"=="2" echo  地址: merged.bin@0x0
if "%MODE%"=="3" echo  地址: app.bin@0x10000
echo --------------------------------------------------------
echo.
if "%MODE%"=="1" goto FLASH_MODE_1
if "%MODE%"=="2" goto FLASH_MODE_2
goto FLASH_MODE_3

:FLASH_MODE_1
if "%DRY_RUN%"=="1" goto DRY_MODE_1
echo 正在烧录标准固件, 请勿断电或拔线...
echo.
"%ESPTOOL_EXE%" --chip esp32s3 --port "%COM_PORT%" --baud %BAUD% --before default-reset --after hard-reset write-flash -z --flash-mode keep --flash-freq keep --flash-size keep 0x0 "%BOOTLOADER%" 0x8000 "%PARTITIONS%" 0xe000 "%BOOT_APP0%" 0x10000 "%APP_BIN%"
if errorlevel 1 goto FLASH_FAIL
goto SUCCESS

:FLASH_MODE_2
if "%DRY_RUN%"=="1" goto DRY_MODE_2
echo 正在烧录完整整包, 请勿断电或拔线...
echo.
"%ESPTOOL_EXE%" --chip esp32s3 --port "%COM_PORT%" --baud %BAUD% --before default-reset --after hard-reset write-flash -z --flash-mode keep --flash-freq keep --flash-size keep 0x0 "%MERGED_BIN%"
if errorlevel 1 goto FLASH_FAIL
goto SUCCESS

:FLASH_MODE_3
if "%DRY_RUN%"=="1" goto DRY_MODE_3
echo 正在更新应用固件, 请勿断电或拔线...
echo.
"%ESPTOOL_EXE%" --chip esp32s3 --port "%COM_PORT%" --baud %BAUD% --before default-reset --after hard-reset write-flash -z --flash-mode keep --flash-freq keep --flash-size keep 0x10000 "%APP_BIN%"
if errorlevel 1 goto FLASH_FAIL
goto SUCCESS

:DRY_MODE_1
echo [检查模式] 将执行以下命令, 不会连接串口:
echo "%ESPTOOL_EXE%" --chip esp32s3 --port "%COM_PORT%" --baud %BAUD% --before default-reset --after hard-reset write-flash -z --flash-mode keep --flash-freq keep --flash-size keep 0x0 "%BOOTLOADER%" 0x8000 "%PARTITIONS%" 0xe000 "%BOOT_APP0%" 0x10000 "%APP_BIN%"
goto DRY_SUCCESS

:DRY_MODE_2
echo [检查模式] 将执行以下命令, 不会连接串口:
echo "%ESPTOOL_EXE%" --chip esp32s3 --port "%COM_PORT%" --baud %BAUD% --before default-reset --after hard-reset write-flash -z --flash-mode keep --flash-freq keep --flash-size keep 0x0 "%MERGED_BIN%"
goto DRY_SUCCESS

:DRY_MODE_3
echo [检查模式] 将执行以下命令, 不会连接串口:
echo "%ESPTOOL_EXE%" --chip esp32s3 --port "%COM_PORT%" --baud %BAUD% --before default-reset --after hard-reset write-flash -z --flash-mode keep --flash-freq keep --flash-size keep 0x10000 "%APP_BIN%"
goto DRY_SUCCESS

:DRY_SUCCESS
echo.
echo [检查通过] esptool、串口格式与固件文件均有效; 本次没有写入 Flash。
exit /b 0

:SUCCESS
echo.
echo ========================================================
echo  [烧录成功!] esptool 已完成写入并校验。
echo  设备将自动复位。若没有重启, 请按一下板上 RESET/EN 键。
echo.
echo  首次使用或未配网:
echo    等待约 20 秒, 连接热点 ESP-WLE-XXXX,
echo    浏览器访问 http://192.168.4.1 完成 Wi-Fi 配置。
echo  已配网设备:
echo    会自动连回原 Wi-Fi, 在客户端点击“搜索局域网设备”即可。
echo ========================================================
echo.
if not defined WLE_FLASH_NO_PAUSE pause
exit /b 0

:FLASH_FAIL
echo.
echo ========================================================
echo  [烧录失败] 请检查:
echo    1. 串口号是否正确, 在设备管理器中查看“端口 (COM 和 LPT)”。
echo    2. 是否使用板上标有 UART / COM 的 USB 口, 数据线是否支持数据传输。
echo    3. USB 转串口驱动是否已安装, 并且端口没有被其他软件占用。
echo    4. 尝试手动进入下载模式: 按住 BOOT, 点按 RESET/EN,
echo       松开 BOOT 后再次运行本脚本。
echo    5. 若仍失败, 可尝试用环境变量 WLE_FLASH_BAUD=115200 降低波特率。
echo    6. 若提示芯片不匹配, 请确认目标确实是 ESP32-S3 且为 UART 下载口。
echo ========================================================
echo.
if not defined WLE_FLASH_NO_PAUSE pause
exit /b 1

:NO_ESPTOOL
echo [错误] 未找到支持 ESP32-S3 的 esptool。
echo.
echo 解决方法（任选其一）:
echo   1. 在 Arduino IDE 中安装 ESP32 开发板核心（会附带 esptool）。
echo   2. 执行: python -m pip install esptool
echo      然后设置环境变量 ESPTOOL_EXE 指向 esptool.exe 的完整路径。
echo   3. 将 esptool.exe 所在目录加入 PATH。
echo.
goto FAIL_PAUSE

:OLD_ESPTOOL
echo [错误] 当前 esptool 版本不支持 ESP32-S3。
echo        发现: "%ESPTOOL_EXE%"
echo        请升级 esptool 到 4.x 或更高版本, 或安装 Arduino ESP32 核心。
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
echo        请输入 1、2 或 3。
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
echo 用法: flash_esp32s3.bat [COM端口] [烧录方式 1/2/3] [--check]
echo.
echo   flash_esp32s3.bat                 交互式选择串口和烧录方式
echo   flash_esp32s3.bat COM5            指定串口, 其余交互式选择
echo   flash_esp32s3.bat COM5 1          标准烧录（推荐, 保留 Wi-Fi 配网）
echo   flash_esp32s3.bat COM5 2          完整整包烧录（清空 NVS 配网信息）
echo   flash_esp32s3.bat COM5 3          仅更新应用（保留 bootloader / 分区表 / NVS）
echo   flash_esp32s3.bat COM5 1 --check  只检查文件和打印命令, 不烧录
echo.
echo 可选环境变量:
echo   ESPTOOL_EXE        指定支持 ESP32-S3 的 esptool.exe 完整路径
echo   WLE_FLASH_BAUD     覆盖烧录波特率, 默认 921600
echo.
exit /b 0

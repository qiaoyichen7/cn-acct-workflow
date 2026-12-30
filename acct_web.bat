@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PORT=8765"
if not "%~1"=="" set "PORT=%~1"

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] python not found. Please install Python 3.9+ and check "Add python.exe to PATH".
  pause
  exit /b 1
)

echo.
echo   ==========================================================
echo    代账人机协同工作台 - 正在启动本地服务
echo    http://127.0.0.1:%PORT%/
echo.
echo    浏览器会自动打开。关闭这个黑窗口 = 停止服务。
echo    所有数据只在本机，不联网、不上传。
echo   ==========================================================
echo.

python acct_web.py --port %PORT% --open
if errorlevel 1 (
  echo.
  echo [ERROR] 服务异常退出，请把上面的报错截图发给管理员。
  pause
)

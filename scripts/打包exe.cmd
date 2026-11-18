@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo   重新打包签到助手.exe
echo ============================================
echo.
echo 注意：必须用带 tkinter 的 Python（py -3），
echo       用错解释器打出来的 exe 打开会没反应。
echo.

py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name "签到助手" app_main.py
if errorlevel 1 (
    echo.
    echo [失败] 打包出错，请看上面的日志。
    pause
    exit /b 1
)

echo.
echo [完成] 新 exe 在 dist\签到助手.exe
echo        双击打开确认界面是否更新。
pause

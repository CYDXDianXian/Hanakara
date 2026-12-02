@echo off
cd /d "%~dp0"
echo 正在解除本目录文件的「来自 Internet」标记...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-ChildItem -LiteralPath '%~dp0' -Recurse -File | Unblock-File"
echo.
echo 完成。SmartScreen 的「已保护你的电脑」通常不会再出现。
echo 如果仍然出现：点「更多信息」-「仍要运行」，或把本文件夹加入 Windows Defender 排除项。
echo.
pause

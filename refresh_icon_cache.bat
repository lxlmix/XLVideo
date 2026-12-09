@echo off
chcp 65001 >nul
echo ============================================
echo  XLVideo 任务栏图标缓存刷新工具
echo ============================================
echo.
echo Windows 会缓存 exe 的任务栏图标，重建后可能仍显示旧图标。
echo 本脚本会清除图标缓存并重启资源管理器（任务栏会闪一下，属正常现象）。
echo.
pause

echo [1/3] 清除图标缓存...
ie4uinit.exe -show
if exist "%LOCALAPPDATA%\IconCache.db" del /f /q "%LOCALAPPDATA%\IconCache.db" >nul 2>&1
del /f /q "%LOCALAPPDATA%\Microsoft\Windows\Explorer\iconcache_*.db" >nul 2>&1

echo [2/3] 重启资源管理器...
taskkill /f /im explorer.exe >nul 2>&1
timeout /t 2 /nobreak >nul
start explorer.exe

echo [3/3] 完成。请重新运行 XLVideo.exe 查看任务栏图标。
echo.
pause

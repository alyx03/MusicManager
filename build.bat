@echo off
REM build.bat - conda 环境专用打包脚本（已按本机配置）
set CONDA_ROOT=C:\Users\alice\miniconda3
set ENV_NAME=musicmgr

cd /d %~dp0

echo [0/4] 激活 conda 环境 %ENV_NAME% ...
call %CONDA_ROOT%\Scripts\activate.bat %ENV_NAME%

REM 强制校验：python 必须来自 musicmgr 环境
python -c "import sys; p=sys.executable; assert 'envs\\%ENV_NAME%' in p, 'ERROR: wrong python: '+p; print('Python OK:', p)"
if errorlevel 1 (
    echo 错误：Python 环境不对，请检查 CONDA_ROOT 和 ENV_NAME
    pause
    exit /b 1
)

echo [1/4] 安装依赖（幂等，已装自动跳过）...
pip install -q PySide6-Essentials mutagen send2trash pyinstaller

echo [2/4] 打包中（约 2-3 分钟）...
python -m PyInstaller build.spec --noconfirm --clean
if errorlevel 1 (
    echo 打包失败，请查看上方报错
    pause
    exit /b 1
)

echo [3/4] 生成发布压缩包...
timeout /t 2 /nobreak >nul
powershell -NoProfile -Command "Compress-Archive -Path 'dist\MusicManager\*' -DestinationPath 'dist\MusicManager-v1.0.0-win64.zip' -Force"
if errorlevel 1 (
    echo 压缩失败：dist\MusicManager 目录可能正被杀毒软件或资源管理器占用，请稍后再试
    pause
    exit /b 1
)

echo [4/4] 验证产物...
if exist dist\MusicManager\MusicManager.exe (
    echo.
    echo ============================================
    echo  打包成功！产物：
    echo    dist\MusicManager\MusicManager.exe
    echo    dist\MusicManager-v1.0.0-win64.zip
    echo ============================================
) else (
    echo 错误：未找到 exe，检查 PyInstaller 输出
)
pause

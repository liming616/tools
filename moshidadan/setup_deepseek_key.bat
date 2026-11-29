@echo off
chcp 65001 >nul 2>&1
title 生成 DeepSeek API Key 密文
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"

echo ========================================
echo   生成 DeepSeek API Key 密文
echo ========================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo 未找到 Python，请先安装 Python 3.10+ 并加入 PATH。
    pause
    exit /b 1
)

python -c "import cryptography" >nul 2>&1
if errorlevel 1 (
    echo 正在安装 cryptography...
    python -m pip install "cryptography>=42.0.0"
    if errorlevel 1 (
        echo cryptography 安装失败。
        pause
        exit /b 1
    )
)

if not exist "app_secret_key.generated.py" (
    echo 首次使用，正在生成 AES 主密钥...
    python deepseek_key_tool.py init-master-key
    if errorlevel 1 (
        echo 主密钥生成失败。
        pause
        exit /b 1
    )
)

echo 请输入 DeepSeek API Key。输入内容不会显示。
python deepseek_key_tool.py encrypt-build-key
if errorlevel 1 (
    echo 密文生成失败。
    pause
    exit /b 1
)

echo.
echo 正在验证密文...
python deepseek_key_tool.py verify
if errorlevel 1 (
    echo 密文验证失败。
    pause
    exit /b 1
)

echo.
echo 密文已生成：
echo %CD%\app_secret.generated.json
echo.
echo 下一步：运行 build.bat 重新打包。
pause
exit /b 0

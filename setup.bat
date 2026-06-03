@echo off
chcp 65001 >nul
title 微信群聊日报 - 一键设置

setlocal enabledelayedexpansion

:: 自动获取当前目录（不管用户 clone 到哪）
set "PROJECT_DIR=%~dp0"
set "PROJECT_DIR=%PROJECT_DIR:~0,-1%"

echo ============================================
echo  微信群聊日报一键设置
echo  目录: %PROJECT_DIR%
echo ============================================
echo.

:: Step 1: 复制配置模板
echo [1/5] 创建配置文件...
if not exist "%PROJECT_DIR%\config.json" (
    copy "%PROJECT_DIR%\config.example.json" "%PROJECT_DIR%\config.json" >nul
    echo ✅ 已生成 config.json，请编辑填入你的群名
) else (
    echo ⏭ config.json 已存在，跳过
)

if not exist "%PROJECT_DIR%\.env" (
    copy "%PROJECT_DIR%\.env.example" "%PROJECT_DIR%\.env" >nul
    echo ✅ 已生成 .env，请编辑填入你的 API Key
    echo ⚠️ 用记事本打开 .env，把 sk-xxx 换成你的 DeepSeek API Key
) else (
    echo ⏭ .env 已存在，跳过
)
echo.

:: Step 2: 安装 Python 依赖
echo [2/5] 安装 Python 依赖...
if exist "%PROJECT_DIR%\requirements.txt" (
    pip install -r "%PROJECT_DIR%\requirements.txt"
    if !ERRORLEVEL! equ 0 (
        echo ✅ 依赖安装完成
    ) else (
        echo ⚠️ 依赖安装失败，请手动运行: pip install -r requirements.txt
    )
) else (
    echo ⏭ requirements.txt 不存在，创建最小依赖...
    echo requests> "%PROJECT_DIR%\requirements.txt"
    pip install -r "%PROJECT_DIR%\requirements.txt" >nul
    echo ✅ 最小依赖已安装
)
echo.

:: Step 3: 初始化 wx-cli
echo [3/5] 初始化 wx-cli（读取微信数据库密钥）...
echo 请确保微信 PC 版已登录并正在运行！
echo.
cd /d "%PROJECT_DIR%"
.\wx-cli.exe init
if !ERRORLEVEL! equ 0 (
    echo ✅ wx-cli 初始化成功
) else (
    echo ⚠️ 初始化失败，请确认：
    echo   - 微信已打开并登录
    echo   - 微信版本是 4.1.1.19（或兼容版本）
    echo   - 以管理员身份运行此脚本
)
echo.

:: Step 4: 手动测试
echo [4/5] 测试运行...
python "%PROJECT_DIR%\wechat_daily_report.py"
if !ERRORLEVEL! equ 0 (
    echo ✅ 脚本运行成功！日报已生成
) else (
    echo ⚠️ 运行报错，请看上方日志排查
)
echo.

:: Step 5: 注册计划任务
echo [5/5] 注册计划任务（每天 22:00 自动运行）...
powershell -ExecutionPolicy Bypass -File "%PROJECT_DIR%\register_task.ps1"
if !ERRORLEVEL! equ 0 (
    echo ✅ 计划任务注册成功
) else (
    echo ⚠️ 计划任务注册失败，可稍后手动注册
    echo   管理员 PowerShell 运行: .\register_task.ps1
)
echo.

echo ============================================
echo  设置完成！
echo.
echo  日报位置：%PROJECT_DIR%\reports\
echo.
echo  手动运行：python "%PROJECT_DIR%\wechat_daily_report.py"
echo ============================================

pause

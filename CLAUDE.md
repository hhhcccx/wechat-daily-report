# 微信群聊日报系统 - 项目规则

## 项目简介

每天晚上 22:00 自动抓取微信群聊当日消息 → DeepSeek API 摘要 → 生成结构化 HTML 日报（含实操案例、工具推荐、商业机会、树林发言精选等）。

## 技术栈

- **消息获取**：wx-cli（Rust 二进制，从微信进程内存提取密钥，读取 SQLite 数据库）
- **AI 摘要**：DeepSeek API（OpenAI-compatible）
- **报告渲染**：自包含 HTML（内嵌 CSS，无外部依赖）
- **定时执行**：Windows 计划任务（每天 22:00）

## 快速安装

### 前置条件

1. Windows 系统（目前仅支持 Windows）
2. 微信 PC 版 **4.1.1.19**（[点此下载](https://github.com/iibob/wechat-win-archive/releases/tag/v4.1.1.19)）
   - ⚠️ 新版微信不兼容，不要升级！
   - 安装后关闭自动更新
3. Python 3.10+
4. DeepSeek API Key（[官网申请](https://platform.deepseek.com/)）

### 安装步骤

```powershell
# 1. 克隆仓库
git clone <你的仓库地址>
cd wechat-daily-report

# 2. 复制配置
copy config.example.json config.json
copy .env.example .env
# → 编辑 .env：将 ANTHROPIC_API_KEY 改为你的 DeepSeek API Key
# → 编辑 config.json：将 groups 改为你的群名

# 3. 安装 Python 依赖
pip install -r requirements.txt

# 4. 初始化 wx-cli（以管理员身份运行，确保微信已登录）
.\wx-cli.exe init

# 5. 手动测试
python wechat_daily_report.py

# 6. 注册计划任务（每天 22:00 自动运行，管理员 PowerShell）
.\register_task.ps1
```

也可以直接双击 `setup.bat`（以管理员身份），它会自动完成 2-6 步。

### 如果 wx-cli 初始化失败

常见原因：
- 微信版本不是 4.1.1.19 → 下载指定版本
- 微信未登录 → 先扫码登录
- 未以管理员身份运行 → 右键"以管理员身份运行"

### 如何确认 wx-cli 正常工作

```powershell
# 列出可用的会话/群聊
.\wx-cli.exe sessions
```

## 运行

```powershell
python wechat_daily_report.py
```

日报将生成到 `reports/` 目录。

## 配置说明

参见 `config.example.json`，主要参数：
- `groups`：要监控的群聊名称数组
- `model`：AI 模型（默认 `deepseek-chat`）
- `api_base`：API 端点（默认 `https://api.deepseek.com`）
- `desktop_backup`：是否同步到桌面（`true`/`false`）

## 日报内容结构

新生成的日报包含以下区块（按优先级排列）：
1. 📋 **今日速览** — 今天最重要的 3 件事
2. 📊 **统计数据** — 消息数、活跃人数、时间跨度、热词
3. 🌳 **核心人物发言精选** — 重点关注人物的发言汇总
4. 💡 **实操案例** — 每个案例含背景/经过/操作/工具/成果/启发
5. 🔧 **工具推荐** — 含名称/价格/推荐人/注意事项
6. 💰 **商业机会** — 可操作的赚钱思路
7. 🔥 **话题热度排名** — 带进度条排序
8. 📑 **话题详情** — 可折叠展开，含关键点和时间线

## 关键文件

| 文件 | 说明 |
|------|------|
| `wechat_daily_report.py` | 主脚本 |
| `config.json` | 你的配置（不上传 Git） |
| `.env` | API Key（不上传 Git） |
| `config.example.json` | 配置模板 |
| `wx-cli.exe` | 微信消息提取工具 |
| `all_keys.json` | wx-cli 生成的密钥文件（不上传 Git） |
| `setup.bat` | 一键安装脚本 |
| `register_task.ps1` | 计划任务注册脚本 |

## 红线

- 不要升级微信（必须 4.1.1.19 或兼容版本）
- 不要泄露 `all_keys.json` 和 `.env`
- 不要用 `shell=True` 调用子进程

# 微信群聊日报自动生成系统

> 每天晚上 22:00 自动抓取微信群聊消息 → AI 摘要 → 生成结构化 HTML 日报。
>
> 不只是消息汇总，而是**有价值的信息筛选**——自动提取实操案例、工具推荐、商业机会，过滤低价值内容。

![日报截图](screenshot.png)
*↑ 日报效果示例（截图待补充）*

---

## ✨ 特性

- **全自动** — 每天定时抓取群消息，无需手动操作
- **AI 摘要** — 基于 DeepSeek API，自动提炼核心信息
- **价值筛选** — 不是简单罗列消息，而是按价值层级筛选：
  - 💡 实操案例（含背景/操作/工具/成果）
  - 🔧 工具推荐（含价格/推荐人/注意事项）
  - 💰 商业机会和赚钱思路
  - 🌳 核心人物发言精选
- **美观 HTML** — 自包含网页，双击即看，无需服务器
- **隐私安全** — 本地运行，聊天记录不上传第三方（仅调用 DeepSeek API 做摘要）

---

## 📋 预览

日报内容结构（从上到下）：

```
📋 今日速览      ← 最重要的 3 件事
📊 统计数据      ← 消息数、活跃人数、热词
🌳 核心人物发言   ← 重点关注人物的每条发言
💡 实操案例      ← 谁做了什么、怎么做的、成果如何
🔧 工具推荐      ← 有具体名称、价格、使用建议
💰 商业机会      ← 可操作的赚钱思路
🔥 话题热度排名   ← 按热度排序的话题
📑 话题详情      ← 可折叠展开，含时间线和关键结论
```

---

## 🛠 前置条件

| 条件 | 说明 | 获取方式 |
|------|------|---------|
| Windows | 仅支持 Windows（依赖 wx-cli） | — |
| 微信 PC 版 **4.1.1.19** | ⚠️ 必须特定版本，新版不兼容 | [点此下载](https://github.com/iibob/wechat-win-archive/releases/tag/v4.1.1.19) |
| Python 3.10+ | 运行脚本 | [python.org](https://www.python.org/downloads/) |
| DeepSeek API Key | AI 摘要接口 | [platform.deepseek.com](https://platform.deepseek.com/) |

### 关于微信版本的说明

这个工具依赖 wx-cli 从微信进程内存中提取加密密钥，**只兼容特定的微信版本**。

**当前兼容版本：4.1.1.19**

安装后请关闭微信自动更新：
1. 微信左下角菜单 → 设置
2. 通用设置 → 取消勾选"自动更新"

> 如果微信更新了，wx-cli 会无法提取密钥，需要降级或等 wx-cli 更新。

---

## 🚀 快速安装

### 方式一：手动安装（推荐）

按顺序执行以下步骤：

#### 1. 克隆仓库

```powershell
git clone <你的仓库地址>
cd wechat-daily-report
```

#### 2. 创建配置文件

```powershell
copy config.example.json config.json
copy .env.example .env
```

#### 3. 配置 API Key

用记事本打开 `.env`，把这一行：

```
ANTHROPIC_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

改为你的 DeepSeek API Key：

```
ANTHROPIC_API_KEY=sk-你的真实key
```

> 💡 变量名保持 `ANTHROPIC_API_KEY` 是为了兼容性，实际调用的是 DeepSeek API。

#### 4. 配置群名

用记事本打开 `config.json`，找到：

```json
"groups": ["请修改为你的群名"]
```

改为你想监控的群聊名称（支持多个群）：

```json
"groups": ["交流群1", "项目群2"]
```

#### 5. 安装 Python 依赖

```powershell
pip install -r requirements.txt
```

#### 6. 初始化 wx-cli

**以管理员身份运行 PowerShell**（确保微信已登录）：

```powershell
.\wx-cli.exe init
```

成功后会生成 `all_keys.json`（这是你微信数据库的密钥，不要泄露）。

#### 7. 测试运行

```powershell
python wechat_daily_report.py
```

首次运行会抓取今日消息 → 调用 DeepSeek API 摘要 → 生成 HTML 日报。

日报文件在 `reports/` 目录下，双击 `.html` 文件即可查看。

#### 8. 注册计划任务（可选）

**以管理员身份运行 PowerShell**：

```powershell
.\register_task.ps1
```

之后每天 22:00 自动生成日报。

### 方式二：一键安装

以管理员身份双击 `setup.bat`，它会自动完成 2-8 步。

---

## 🔧 常见问题

### wx-cli 初始化失败？

```
可能的原因：
1. 微信版本不对 → 确认是 4.1.1.19
2. 微信未登录 → 先扫码登录微信
3. 未以管理员身份运行 → 右键 PowerShell → 以管理员身份运行
4. 杀毒软件拦截 → 暂时关闭或添加白名单

验证方法：
.\wx-cli.exe sessions
如果列出会话列表，说明初始化成功。
```

### API 调用失败？

```
1. 确认 .env 中的 API Key 填写正确
2. 确认 API 账号有余额
3. 如果在国内，可能需要代理（.env 中配置 HTTP_PROXY）
```

### 日报生成出来了但内容为空？

```
可能的原因：
1. 群名不对（包括 emoji 和特殊字符必须完全一致）
2. 微信群今天没有新消息
3. 微信版本不对导致 wx-cli 读取不到消息
```

### 如何添加多个群？

`config.json` 的 `groups` 字段支持数组：

```json
"groups": ["群A", "群B", "群C"]
```

每个群会生成独立的日报文件。

### 日报文件在哪？

- 项目目录：`reports/YYYY-MM-DD_群名.html`
- 双击即可用浏览器打开

---

## 📁 项目结构

```
wechat-daily-report/
├── wechat_daily_report.py     # 主脚本
├── config.json                 # 你的配置（不上传 Git）
├── config.example.json         # 配置模板
├── .env                        # API Key（不上传 Git）
├── .env.example                # API Key 模板
├── CLAUDE.md                   # 项目规则（给 AI 阅读）
├── wx-cli.exe                  # 微信消息提取工具
├── setup.bat                   # 一键安装脚本
├── register_task.ps1           # 计划任务注册脚本
├── requirements.txt            # Python 依赖
├── .gitignore                  # Git 忽略规则
├── reports/                    # 日报输出目录（不上传 Git）
└── README.md                   # 本文件
```

---

## 🤝 如何贡献

发现 bug 或有改进建议？提 Issue 或直接 PR。

---

## ⚠️ 免责声明

- 本工具仅供学习交流使用
- wx-cli 是开源工具，本项目仅集成其二进制文件
- 请遵守微信用户协议，不要用于非法用途
- 聊天记录仅在本地处理，摘要通过 API 发送时已脱敏

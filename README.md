# ✦ 星穹瞬行 · StarRail FlashCUA

[![License: MITNC (No Claude)](https://img.shields.io/badge/License-MITNC%20(No%20Claude)-gold.svg)](LICENSE)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-blue.svg)](#快速安装与上手)
[![HSR: v4.8 Ready](https://img.shields.io/badge/Honkai%3A%20Star%20Rail-v4.8%20Ready-purple.svg)](#核心特性源自-flashcua--skydive)

参考 CMU L3 Lab 开源项目 **[FlashCUA](https://github.com/Pranjal2041/FlashCUA)** 与 **OpenAI Skydive** 的实时视觉桌面操控架构，为 Windows 平台打造的《崩坏：星穹铁道》全自动 AI 操作软件（带完整图形界面 UI + 一键安装向导 `Setup.exe`）。

> 本软件为纯视觉 GUI 计算机操作代理（Computer-Use Agent）：只通过截屏读取画面并模拟标准鼠标/键盘输入，**不读取游戏内存、不注入 DLL、不修改游戏文件**。请遵守游戏用户协议并妥善保护账号安全。

---

## 核心特性（源自 FlashCUA & Skydive）

0. **双引擎模式：内置《云·星穹铁道》后台隔离浏览器（强烈推荐！完全不占本机） + 本地 PC 客户端模式**
   - **🌐 内置云游戏浏览器模式 (`browser_cloud`, 默认)**：
     - 内置 Playwright + Edge/Chrome 独立持久化浏览器实例（自动复用本机 Edge/Chrome 的 H.264/WebRTC 硬件解码，登录态保存在 `browser_profile/`），直连官方 **《云·星穹铁道》网页版 (`https://sr.mihoyo.com/cloud/`)**。
     - **完全不占用本机鼠标、键盘和前台屏幕**：所有截图均通过 Chromium CDP `Page.captureScreenshot` 抓取，所有鼠标点击/拖拽/3D 视角旋转/按键均通过 CDP 虚拟注入浏览器页面！
     - 支持一键 **「🫥 切到后台挂机」**（使用 off-screen + `--disable-features=CalculateNativeWinOcclusion` 保持 60FPS 云游戏渲染不断流，且静音不打扰，无需管理员权限），你在本机正常写代码、看视频、打其他游戏，AI 在后台默默清完星铁日常/周常/剧情/活动！
     - 支持在软件内的 **「🌐 内置云游戏浏览器」** 标签页实时观看后台画面，并支持在预览画布上直接点控或一键弹出前台窗口完成首次米哈游登录。
   - **🖥 本地 PC 客户端模式 (`desktop_native`)**：
     - 同样保留完整的本地 `StarRail.exe` 操控支持（Win32 硬件扫描码 `SendInput` + `mss` + 桌面透明覆盖层）。

1. **FlashCUA 极简实时交互语言 (RIL) + SSE 流式提前截断**
   - 摒弃冗长 JSON Tool Call，采用 FlashCUA 标志性的 `«click!640,360»`、`«key!f4»`、`«noop!»` 极简指令格式，大幅降低首字延迟（TTFT）与输出 Token 消耗。
   - 针对星铁 3D 探索新增游戏专用 RIL 扩展：`«hold!shift,w,1200»`（限时疾跑防卡键）、`«turn!220,0»`（相对鼠标视角旋转）、`«wait!4500»`（自动战斗静默省 Token）、`«ask!"问题"»`（遇到异常或重要分支暂停请示玩家）。
2. **规定三行输出格式 + 边压缩边摘要的滚动长记忆（解决长上下文遗忘与膨胀）**
   - 强制模型按 `【状态】/【计划】/【动作】«...»` 规定三行输出，软件精确解析 `«...»` 并立刻转化为键鼠/CDP 操作，遇到 `»` 立即提前截断流式输出。
   - 最新截图保持 `1280×720` 高清识别，近期历史帧压缩为 `448×256` 缩略图，更早帧折叠为 `This screenshot has been collapsed.`。
   - **边压缩边摘要 (`RollingMemoryCompactor`)**：当历史轮次超过窗口上限时，按批移出旧轮次，先零延迟写入结构化进度记录，同时在后台异步线程用低开销文本模型把旧摘要与新移出步骤合并成 4 行记忆卡片（已完成 / 当前进度 / 玩家叮嘱 / 避坑记录）注入系统上下文——**跑 100 步以上也不膨胀、不失忆、不阻塞实时操控！**
3. **Skydive 风格悬浮胶囊 + 透明点击穿透覆盖层**
   - 悬浮胶囊与透明覆盖层均开启 Windows `WDA_EXCLUDEFROMCAPTURE`：**玩家肉眼清晰可见，AI 截屏完全隐身**（还原 FlashCUA macOS 面板体验）。
   - 支持**中途随时打断与插话指挥**（如输入「别打这只怪绕过去」「先领邮箱」），下一帧立即生效。
   - 覆盖层实时绘制 AI 虚拟光标、点击波纹、快捷键徽章，以及 FlashCUA 标注指令（`point!`、`mark!`、`arrow!`、`note!`）。
4. **全套可编辑《崩坏：星穹铁道》提示词工坊（适配截止 4.8 版本「来自胶卷的旅客」）**
   - **日常**：日常一条龙（委托 + 清开拓力 + 每日实训 500 活跃度 + 邮件 + 无名勋礼）、单项委托、单项清体力、单项实训领奖。
   - **周常 / 常驻**：周常一条龙、**货币战争（常驻自走棋：攻略码高亮拿牌、前期稳血吃利息、阿格莱雅1雅1鞋/贝城造物引擎、合装与领奖）**、差分宇宙 / 模拟宇宙周积分自动演算、历战余响 3/3 周本。
   - **深渊（逐光捡金四大高难）**：忘却之庭（混沌回忆）、虚构叙事、末日幻影、**异相仲裁（先多队攻克前置「骑士」关削弱「王棋」首领）**——支持快速通关跳层、弱点配队、自动战斗与一键领星琼/干涉密钥。
   - **过任务（截止 4.8 全流程）**：开拓任务 / 开拓续闻 / 同行任务 / 冒险任务——支持 **3.4+ 官方剧情跳过与梗概**、**4.6 优化版终末视界提前体验**、跨星域星轨航图传送、3D 跑图避障与剧情战。
   - **活动**：`F1` 旅情事记限时活动（签到领专票、双倍掉落、试炼与主活动推进）。
   - **自由模式**：Skydive 自由实时语音/文字代劳模式。
   - 内置**五大账号资产安全红线**（严禁抽卡 `F3`、严禁花星琼/古老梦华、严禁未授权吃燃料、严禁分解五星遗器光锥、异常立即 `ask!` 暂停）。
5. **Windows DirectX/Unity 底层驱动与多重安全保护**
   - 使用 Win32 `SendInput` 硬件扫描码（`KEYEVENTF_SCANCODE`），确保星铁稳定响应按键与 3D 视角转向。
   - 全局急停热键 **`F12`** 或 **`Ctrl+Shift+X`**，以及「手动抢鼠标自动暂停」保护。
   - 内置**「干跑演练模式」**：仅在覆盖层高亮 AI 准备点的位置而不发真实键鼠，安全验证提示词效果。

---

## 快速安装与上手

### 方式一：直接安装 Windows Setup 安装包（推荐，开箱即用带完整 UI）
1. 前往本仓库 **[Releases](https://github.com/1232RvE/starrail-autoplay/releases)** 页面下载 **`StarRailFlashCUA_Setup.exe`**。
2. 双击运行安装向导，阅读并同意 **MITNC (No Claude)** 协议，选择安装路径并勾选「创建桌面快捷方式」。
3. 点击桌面图标 **「星穹瞬行 StarRail FlashCUA」** 即可启动图形界面（配置、提示词与内置浏览器登录态自动保存在 `%LOCALAPPDATA%\StarRailFlashCUA`，重装或升级不会丢失）。
   - 使用 **🌐 内置云游戏浏览器模式**（默认）无需管理员权限，自动调用系统自带 Edge/Chrome 后台零弹窗运行《云·星穹铁道》。
   - 如需操控本地 PC 客户端 `StarRail.exe`，右键快捷方式选择 **「以管理员身份运行」**，或在软件内点击「以管理员身份重启」。

### 方式二：从源码运行 / 自行打包 Setup 安装包
```powershell
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# 2. 启动图形界面
.\.venv\Scripts\python.exe main.py

# 3. 如需自行打包 EXE 与 Windows Setup 安装程序（需本机已安装 Inno Setup 6）
.\.venv\Scripts\pip.exe install pyinstaller
.\.venv\Scripts\python.exe scripts\build_setup.py
# 生成文件：release\StarRailFlashCUA_Setup.exe
```

### 配置视觉大模型 (VLM)
打开 **「⚙ AI 与引擎配置」** 标签页：
- 选择服务商预设：**DeepSeek 官方 (`deepseek-flash` 原生视觉极速 · 推荐)** / **通义千问 Qwen-VL (DashScope)** / **硅基流动** / **OpenAI 兼容 & New-API 中转站** / **OpenRouter** / **Google Gemini** / **本地 vLLM / Ollama**。
- 填入你自己的 `API Key`（仅保存在本机，永不上传；本地部署可留空）并点击 **「🔌 测试 AI 连接」**。
- **坐标模式建议**：
  - DeepSeek / Qwen-VL / GPT-4o / 本地 FlashCUA：选择 `1280×720 像素坐标`
  - Gemini 2.5 Flash / Pro：选择 `0..999 归一化网格`

### 启动自动化任务
- **内置云游戏模式（默认）**：切到 **「🌐 内置云游戏浏览器」** 点击「启动内置云游戏浏览器」，在应用内画布登录《云·星穹铁道》并进入游戏，然后回 **「🚀 任务中心」** 点击任意任务卡片 **「▶ 立即运行」** 或启动 **「一键自动进游 + 一条龙队列」**。
- **本地客户端模式**：打开《崩坏：星穹铁道》并切到 16:9 窗口化/无边框（如 `1920×1080` 或 `1280×720`），在「⚙ AI 与引擎配置」切换为「本地 PC 客户端模式」。
- 也可以随时在屏幕顶部的 **Skydive 悬浮胶囊** 中直接输入一句自然语言并按回车指挥 AI。

---

## 快捷键

| 快捷键 | 作用 |
| --- | --- |
| `F12` | 全局急停（立即中止 AI 并释放所有按键） |
| `Ctrl + Shift + X` | 备用全局急停热键 |
| 拖动鼠标 > 140px | 自动触发「人工接管暂停」（本地客户端模式，可在设置中开关） |

---

## 开源协议 · License

本项目采用 **[MITNC (No Claude) License](LICENSE)** 发布：
- **允许非商业用途**：个人学习、研究、修改与非商业分发均可免费使用（需保留版权与本协议声明）。
- **禁止商业用途 (NC)**：未经版权方书面许可，禁止用于任何商业用途、收费代肝/托管/SaaS 服务、打包进商业产品或任何形式盈利。
- **禁止用于 Claude (No CLAUDE)**：禁止将本项目源码、提示词、二进制文件或衍生作品用于 Anthropic Claude 模型、Claude Code、Claude API 或任何 Claude/Anthropic 产品的调用、训练、微调、评测或再分发。

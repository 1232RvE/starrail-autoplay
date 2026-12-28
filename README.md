# 星穹瞬行 · StarRail AutoPlay

[![License: MITNC (No Claude)](https://img.shields.io/badge/License-MITNC%20(No%20Claude)-gold.svg)](LICENSE)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-blue.svg)](#安装与使用)
[![HSR: v4.8](https://img.shields.io/badge/Honkai%3A%20Star%20Rail-v4.8-purple.svg)](#主要功能)

参考 [FlashCUA](https://github.com/Pranjal2041/FlashCUA) 实时视觉操作思路编写的 Windows《崩坏：星穹铁道》自动操作工具，提供图形界面与独立安装程序（`Setup.exe`）。

> 本工具仅通过截屏识别画面并模拟标准鼠标/键盘输入，**不读内存、不注入 DLL、不修改游戏文件**。请自行留意账号安全并遵守游戏协议。

---

## 主要功能

- **内置云游戏浏览器模式（默认，不占本机键鼠）**
  - 内置独立浏览器运行官方《云·星穹铁道》网页版（`https://sr.mihoyo.com/cloud/`），复用本机 Edge/Chrome 的硬件解码，登录态本地保存。
  - 通过 CDP 截屏并注入鼠标/键盘事件，不在前台弹窗，也不抢占本机鼠标、键盘和桌面；可在软件内的「云游戏」标签页直接查看画面、登录和手动点控。
- **本地 PC 客户端模式**
  - 支持锁定本机 `StarRail.exe` 窗口，使用 Win32 硬件扫描码（`SendInput`）操作并支持透明点击穿透标注层。
- **紧凑指令流 + 历史压缩摘要**
  - 要求模型按 `【状态】/【计划】/【动作】«...»` 三行格式输出，流式解析到 `»` 立即截断执行，减少等待时间与 Token 消耗。
  - 最新截图保持 `1280×720`，近期历史降采样为 `448×256`，较早轮次折叠并由后台线程自动压缩成摘要卡片，长时间运行不失忆、不膨胀。
- **悬浮控制条**
  - 顶部悬浮条开启 `WDA_EXCLUDEFROMCAPTURE`，人眼可见但 AI 截屏不可见，运行中随时输入文字插话调整方向。
- **崩铁内置任务提示词（适配至 4.8 版本）**
  - **自动进游**：处理云游大厅、排队队列、协议弹窗、3 步引导气泡、点击进入和月卡弹窗。
  - **日常**：日常一条龙、委托派遣、清开拓力、每日实训领奖 / 邮箱 / 无名勋礼。
  - **周常与深渊**：周常一条龙、货币战争（自走棋运营/攻略码拿牌/合装领奖）、差分宇宙 / 模拟宇宙周积分、历战余响、逐光捡金四大深渊（忘却之庭、虚构叙事、末日幻影、异相仲裁）。
  - **任务与活动**：开拓 / 续闻 / 同行 / 冒险过任务（含剧情跳过、终末视界提前体验、跨星域传送）、快速过对话、旅情事记限时活动，以及自由指令模式。
  - 所有提示词均可在软件「提示词」页查看、修改和新建。
- **安全限制**
  - 内置资产红线（不碰跃迁抽卡 `F3`、不花星琼/梦华、未经允许不用燃料、不分解五星装备），支持 `F12` / `Ctrl+Shift+X` 全局急停与试运行预览模式。

---

## 安装与使用

### 方式一：安装 Windows Setup 安装包（推荐）
1. 在 [Releases](https://github.com/1232RvE/starrail-autoplay/releases) 页面下载 `StarRailFlashCUA_Setup.exe`。
2. 双击运行安装向导，同意 MITNC (No Claude) 协议后完成安装。
3. 从桌面快捷方式启动程序。安装版的用户配置、自定义提示词与云游戏登录态保存在 `%LOCALAPPDATA%\StarRailFlashCUA`，升级重装不会丢失。
   - **云游戏模式（默认）**无需管理员权限。
   - **本地 PC 客户端模式**需要右键以管理员身份运行（或在界面顶部点击「以管理员重启」）。

### 方式二：从源码运行 / 自行构建安装包
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe main.py

# 构建 EXE 与 Windows Setup 安装包（需安装 Inno Setup 6）
.\.venv\Scripts\pip.exe install pyinstaller
.\.venv\Scripts\python.exe scripts\build_setup.py
# 输出：release\StarRailFlashCUA_Setup.exe
```

### 基本配置
1. 打开 **「设置」** 标签页，选择模型预设（DeepSeek 官方、阿里云 DashScope Qwen-VL、硅基流动、OpenRouter、OpenAI、Gemini 或本地 vLLM / Ollama），填入你自己的 API Key 并点击「测试连接」。
2. 若使用云游戏模式，在 **「云游戏」** 标签页点「启动云游戏」，在画面中登录米哈游账号；若使用本地客户端，请将游戏设为 16:9 窗口化或无边框模式并在顶部切换为「本地客户端」。
3. 切回 **「任务」** 标签页设置副本等参数，点击「运行」或排好队列后点击「运行队列」。

---

## 快捷键

| 快捷键 | 作用 |
| --- | --- |
| `F12` | 全局停止，释放全部按键 |
| `Ctrl + Shift + X` | 备用停止快捷键 |
| 手动大幅移动鼠标 (> 140px) | 本地客户端模式下自动暂停（可在设置中关闭） |

---

## 开源协议 · License

本项目采用 **[MITNC (MIT No Claude) License](LICENSE)** 发布：
- **允许商用与自由使用**：遵循标准 MIT 条款，允许个人及商业用途的免费使用、修改、分发与再许可（需保留版权与本协议声明）。
- **禁止用于 Claude (No CLAUDE)**：唯一额外限制——禁止将本项目源码、提示词、文档、编译产物或衍生作品用于 Anthropic Claude 模型、Claude Code、Claude API 或任何 Claude / Anthropic AI 产品与服务（包括调用、训练、微调、评测或维护分发）。

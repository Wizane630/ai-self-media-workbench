# 稿间 · AI 自媒体工作台 (AI Self-Media Workbench)

面向抖音、小红书创作者的本地桌面工作台（FastAPI + SQLite + Playwright + React + faster-whisper）。从对标监控、爆款识别、全网实时热榜与 AI 自由选题、音视频转写拆解，到「去 AI 味」口播成稿与账号整体复盘，全部运行在你自己的电脑上。

> **隐私与零密钥安全声明**  
> 本开源仓库**不包含任何 API Key、Token、Cookie、本地数据库或账号数据**。  
> 你在界面「设置」中填写的大模型 API Key、云端 ASR Key 与平台会话都只保存在你本机的 `%LOCALAPPDATA%\Gaojian` 目录，并通过 Windows DPAPI 加密存储，不会随源码上传。

## 核心功能

1. **内容雷达 & 「今天值得做」**
   - 同步跟踪「我的账号」与「对标账号」（支持主页直链、`/user/self` 及短链自动解析），自动按账号同类型点赞中位数计算**爆款倍数**并标红突出。
   - **免 Key 全网实时热榜 + AI 自由选题**：并发抓取抖音热榜、B站热搜、百度热搜、头条热榜、掘金热榜、IT之家等免费实时数据源（无需配置热榜 Key），结合你近期爆款规律、`关于我` 人设素材与复盘结论，自由发散可直接开拍的新选题（含前 3 秒钩子、切入角度、结合依据），支持一键带入写稿。
2. **我的账号 & 整体复盘**
   - 零 Token 硬指标体检：红黑榜 Top 5 / Bottom 5、爆款率、点赞中位数、视频时长分布、北京时间发布时段分布。
   - AI 整体复盘：自动聚类话题支柱爆款矩阵（`主攻爆款 / 稳定基本盘 / 谨慎少发`）、提炼专属爆款公式、避坑清单与下阶段选题建议，支持导出 Markdown 复盘报告。
3. **双引擎音视频转写 & 结构拆解**
   - 视频逐字稿与图文文案严格分离，支持一键提取视频音频并转写：
     - **本地引擎**：`faster-whisper`（自动识别 CUDA / CPU，支持中文标点提示）。
     - **云端引擎**：兼容 OpenAI `/audio/transcriptions` 接口（如硅基流动 `SenseVoiceSmall` 等）。
   - 生成带时间轴的结构拆解报告（钩子 / 承诺 / 论点 / 案例 / 跑题 / 收束 / 引导），支持导出 `.srt` 字幕与 `.md` 报告，并可将高价值片段一键收藏进素材库。
4. **「先聊再写」与去 AI 味口播工作台**
   - 支持 AI 先提问定创作意图、整段连续口播文本编辑（实时字数与口播时长估算）、自动/手动 **去 AI 味（Humanizer）**、8-gram 原创度查重、`【待补】`问答自动沉淀进「关于我」素材库、版本撤销与多格式导出。
5. **第三方模型中转站兼容**
   - 模型配置支持任意 OpenAI Chat Completions 兼容接口（DeepSeek、硅基流动、OneAPI / NewAPI 等第三方中转站），自动规范化请求路径、清理 `<think>` 推理标签，并在不支持 `response_format` 时自动降级重试，提供一键连接测试与延迟反馈。

## 快速开始（Windows 源码运行）

### 环境要求
- Windows 10 / 11
- Python 3.12+
- Node.js 18+
- Microsoft Edge（系统自带即可）

### 启动步骤
1. 克隆仓库并进入目录：
   ```powershell
   git clone https://github.com/Wizane630/ai-self-media-workbench.git
   cd ai-self-media-workbench
   ```
2. 直接双击 `start.cmd`（首次运行会自动安装 Python/Node 依赖并构建前端），浏览器将打开 `http://127.0.0.1:8765/`。
   - 若想先体验界面，可运行：`start.cmd --demo`
3. 在左下角 **「设置」** 中填入你自己的模型 API 地址、API Key 和模型名，测试连接后即可开始使用。

## 备份、打包与测试

- **数据目录与备份**：运行数据默认保存在 `%LOCALAPPDATA%\Gaojian`。可在「设置 → 数据与高级」中打包备份（或拖放 ZIP 到 `restore.cmd` 恢复），模型 Key 与本机登录态不会打入代码仓库。
- **构建前端与打包安装版**：
  ```powershell
  npm.cmd ci
  npm.cmd run build
  ```
  如需生成 Windows x64 独立安装包，可安装 PyInstaller 后运行 `packaging/build.ps1`。
- **运行自动化测试**：
  ```powershell
  .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
  ```

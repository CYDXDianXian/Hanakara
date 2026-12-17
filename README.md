# Hanakara

面向日语歌曲的 Windows 桌面卡拉 OK 工作台：导入歌词和视频，完成注音、自动打轴、逐音校对、模板渲染和视频导出。工程、音频和设置都保存在本机，不上传服务器。

> 当前版本：**v0.0.4**<br>
> 平台：Windows 10 / 11 x64<br>
> 许可证：MIT（第三方组件另有许可，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）

![Hanakara 编辑时轴界面](docs/screenshots/align.png)

## 功能

| 步骤 | 能力 |
|---|---|
| ① 导入歌词 | 本地 / 在线切换内嵌搜词（`chenmozhijin/LDDC` 内核 + 内置 QQ / 网易云 / 酷狗 / LRCLIB，支持逐字 YRC / 增强 LRC 并自动回填原词、翻译与逐字轴）、单语 / 双语、多页歌词、LRC 时间戳、繁简转换 |
| ② 注音 | 内置 JMdict 轻量词表；可下载完整词表；可选 OpenAI 兼容接口在线注音；逐行校验与本地回退；预渲染审查（靠左 / 居中 / 靠右对齐） |
| ③ 自动打轴 | MiliKara / FA-Kara 双引擎；LRC 软锚点；人声分离或导入现成人声；问题音节预览 |
| ④ 编辑时轴 | 波形 / 频谱、指数 ±30 dB 垂直缩放（`0.03×–32×`）、逐音 `\k` 接入在线逐字轴、轨道样式绑定字体预览、试听、拖动与快捷键；Aegisub 式播放控制与工具栏偏好记忆 |
| ⑤ 应用模板 | Aegisub Karaoke Templater 双层模板、歌词样式组与歌词页解耦绑定、Intro 倒计时、歌手演唱追踪、实时渲染预览 |
| ⑥ 压制导出 | NVENC / AMD AMF / CPU 三引擎 + ffmpeg 烧字幕，支持 AV1 / HEVC / H.264 与自定义音轨，一次输出「原唱 / 伴奏」两个 mkv，支持标签快捷命名 |

全局设置（标题栏「设置」）：常规与硬件、歌词样式组与歌词页绑定、功能性样式、模板默认参数、压制与标签、歌词搜索、样式库管理；歌手管理（搜索、别名、取色、手动导入与合并）、样式库分类与 GPU 选择都在这里统一管理。

界面视觉参考 Xiaomi HyperOS / Miuix：浅灰底、白色大圆角卡片、手绘线性图标与自绘控件。

## 更新日志

v0.0.4（2026-12-17）：图片一图流与自动填充曲目、歌词样式组与歌词页解耦、样式组可视化预览、歌手演唱追踪与歌手管理/手动导入、模板页三标签、②③⑤对齐切换、视频双击放大、压制参数与音轨选项扩展。完整记录见 [CHANGELOG.md](CHANGELOG.md)。

v0.0.3（2026-12-14）：内嵌 LDDC/多源在线搜词与逐字工作流、Aegisub 平移时轴（Shift Times）、演唱者显示卡与音乐播放器模式、`furigana_offset` 联动、默认保留此音轨、视频预览去黑边与即点即播、Miuix `15px` 圆角统一与模式切换零位移。完整记录见 [CHANGELOG.md](CHANGELOG.md)。

v0.0.2（2026-12-13）：全局设置中心、AMD AMF / CPU 编码、多页轨道样式绑定、演唱者库、样式库分类、Miuix 弹窗统一、注音预渲染对齐等。

## 环境要求

### 运行源码

- Windows 10 / 11 x64
- Python **3.11**（开发与打包验证使用 3.11.7）
- [FFmpeg](https://www.gyan.dev/ffmpeg/builds/) 在 `PATH` 中（`ffmpeg -version` 可用）

### 可选 / 外部工具

| 功能 | 需要 | 是否随仓库 |
|---|---|---|
| ① 在线歌词搜索（可选强化） | [chenmozhijin/LDDC](https://github.com/chenmozhijin/LDDC)（可在设置指定本地目录；未安装时自动启用内置 QQ / 网易云 / 酷狗 / LRCLIB 多源检索） | 否 |
| ③ 自动打轴（MiliKara）、人声分离 | [MiliKara v1.3+ 便携包](https://github.com/BilyHurington/MiliKara) | 否 |
| ③ 自动打轴（FA-Kara） | 外部 Python 3.10+，安装 torch / torchaudio / janome / nltk / pyphen / pykakasi / pypinyin / librosa | 源码已内置，依赖需自行安装 |
| ⑤ 应用模板 | [aegisub-cli](https://github.com/Myaamori/aegisub-cli) + 已内置的 automation 脚本 | aegisub-cli 否；automation 是 |
| ⑥ 压制导出 | [NVEncC](https://github.com/rigaya/NVEnc) + NVIDIA GPU（推荐） | 否 |
| 网络视频下载 | [yt-dlp](https://github.com/yt-dlp/yt-dlp) | 否 |

放置路径和下载说明见 **[tools/README.md](tools/README.md)**。没有外部工具时，其余步骤仍可使用。

## 快速开始

```powershell
git clone <repository-url> Hanakara
cd Hanakara

py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -r requirements.txt

python main.py
```

如果 PowerShell 禁止执行激活脚本，可在当前窗口临时放开：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
```

## 打包

```powershell
pip install -r requirements-build.txt

# 目录版（启动快，推荐）
.\build.ps1
dist\Hanakara\Hanakara.exe

# 单文件版（启动慢 3–8 秒）
.\build.ps1 -OneFile
```

打包后自检（不弹窗，返回 0 表示运行时与内部资源完整）：

```powershell
dist\Hanakara\Hanakara.exe --self-test
```

## 数据与隐私

- 默认数据目录：`%LOCALAPPDATA%\Hanakara`
- 便携模式：在程序目录放 `portable.flag`，数据写入程序目录下的 `data\`
- 也可用环境变量 `KARA_DATA` 指定数据目录
- 工程、歌词、视频、样式库和设置都只保存在本机
- 在线注音需要用户自行填写 OpenAI 兼容接口的 Base URL、模型和 API Key；**API Key 以明文保存在本机 `settings.json` 中**
- 仓库不包含任何用户工程、设置或 API Key

## 仓库结构

```text
Hanakara/
├─ main.py                 # 入口
├─ core/                   # 业务层：歌词、注音、对齐、分离、渲染、数据
├─ ui/                     # PySide6 界面与自绘控件
├─ tools/
│  ├─ fa_kara/             # 内置 FA-Kara 源码（MIT）
│  ├─ automation/          # Aegisub automation 脚本（BSD 等）
│  ├─ separate_stems.py    # MiliKara 分离 helper
│  ├─ README.md            # 外部工具下载与放置说明
│  └─ （NVEncC / aegisub-cli 需自行下载，不入库）
├─ resources/              # 图标、示例歌词、K1/K2 模板、JMdict 轻量词表
├─ opencc/                 # OpenCC 纯 Python 实现与词典
├─ docs/                   # 截图、完整使用说明
├─ CHANGELOG.md            # 版本更新日志
├─ Hanakara.spec           # PyInstaller 规格
├─ build.ps1 / build.cmd   # 打包脚本
├─ requirements.txt
└─ requirements-build.txt
```

完整功能说明、快捷键和开发记录见 [docs/使用说明.md](docs/使用说明.md)。

## 已知限制

- 仅支持 Windows；exe 未做代码签名，首次运行可能触发 SmartScreen。
- MiliKara 的对齐模型和 MMS_FA 模型均为**非商业**许可，使用前请确认用途。
- FA-Kara 引擎需要 ② 注音完整，否则会拒绝运行。
- ⑤ / ⑥ 依赖外部工具，缺失时页面会显示未就绪。
- 当前版本为 v0.0.4，接口和工程格式仍可能变化。

## 第三方与许可

Hanakara 自身代码以 [MIT License](LICENSE) 发布。仓库内还包含 FA-Kara、Aegisub automation、OpenCC、JMdict 数据等第三方组件，各自遵循原许可；详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

本项目与 MiliKara、FA-Kara、Aegisub、rigaya/NVEnc、OpenCC 等上游项目无隶属关系。

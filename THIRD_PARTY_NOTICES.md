# 第三方组件与许可说明

Hanakara 自身的源代码以 **MIT License** 发布（见 [LICENSE](LICENSE)）。
本文件列出随仓库分发的第三方代码、数据及其许可；这些组件**不适用**仓库根目录的 MIT 许可。

## 随本仓库分发

### FA-Kara（`tools/fa_kara/`）

- 来源：[moriwx/FA-Kara](https://github.com/moriwx/FA-Kara)
- 许可：MIT License，Copyright (c) 2025 moriwx
- 许可原文：[`tools/fa_kara/LICENSE`](tools/fa_kara/LICENSE)
- 说明：Hanakara 只内置其源码并通过 `tools/fa_kara/fa_kara_runner.py` 调用；使用的外部 Python 依赖（torch、torchaudio、janome、nltk、pyphen、pykakasi、pypinyin、librosa 等）不随仓库分发。

### Aegisub automation 脚本（`tools/automation/`）

- 来源：[Aegisub](https://github.com/Aegisub/Aegisub) 3.2.2 安装目录的 `automation/` 文件夹，以及 Aegisub 社区脚本
- 许可：主要为 BSD 3-Clause；每个脚本文件头保留原版权声明
- 其中：
  - `include/json/` 来自 [lua-json](https://github.com/harningt/luajson)，MIT License，Copyright (c) 2008 Thomas Harning Jr.
  - `include/luajit-request/` 来自 [luajit-request](https://github.com/LPGhatguy/luajit-request)，zlib-style License，Copyright (c) 2014–2016 Lucien Greathouse
  - `include/moonscript.lua` 来自 [MoonScript](https://github.com/leafo/moonscript)，MIT License
  - `autoload/演唱者卡上色.lua`、`autoload/karaoke-helper.lua` 等保留各自作者声明
- 各文件头部的版权与许可声明为最终依据。

### OpenCC / opencc-python（`opencc/`）

- 来源：[BYVoid/OpenCC](https://github.com/BYVoid/OpenCC)、[yichen0831/opencc-python](https://github.com/yichen0831/opencc-python)
- 许可：Apache License 2.0（全文见 [`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt)）
- 说明：`opencc/` 内含纯 Python 实现和 OpenCC 词典；`opencc/NOTICE.txt`、`opencc/README.md` 随目录保留。

### JMdict 轻量词典（`resources/dict_light.json.gz`）

- 来源：电子词典研究开发组（EDRDG）的 [JMdict](https://www.edrdg.org/jmdict/j_jmdict.html)
- 许可：CC BY-SA 4.0
- 详细声明：[`resources/JMDICT_NOTICE.txt`](resources/JMDICT_NOTICE.txt)
- 内置轻量词典是该数据的衍生作品，同样以 CC BY-SA 4.0 提供。

### Miuix 视觉参考

- 界面视觉规则参考 [Miuix 组件文档](https://compose-miuix-ui.github.io/miuix/zh_CN/components/index)（Apache-2.0）。
- 本仓库仅用 Qt 重绘视觉规则，不包含 Miuix 运行时代码或图片资源。

## 不随本仓库分发、需自行获取

以下工具因体积或许可原因未提交到仓库；放置方法见 [tools/README.md](tools/README.md)。

### MiliKara

- 来源：[BilyHurington/MiliKara](https://github.com/BilyHurington/MiliKara)
- 代码许可：MIT
- 对齐模型：CC-BY-NC-SA-4.0（仅非商业使用，具体以 MiliKara 发布包内说明为准）
- 用途：③ 自动打轴（MiliKara 引擎）、人声分离

### NVEncC（`tools/NVEncC/`）

- 来源：[rigaya/NVEnc](https://github.com/rigaya/NVEnc)
- 许可：MIT；发布包内的 `NVEnc_license.txt` 还包含 ffmpeg/libass/NVIDIA SDK 等第三方声明
- 用途：⑥ 视频硬件编码

### aegisub-cli（`tools/aegisub-cli.exe`）

- 来源：[Myaamori/aegisub-cli](https://github.com/Myaamori/aegisub-cli)
- 许可：GPLv2（作为独立程序调用，不链接进 Hanakara 主程序）
- 用途：⑤ 无头运行 Aegisub 的 Karaoke Templater / Lua 自动化脚本

### FFmpeg

- 来源：用户自行安装的 ffmpeg（例如 [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) 或 [BtbN](https://github.com/BtbN/FFmpeg-Builds) 构建）
- 许可：依构建而定（GPL / LGPL）；本仓库不分发 ffmpeg
- 用途：抽音频、波形、预览、字幕烧录与封装

### yt-dlp（可选）

- 来源：[yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)
- 许可：Unlicense
- 用途：新建项目时从网络视频链接下载素材；不安装也可使用本地视频

### MMS_FA 模型（FA-Kara 使用）

- 来源：Meta MMS / `NextFire/mms-300m-ForcedAligner-karaoke-ja-Latn`
- 许可：CC-BY-NC 4.0（仅非商业使用）
- 说明：FA-Kara 首次运行时由用户环境自行下载，不随仓库分发。

## Python 依赖

- PySide6：LGPL-3.0（动态链接）/ 商业许可
- NumPy：BSD-3-Clause
- opencc-python-reimplemented：Apache-2.0

完整依赖见 [`requirements.txt`](requirements.txt) 和 [`requirements-build.txt`](requirements-build.txt)。

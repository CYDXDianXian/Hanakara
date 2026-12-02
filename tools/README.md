# 外部工具放置说明

Hanakara 的 ⑤ 应用模板和 ⑥ 压制导出依赖几个外部程序。**这些程序不随本仓库分发**（体积大、许可独立），请按需下载后放到下表的路径。

```
tools/
├─ fa_kara/           # 已包含：FA-Kara 源码（MIT）
├─ automation/        # 已包含：Aegisub 自动化脚本（BSD 等，见文件头）
├─ separate_stems.py  # 已包含：调用 MiliKara 内置分离模型的 helper
├─ aegisub-cli.exe    # 需下载：Aegisub 命令行（GPLv2）
├─ NVEncC/            # 需下载：NVEncC 编码器（MIT）
│  ├─ NVEncC64.exe
│  ├─ *.dll
│  └─ NVEnc_license.txt
└─ yt-dlp.exe         # 可选：网络视频下载
```

## 1. aegisub-cli.exe（⑤ 应用模板）

- 项目：[Myaamori/aegisub-cli](https://github.com/Myaamori/aegisub-cli)
- 在项目的 Releases 页面下载 Windows 构建，将可执行文件重命名为 `aegisub-cli.exe`，放到 `tools/aegisub-cli.exe`。
- 许可：GPLv2；Hanakara 只把它作为独立命令行程序调用。
- 如果没有该文件，⑤ 页会提示找不到 Aegisub，模板生成不可用；其余步骤不受影响。

## 2. NVEncC（⑥ 压制导出）

- 项目：[rigaya/NVEnc](https://github.com/rigaya/NVEnc)
- 下载 `NVEncC_9.38_x64.7z`（或更新版本），解压后把整个 `NVEncC` 文件夹放到 `tools/NVEncC/`，确保存在 `tools/NVEncC/NVEncC64.exe`。
- 许可：MIT；`NVEnc_license.txt` 中还包含 ffmpeg/libass/NVIDIA SDK 等声明。
- 没有 NVIDIA 显卡时，⑥ 的硬件编码不可用；软件编码仍可尝试，但速度会慢很多。

## 3. FFmpeg（必需）

- 下载 Windows 构建（例如 [gyan.dev](https://www.gyan.dev/ffmpeg/builds/)），把 `ffmpeg.exe` 放到 `PATH` 中，确保命令行执行 `ffmpeg -version` 成功。
- 抽音频、波形、预览、字幕烧录和封装都依赖它。

## 4. MiliKara（③ 自动打轴 / 人声分离）

- 项目：[BilyHurington/MiliKara](https://github.com/BilyHurington/MiliKara)
- 下载 MiliKara v1.3+ 的 Windows 便携包，解压到任意目录（建议路径不要有空格）。
- 打开 Hanakara → ③ 自动打轴 → 「打轴引擎」旁的「选择目录」，指向 MiliKara 根目录（里面有 `python\python.exe`、`models\` 的那一层）。
- 它是外部运行时，不随 Hanakara 仓库分发；模型许可为非商业用途，具体见 MiliKara 包内说明。
- 只有 MiliKara 引擎和人声分离需要它；FA-Kara 引擎本身不依赖 MiliKara（但人声分离仍建议用 MiliKara 的 RoFormer）。

## 5. yt-dlp（可选）

- 项目：[yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)
- 把 `yt-dlp.exe` 放到 `tools/yt-dlp.exe`，或放到 `PATH`，或在用户数据目录的 `data/bin/yt-dlp.exe`。
- 只影响“从网络视频链接新建项目”；本地视频不需要。

## 自检

在程序目录运行：

```bat
Hanakara.exe --self-test
```

返回 0 表示 Python/Qt 运行时和内部资源完整；外部工具是否就绪以各页面顶部状态为准。

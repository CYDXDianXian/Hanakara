外部工具（随绿色目录分发，各自遵循自己的许可）
================================================

完整说明、下载地址和放置路径见同目录的 README.md。

要点：
1) aegisub-cli.exe：Aegisub 命令行（GPLv2），不随仓库分发，需自行下载。
2) automation/：Aegisub 3.2.2 的 automation 脚本（BSD 等），已包含。
3) NVEncC/：rigaya NVEncC 编码器（MIT），不随仓库分发，需自行下载。
4) separate_stems.py：调用 MiliKara 运行时内置 audio-separator 的 helper，已包含。
5) FA-Kara（fa_kara/）：内置源码（MIT），外部 Python 依赖需自行安装。

⑤/⑥ 页面会优先使用 exe 同目录 tools/ 下的工具；⑤ 找不到 aegisub-cli
时退回本机安装的 C:\Program Files\Aegisub\automation。

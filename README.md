# 乱码修复工具

源码版本 **1.7.3**。用于检测和修复文件名及文本内容中的常见乱码，支持修复预览、小窗口连续处理、部分名称手动补全、批量选择、日志和撤销。

界面采用浅色 Fluent 风格，默认窗口 1080×760 逻辑像素，支持原生 DPI 高清渲染。应用名称不附带版本号。

主界面右上角的“以小窗口显示”可切换到普通、不置顶的小窗口；200% 显示缩放下约 500×400 实际像素。每次拖入一个文件或文件夹后自动检测，点击一次“确认”执行，再拖入下一项即可连续处理。两个图标按钮分别控制文件内容和文件名，至少开启一项；悬浮查看按钮含义。详细说明与撤销仍在主界面。

## 下载包与运行环境

从 [GitHub Releases 下载 v1.7.1](https://github.com/MicueCN/MessyCode_GarbledText_Restoration/releases/tag/v1.7.1)。本地构建产物位于 `release/1.7.1/`：

- **[安装包](https://github.com/MicueCN/MessyCode_GarbledText_Restoration/releases/download/v1.7.1/MojibakeRepair-Setup-1.7.1-x64.exe)**：按向导安装，更新时沿用原安装目录、快捷方式和用户数据。
- **便携版 ZIP**：完整解压后运行 `乱码修复工具.exe`；同级的 `乱码修复工具-cli.exe` 和 `_internal` 目录应一并保留。
- **源码 ZIP**：用于开发、审阅和重新构建。

安装版和便携版支持 **Windows 10 2004（19041）及以上版本、Windows 11 x64**。包内包含 Python、Tcl/Tk 运行环境，无需预装 Python 或联网下载依赖。

## 使用

选择或拖入一个文件/文件夹，点击“开始检测”，检查“可修复”“部分可恢复”“无法识别”三个分类，再勾选项目并点击“确定修复”。检测和预览不会修改原文件。三张分类卡片可独立切换，隐藏分类不会取消勾选。根据 Word 正文首行推测的文件名列入“部分可恢复”，双击核对后才能加入修复预览。

内容修复会先将原件移入 Windows 回收站，再覆盖原路径。日志及撤销记录位于 `%LOCALAPPDATA%\MojibakeRepair\logs`，卸载时保留；清空回收站中的原件后，内容覆盖将无法撤销。

完整说明：[使用说明](docs/使用说明.md) · [发布说明](docs/发布说明.md)

命令行示例：

```powershell
.\乱码修复工具-cli.exe --version
.\乱码修复工具-cli.exe --path 'D:\资料' --mode full --recursive
```

默认只预览；核对后追加 `--apply` 执行。仅修复文件名时使用 `--mode names`。

## 项目结构

```text
src/                 核心代码
tests/               自动化验证
packaging/           程序与安装包构建配置
docs/                使用及发布文档
release/1.7.1/       对外发布文件
build.ps1            构建入口
requirements-dev.txt 开发依赖
.build/              可清理的构建缓存
test1112/            本地验证样本，不进入发布包
```

## 源码运行与构建

在受支持的 Windows x64 系统上，准备带 Tkinter 的 Python、PowerShell，以及用于生成安装包的 Inno Setup 6。安装开发依赖后构建：

```powershell
python -m pip install -r .\requirements-dev.txt
python .\src\乱码修复工具.py
.\build.ps1 -IsccPath 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
```

构建流程运行自动化测试、打包程序并验证，再输出安装包、便携包和源码包。可删除 `.build/` 后重新构建；运行日志不保存在该目录。
# MessyCode_GarbledText_Restoration

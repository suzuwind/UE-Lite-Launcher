# Lite Launcher (UE 轻量启动器)

一款零第三方运行时依赖、轻量低内存占用的 Windows 本地 Unreal Engine（UE4 / UE5）项目管理与启动器，内置自动扫描与版本适配、多版本共享 DDC 管理、启动前动态内存保护以及游戏窗口鼠标控制。

> **免责与非官方声明**：本项目由 **suzuwind** 维护发布，为个人专有授权的免费辅助启动工具（源码公开供安全性核验，仅作者保留修改权），与 Epic Games 官方无任何隶属、授权或背书关系；`Unreal Engine`、`UE` 为 Epic Games, Inc. 的注册商标。  
> **开发说明**：本项目在开发过程中使用了 AI 辅助编程工具（**Antigravity**），并经人工审查与本地实测验证。如果你在使用中遇到 Bug 或有新功能建议，欢迎前往 [Issues](https://github.com/suzuwind/UE-Lite-Launcher/issues) 提交反馈。

---

## 核心特性

### 1. 自动扫描、版本区分与智能引擎适配
- 自动检索系统注册表（`HKCU\SOFTWARE\Epic Games\Unreal Engine\Builds`）、Epic Manifest 及本地磁盘目录，支持识别未写入注册表的免安装 / 源码编译版引擎（如 `UE_5.4`、`UE_5.8`、`UE_4.27`）。
- 自动解析 `.uproject` 中的 `EngineAssociation`、C++/蓝图类型、插件及引擎目录提示，智能匹配最兼容引擎；支持手动指定覆盖，或安全写回 `.uproject`（自动保留 `.bak` 备份）。

### 2. 免引擎快速预览 & 灵活启动判定
- **⚡ 窗口快速预览 (免引擎)**：不启动 `UnrealEditor.exe`，毫秒级读取工程 `.umap` 关卡、`.uasset` 数量、`DefaultEngine.ini` 渲染特性、封面截图与最近日志，以紧凑小窗开启预览，支持窗口内切换全屏或启动编辑器。
- **左侧启动/预览判定模式**：
  - **⚡ 免引擎game预览**：不经过编辑器界面，直接以 `-game` 模式启动预览。
  - **🎮 启动引擎预览**：启动完整 Unreal Editor。
- 支持顶部栏直接切换窗口模式（窗口 / 无边框 / 全屏）、分辨率、多显示器目标以及左侧单独启动引擎。

### 3. 启动优化：动态内存保护 + 分版本共享 DDC
- **实时内存保护**：通过 Windows 原生 `GlobalMemoryStatusEx` 读取当前可用物理内存，按档位计算 `NumUnusedShaderCompilingThreads`（`< 3.5 GB` 限 2 线程、`< 6.0 GB` 限 4 线程、`< 9.0 GB` 取 `max(4, cores // 2)`、`>= 9.0 GB` 保留 2 线程），并按行安全写入项目 `Config/DefaultEngine.ini` 的 `[DevOptions.Shaders]`（完整保留 UE 重复键与注释）。
- **分版本共享 DDC**：选定共享缓存根目录后，启动器自动按 `UE_<主版本>.<次版本>`（如 `UE_5.4`、`UE_5.8`）隔离创建子目录，并通过子进程级 `UE-LocalDataCachePath` 注入，不污染 Windows 全局环境变量。
- **DDC 空间统计、安全清理与还原**：
  - 校验禁止清理盘符根目录、系统目录、用户桌面/文档及 UE 项目/引擎目录。
  - 清理默认先移入同卷 `.uel_trash/<batch_id>` 可还原暂存区，支持点击 **「↩ 还原删除内容」** 或 Toast 里的 **「↩ 撤销还原」** 一键恢复，或点击 **「🧹 彻底清空暂存」** 永久释放磁盘空间。

### 4. 游戏窗口鼠标锁定与自定义热键呼出
- 勾选「点击锁画面」后：
  - 启动时不默认捕获鼠标（`bCaptureMouseOnLaunch=False`）；
  - 点击 UE 画面后捕获并锁定在窗口内（`LockOnCapture`），防止视角操作时滑出窗口；
  - 按下自定义热键（默认 `F8`，支持左侧预设下拉或「⌨ 自定义」任意单键/组合键）通过 Win32 `RegisterHotKey` 立即解除裁剪并呼出鼠标，再次点击画面即可重新锁定。

---

## 目录结构

```text
UELightLauncher/
├── main.py              # CLI / GUI 入口（支持 --scan-report 无界面诊断）
├── ui_app.py            # Tkinter 浅色极简主界面、Toast 通知与设置面板
├── ue_scanner.py        # UE 引擎与 .uproject 工程扫描解析
├── engine_matcher.py    # 多版本引擎自动适配与 .uproject 关联写回
├── ue_runner.py         # 启动命令构建、工作集内存裁剪与全局呼出热键监听
├── ue_optimizer.py      # 物理内存检测、INI 并发线程限制、分版本共享 DDC 与清理还原
├── fast_preview.py      # 免引擎快速小窗预览
├── launcher_config.py   # JSON 配置读写与默认扫描根目录发现
├── assets/              # 应用图标与图标生成工具脚本
├── tests/               # 单元测试套件 (test_core.py)
├── build_exe.bat        # PyInstaller 单文件 EXE 打包脚本
└── start_launcher.bat   # 直接以源码启动脚本
```

---

## 运行与打包

### 1. 从源码运行（Python 3.10+，零第三方运行时依赖）
```powershell
python main.py
# 仅查看本地引擎与项目扫描匹配报告（不启动 GUI）：
python main.py --scan-report
```

### 2. 运行单元测试
```powershell
python -m unittest discover -s tests -v
```

### 3. 打包为独立 `Lite Launcher.exe`
需安装 `pyinstaller`：
```powershell
pip install pyinstaller
.\build_exe.bat
```
打包产物为同目录下的 `Lite Launcher.exe`（建议将 `.exe` 与便携压缩包上传至 GitHub **Releases**）。

---

## 注意事项与安全提示

- **系统环境**：仅支持 **Windows 10 / 11（64 位）**，全部功能纯本地执行，无任何联网上传或遥测行为。
- **SmartScreen / 杀软提示**：独立打包的 `Lite Launcher.exe` 暂未购买商业代码签名证书，部分 Windows 环境首次运行可能弹出 SmartScreen 提示或被启发式误报；可在 [Releases](https://github.com/suzuwind/UE-Lite-Launcher/releases) 核对 SHA-256 校验值，或直接通过 `python main.py` 运行源码 / `.\build_exe.bat` 本地自行打包。
- **团队协作与 `.ini` 改动**：启用「内存保护」启动项目时会按行更新 `Config/DefaultEngine.ini` 中的 `[DevOptions.Shaders]` -> `NumUnusedShaderCompilingThreads`；使用 Git / Perforce 多人协作时请注意避免将本机临时线程数误提交至团队分支。
- **跨大版本工程建议**：尽管回写 `.uproject` 前会自动生成 `.uproject.bak` 备份，跨越多个 UE 大版本（例如 4.27 → 5.8）打开正式工程前仍建议先自行做好仓库提交或目录备份。
- **DDC 清理与释放**：点击「🗑 一键清理 DDC」会先将缓存移入同目录 `.uel_trash` 可还原区；确认无需恢复并需要立刻腾出物理磁盘空间时，请再点击「🧹 彻底清空暂存」。
- **全局呼出热键**：默认 `F8`（支持自定义）通过 Win32 `RegisterHotKey` 解除局部鼠标锁定，仅用于本地 UE 编辑器及 `-game` 开发预览窗口；不建议在运行带有内核反作弊的联机成品游戏时挂载。
- **免引擎小窗预览说明**：小窗预览仅快速读取关卡列表、资产统计、INI 配置、封面截图与最近日志，并非 3D 实时渲染视口。

---

## 问题反馈与功能建议

本项目在开发过程中使用了 AI 辅助编程工具（**Antigravity**）并经人工审查与本地测试。如果你在使用过程中遇到 Bug、兼容性问题或有新功能想法，欢迎通过以下方式反馈：

- 提交 Bug 或功能建议：[GitHub Issues](https://github.com/suzuwind/UE-Lite-Launcher/issues)

---

## 许可协议（保留所有权利 · All Rights Reserved）

本软件采用 [专有软件使用许可协议](LICENSE) 发布（非 MIT / Apache 等自由修改类开源协议）：

- **允许**：查看公开源码以核验安全性；免费下载并运行未经修改的原版程序（限个人与团队内部使用）。
- **禁止**：**现在及以后均仅支持原作者 `suzuwind` 本人修改与发布更新**；禁止任何人未经授权修改代码、反编译、制作衍生/二改版本、去署名二次打包、转分发或付费售卖。

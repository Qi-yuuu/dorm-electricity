# 华东师大宿舍电量 · ECNU Dorm Electricity

在 Windows 任务栏上查看宿舍还剩多少度电。程序每 15 分钟向华东师大校园缴费平台查询一次，在所选屏幕的通知区或时钟左侧显示闪电图标和剩余度数。选择独立 WebView2 模式后，日常使用的 Edge 完全退出也能自动更新。

**[Windows x64 发行版与校验文件](https://github.com/Qi-yuuu/dorm-electricity/releases)** · [新电脑安装指南](docs/新电脑安装指南.md) · [MIT 许可证](LICENSE)

**v1.2.1 放慢了网页选寝室的速度**。区域、楼栋、楼层和房间的下拉选项稳定后，程序才会选择下一项。点击“查询”前还会核对四级选择，避免学校页面尚在刷新时用到旧的房间编号。

支持从学校用电缴费页面逐级选择寝室。剑川路公寓、虹梅南路公寓、普陀校外公寓和普陀校内宿舍的楼栋、楼层与房号均以学校实时列表为准。请只查询本人有权查看的寝室。程序不办理充值或缴费。

## 第一次使用 · 独立 WebView2（推荐）

1. 把 `DormElectricity.exe` 放在固定文件夹，双击打开。EXE 内含 Python 和查询组件。电脑需要 Microsoft Edge WebView2 常青运行时（x64），Windows 11 通常已预装。提示缺少运行时时可从微软安装。[微软 WebView2 下载](https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/#download-section)
2. 首次使用时，程序会打开 **自动登录** 页。在页首填写学号，点 **选择寝室**，程序会切到 **寝室** 页并加载学校列表。也可以填完学号后手动切到 **寝室** 页，点 **从学校加载**。填写学号无需开启自动登录。
3. 如出现校园登录窗口，用对应的校园账号扫码、输入账号密码或确认通行密钥。普通 Edge 和内置窗口各自登录。首次使用默认选中 **独立 WebView2（推荐）**，无需安装扩展。
4. 回到 **寝室** 页，依次选 **区域 → 楼栋 → 楼层 → 房间**。选项按学校原顺序显示，换一个上级会清空后面的选择。选房时只读取下拉框。确认无误后点 **保存设置**，首次保存或换寝室后会发起一次查询。
5. 查询成功后，电量卡片显示读数和更新时间，内置窗口隐藏。让桌面程序留在通知区域即可定时更新。学校要求重新验证时，点 **立即查询** 再完成确认。

### 可选 · 开机后自动登录

自动登录默认关闭。从 v1.2.0 升级会保留已有设置。

1. 在 **显示与启动** 勾选 **登录 Windows 后自动启动**，点 **保存设置**。如果已经开启，保留原设置即可。
2. 在 **自动登录** 页点 **启用自动登录…**，核对学号，输入学校统一登录中心的密码，点 **保存并启用**。首次登录用扫码或通行密钥也可以。程序不会提取网页中的密码。
3. 启动和整刻查询时，程序先用已有校园会话。需要重新登录时，只有确认是缴费平台对应的学校账号密码页面，才会在隐藏的 WebView2 中尝试一次。点 **立即查询** 或加载寝室列表时仍由本人手动登录。普通 Edge 扩展不会接收此密码。

遇到验证码或其他身份验证时，点 **立即查询** 自行完成。若提交后未能确认查询成功，程序会停止自动使用该密码，重启也不会反复提交。手动查询成功后可继续用已有会话定时查询。要恢复密码登录，请到 **自动登录 → 更新密码…** 重新保存。

只建议在本人独用的 Windows 账户上启用。**关闭并删除密码** 会删除保存的凭据，当前校园会话仍可使用。保存不同学号时会删除旧学号的凭据。切换到普通 Edge 只暂停自动登录。

### 使用普通 Edge 扩展

如果想沿用普通 Edge 个人资料查询，在 **显示与启动 → 查询模式** 选择 **查询后关闭**、**保留最后窗口** 或 **关窗后台查询**。升级会保留原模式和寝室。首次选择或更换寝室仍通过内置 WebView2 加载选项，可能需要在两个窗口分别登录。

1. 点 **安装 Edge 扩展**，在用于校园登录的 Edge 个人资料打开 `edge://extensions/`。若出现空白页，点指引的 **复制地址**，回到 Edge 按 Ctrl+L 粘贴并回车。
2. 开启 **开发人员模式**，点 **加载解压缩的扩展**。在指引中点 **复制目录**，在 Edge 弹出的文件夹选择框中按 Ctrl+L 粘贴并回车，点 **选择文件夹**。选择包含 `manifest.json` 的整个 `%LOCALAPPDATA%\ECNUDormElectricity\extension` 文件夹。管理页应列出 **华东师大宿舍电量**。
3. 保存学号、寝室和所选模式，点 **立即查询**，按 Edge 或 Windows 的提示确认通行密钥。三种扩展模式的窗口行为见下文。

## 任务栏显示

在 **显示与启动 → 任务栏电量显示位置** 选择主屏或副屏，点 **保存设置**。首次设置时优先选择副屏。电量以透明单行样式显示，例如 **⚡ 42.8 度**，字号跟随显示器缩放，文字根据任务栏背景切换深浅色。样式参考了 [BatteryHub](https://github.com/ferloom/Wireless-Device-Battery-Monitor)。

单击读数打开设置，右键可立即查询或退出。选中 **仅显示通知区域图标**，或所选屏幕没有可用的水平任务栏时，可在系统托盘查看简写数字，悬停查看完整读数和更新时间。关闭设置窗口后程序继续运行。

## 低电量提醒

在 **低电量提醒** 页输入正数，例如 `20` 或 `12.5`，然后点 **保存设置**。首次使用和从 v1.0.0 升级时默认开启。点 **预览提醒** 可用示例电量测试通知，无需登录，不会改动读数或消耗正式提醒。

- 每次手动或自动查询成功后检查。设为 20 度时，20 度不弹，19.9 度会弹。点击通知可打开程序。
- 持续低于提醒值只通知一次，重启后也不会重复。查询到电量恢复至提醒值或以上，下次跌破会再次通知。换寝室、更改提醒值或重新开启提醒后，按下次成功查询的读数判断。
- 通知只显示度数和提醒值。主窗口和托盘提示也会标出“电量偏低”。如果看不到横幅，请检查 [Windows 通知与请勿打扰设置](https://support.microsoft.com/zh-cn/windows/experience/notifications-and-do-not-disturb-in-windows)。

## 查询行为

- 每小时按电脑本地时间在 **00、15、30、45 分**发起查询。开机启动和从休眠恢复时会检查当前时段。校园平台本身可能有几分钟延迟。
- 一次只执行一个查询。独立 WebView2 用自己的隐藏窗口定时查询。扩展模式在 Edge 运行且扩展已启用时优先使用后台标签页。
- 手动查询先使用所选模式中的已有校园会话。独立窗口由本人选择学校登录方式。普通 Edge 扩展会选中 **通行密钥**、填写学号，再点 **立即登录**，由本人按提示确认。
- **查询后关闭**会在成功后关闭临时查询页。**保留最后窗口**会在最后一个窗口只剩查询页时留下等待页，可以将窗口最小化。**关窗后台查询**允许关闭所有普通窗口。定时查询期间会短暂打开最小化窗口，完成后自动关闭，任务栏可能短暂出现 Edge 图标。
- 查询期间可随时点 **取消查询**，寝室设置和上次成功读数会保留。
- 程序在本次查询的校园页面中依次点击 **水电缴费 → 用电缴费 → 提示确认**，逐级选择寝室，再点 **查询**，读取 **剩余电量**。
- 换寝室时点 **寝室 → 从学校加载**，取消或超时会保留原寝室及读数。程序只在本次选择期间保留各级列表，保存时只记录所选路径。定时查询前会重新核对四级选择，遇到无法匹配的选项会停止。
- 查询失败时保留上次成功值和时间。学校要求重新登录时，点 **立即查询** 并完成校园验证，成功后恢复定时查询。切换到新的寝室时清除旧读数。

使用 **关窗后台查询** 时，在桌面程序点 **设置 Edge 后台权限**，亲自在扩展页面点击 **允许后台运行** 并确认。再到 `edge://settings/system` 的“系统和性能”开启 **关闭 Microsoft Edge 后继续运行后台扩展和应用**。启动增强用于加速打开浏览器，后台扩展仍需上述开关。保存桌面设置后可以关窗。从系统托盘完全退出 Edge、退出桌面程序或关机期间会停止自动更新。[微软 Edge 后台模式说明](https://learn.microsoft.com/zh-cn/deployedge/microsoft-edge-policies/backgroundmodeenabled) · [扩展后台权限说明](https://learn.microsoft.com/zh-cn/microsoft-edge/extensions/developer-guide/declare-permissions)

## 本地文件

自动登录启用后，学号和密码写入当前用户的 [Windows 凭据管理器](https://learn.microsoft.com/zh-cn/windows/win32/api/wincred/ns-wincred-credentialw)，使用本机持久化的普通凭据。相同 Windows 用户权限下运行的其他程序也可能读取它。学号仍在本机设置中，密码不会写入配置、查询数据库、命令行或 Edge 扩展。移除程序前请先在 **自动登录** 页删除密码。

配置与查询状态位于 `%LOCALAPPDATA%\ECNUDormElectricity`，其中包含学号、寝室和最近一次成功读数。独立窗口将网站 Cookie 与缓存保存在其 `WebView2Profile` 子目录，按学号隔离。请将整个资料目录留在本机。普通 Edge 扩展通过当前 Windows 用户的 Native Messaging 宿主联系桌面程序。自启选项使用当前用户的 Run 注册表项。[微软 WebView2 用户数据说明](https://learn.microsoft.com/zh-cn/microsoft-edge/webview2/concepts/user-data-folder)

若移动 EXE，请先从托盘菜单 **退出**，再从新位置打开。启用过自启时，在新位置重新保存自启选项。

**更新 EXE** 时，从通知图标退出旧程序，再在原位置替换并打开新版 EXE。学号、寝室和同一寝室上次成功的读数会保留。使用普通 Edge 扩展时，还需在 `edge://extensions/` 的 **华东师大宿舍电量** 卡片上点 **重新加载**（圆形箭头）。[Edge 本地安装和更新说明](https://learn.microsoft.com/zh-cn/microsoft-edge/extensions/getting-started/extension-sideloading)

## 开发语言与技术栈

| 语言 | 负责的功能 |
| --- | --- |
| Python | 用 Tkinter 构建设置窗口，调用 Windows API 显示托盘图标和任务栏读数，用 SQLite 保存查询状态和上次读数，按整刻调度查询 |
| C# | 用 WinForms 承载独立的 WebView2 窗口，管理校园登录会话和学校页面提示 |
| JavaScript | 在 WebView2 和 Edge 扩展中操作校园页面，逐级选择寝室，读取剩余电量 |
| HTML | 展示 Edge 扩展的权限设置、查询等待和登录提示页面 |
| PowerShell | 编译 WebView2 宿主，调用 PyInstaller 打包单文件 EXE |

## 从源码运行或打包

使用 x64 Windows 和含 Tk 的 64 位 CPython 3.11 或 3.12。从源码运行独立 WebView2 时，先用系统的 .NET Framework 4.x 编译器构建宿主。首次构建会从 NuGet 下载脚本中固定版本的 Microsoft.Web.WebView2 SDK。

```powershell
.\webview_host\build.ps1
python run.py
```

在项目根目录运行以下命令，构建单文件 EXE。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-build.txt
.\build.ps1
```

构建结果是 `dist/DormElectricity.exe`。项目已忽略虚拟环境和打包产物，可直接纳入 Git 管理。

| 目录或文件 | 内容 |
| --- | --- |
| `dorm_electricity/config.py`、`settings_ui.py` | 寝室规则、配置和设置窗口 |
| `dorm_electricity/windows.py`、`taskbar.py` | Windows 托盘图标、任务栏定位与绘制、多屏选择和自启 |
| `dorm_electricity/desktop.py`、`store.py` | 整刻调度、单实例管理、任务和最后成功读数 |
| `dorm_electricity/auto_login.py`、`credentials.py` | 自动登录授权、失败后暂停和 Windows 凭据管理 |
| `dorm_electricity/edge.py` | 启动 Edge、注册扩展消息宿主、处理本地消息协议 |
| `webview_host/` | 独立 WebView2 查询窗口及其构建脚本 |
| `extension/` | Edge 扩展、学校登录和缴费页的操作逻辑 |
| `tests/` | 本地协议和模拟网页回归测试 |

在 Windows 上运行本地回归测试。

```powershell
python -m unittest discover -s tests -v
```

在已构建宿主的 x64 Windows 上，独立模式的端到端测试会启动真实 WebView2，使用临时资料与本地模拟学校页面，检查手动查询、窗口隐藏、后台更新和登录过期。涉及凭据的测试仅为随机生成的模拟账号创建并清理本机凭据。

```powershell
python -m pip install cryptography
python tests/webview_flow.py
```

普通 Edge 扩展的网页回归需要已安装的 Microsoft Edge。以下命令使用临时 Edge 配置、本地模拟网页和虚构数据运行查询流程。

```powershell
python -m pip install playwright cryptography
python tests/campus_login_flow.py
python tests/webview_portal_flow.py
python tests/browser_flow.py
```

[学校电费网上操作说明](https://eoffice.ecnu.edu.cn/yffsdcz/list.htm) · [Edge Native Messaging 文档](https://learn.microsoft.com/zh-cn/microsoft-edge/extensions/developer-guide/native-messaging)

反馈问题或准备贡献代码前，可查看查询与付款的边界、脱敏 Issue 示例、测试命令和版本发布步骤。[项目维护与协作](docs/新电脑安装指南.md#项目维护与协作)

本项目使用 MIT 许可证。发行版随附项目许可证和微软 WebView2 SDK 的许可声明。[查看仓库中的许可证](LICENSE)

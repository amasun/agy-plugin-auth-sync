# agy-plugin-auth-sync

让 **Google Antigravity** 的插件授权（Figma、Vercel、Cloudflare、invideo、Google Drive……）在多个 Google 账号之间保持一致：切换账号后不用重新授权。

支持 **macOS** 和 **Windows**。只需要 Python 3.8+，不依赖第三方库。

> ⚠️ Windows 版本按 Antigravity 的存储方式实现，**尚未在真实 Windows 机器上验证**。见下文“Windows 验证”。

## 为什么需要它

Antigravity 用 `go-keyring` 把插件授权存在系统凭据库里：

| 系统 | 存储位置 | 条目名 |
|---|---|---|
| macOS | 登录钥匙串，服务名 `antigravity.plugins` | `<账号ID>/<插件授权>` |
| Windows | 凭据管理器（普通凭据） | `antigravity.plugins:<账号ID>/<插件授权>` |

`<账号ID>` 写在 `credential-user-scope` 文件里（macOS：`~/Library/Application Support/Antigravity/`，Windows：`%APPDATA%\Antigravity\`），**切换 Google 账号就会变**。新账号 ID 下没有插件授权，所以每个插件都要重新授权。

更糟的是，在账号 B 里重新授权同一个插件，会让账号 A 手里的那份失效（插件服务只认最新一份，刷新令牌也会轮换）。于是切回 A 又显示未授权。

本工具在每次切换账号时，把**每个插件最新的那份授权**复制到当前账号下。

- 按插件类型处理，以后新装的插件自动覆盖：`mcp-oauth:…`（MCP 插件）、`oauth2:…`（Google Drive 这类命令行插件，`@1`/`_IDENTITY`/`_ACCOUNTS` 三条整组复制）。
- 只动 `antigravity.plugins` 下的条目。Antigravity 自己的 Google 登录不在这里，不会被碰。
- 不打印任何授权内容。

## 让 AI 帮你装（推荐）

把下面这段发给 Antigravity、Claude Code 或其他能运行命令的 AI 助手：

```text
克隆 https://github.com/amasun/agy-plugin-auth-sync ，先读 SKILL.md，然后按里面的步骤：运行 status 检查我的 Antigravity 插件授权情况，告诉我结果；我确认后再运行 install 安装自动同步。不要打印任何授权内容，钥匙串弹窗由我自己处理。
```

插件又显示未授权时，可以这样问：

```text
按 agy-plugin-auth-sync 的 SKILL.md 诊断一下：为什么我切换 Antigravity 账号后插件显示未授权？先看 status 和日志再下结论。
```

## 手动安装

```bash
git clone https://github.com/amasun/agy-plugin-auth-sync.git
cd agy-plugin-auth-sync
python3 scripts/agy_plugin_auth_sync.py status     # 先看看，不改任何东西
python3 scripts/agy_plugin_auth_sync.py install    # 以后自动同步
```

Windows 上把 `python3` 换成 `py` 或 `python`。

- **macOS**：装一个 launchd 后台任务（`~/Library/LaunchAgents/ai.agy.plugin-auth-sync.plist`），监视 `credential-user-scope`，账号一变就同步一次。
- **Windows**：在 `HKCU\...\Run` 加一个开机启动项，用 `pythonw` 在后台每 3 秒检查一次账号有没有变。

安装后脚本要留在原来的位置，移动了就重新运行一次 `install`。

## 命令

| 命令 | 作用 |
|---|---|
| `status` | 显示每个插件的状态和将要复制的内容（默认，不改动） |
| `sync` | 立即复制 |
| `watch` | 常驻运行，账号一变就同步（Windows 后台用的就是它） |
| `install` | 安装自动同步 |
| `uninstall` | 卸载自动同步（已复制的授权保留） |

参数 `--scope-file 路径` 可以手动指定 `credential-user-scope` 的位置。

日志：macOS `~/Library/Logs/agy-plugin-auth-sync.log`，Windows `%LOCALAPPDATA%\agy-plugin-auth-sync\sync.log`。正常同步会看到几行 `copied …`；出现 `FAILED` 就是有插件没复制成功。

## 第一次使用时的弹窗（macOS）

Antigravity 建的钥匙串条目默认只允许它自己读，所以第一次复制时 macOS 会请求钥匙串密码。**输入密码后点“始终允许”**，同一个条目以后就不会再问。本工具写入的条目会同时允许 Antigravity 和 `security` 读取，后面弹窗会越来越少。

Windows 没有这个弹窗。

## Windows 验证

在 PowerShell 里运行，看 Antigravity 是否按账号分开存了插件授权：

```powershell
cmdkey /list | Select-String antigravity.plugins
```

如果能看到多个不同的 `u…` 前缀（每个账号一个），说明 Windows 上有同样的问题，需要本工具。然后运行 `status`，确认它能识别出这些插件。

## 注意

- **所有账号共用同一套插件身份**。例如 Google Drive 授权的是 a@gmail.com，切到任何账号访问的都是 a@gmail.com 的云盘。
- 依赖 Antigravity 未公开的内部存储方式。Antigravity 更新后如果改了存储，同步可能失效：先看日志。
- 切换后插件仍显示未授权时，重启 Antigravity 或重新加载插件（它可能在同步完成前就检查过一次）。
- 暂不支持 Linux。

## 卸载

```bash
python3 scripts/agy_plugin_auth_sync.py uninstall
```

## 许可

MIT，见 [LICENSE](LICENSE)。本项目与 Google 无关，使用风险自负。

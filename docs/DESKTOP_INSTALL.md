# OneMem 桌面安装与升级

1.1.0 预览包内置 Python，安装时无需联网下载依赖。**这些包尚未公开发布，Windows 未签名，macOS 未签名和公证。** 请核对来源、架构和 SHA-256。若设备策略禁止安装，请使用组织批准的发行版本。

## 选择安装包

[官网下载区](https://yuyang-lion.github.io/OneMem/#downloads)会在新版网页上线后匹配 GitHub 最新正式版。请核实系统和处理器，也可以手动更改。浏览器无法识别芯片时请自行选择。Debian 或 Ubuntu 选择对应选项下载 DEB，普通用户包选择 Linux。只在安装包及校验文件均可用时显示直链。当前预览包不通过正式版入口分发。

| 系统 | x64 文件名后缀 | ARM64 文件名后缀 |
| --- | --- | --- |
| Windows | `windows-x64-Setup.exe` | `windows-arm64-Setup.exe` |
| macOS | `macos-x64.pkg` | `macos-arm64.pkg` |
| Debian、Ubuntu | `linux-x64.deb` | `linux-arm64.deb` |
| 使用 glibc 的 Linux 用户安装 | `linux-x64.tar.gz` | `linux-arm64.tar.gz` |

Windows 在「设置 → 系统 → 系统信息」查看系统类型。Mac 在「关于本机」查看芯片，Apple 芯片选择 ARM64，Intel 选择 x64。Linux 运行 `uname -m`，`x86_64` 对应 x64，`aarch64` 对应 ARM64。Linux 两种包任选其一，当前包不面向 Alpine 等 musl 环境。

对照随包的 `SHA256SUMS` 检查下载文件。Windows PowerShell 用 `Get-FileHash 文件名 -Algorithm SHA256`，Mac 用 `shasum -a 256 文件名`，Linux 用 `sha256sum 文件名`。

## Windows

1. 双击对应架构的安装程序，在图形向导中选择存储方案。WeKnora 的密钥输入框会遮挡内容，升级会沿用原配置。程序安装到当前用户的 `%LOCALAPPDATA%\Programs\OneMem`。
2. 从开始菜单打开 OneMem，浏览器会自动显示模式选择页。也可以双击程序目录下的 `OneMem.cmd`。
3. 在 PowerShell 中可执行以下命令检查配置。

```powershell
& "$env:LOCALAPPDATA\Programs\OneMem\onemem-cli.cmd" --check
```

## macOS

打开对应架构的 PKG，按系统提示完成安装。到「应用程序 → OneMem」双击 `OneMem.app`。首次使用按终端提示配置，以后双击应用直接打开浏览器。请保留同目录的 `OneMem.command`。使用终端也可以运行以下命令。

```bash
/Applications/OneMem/onemem --setup
/Applications/OneMem/onemem --check
/Applications/OneMem/onemem --desktop
```

## Linux

有桌面环境时，在应用菜单中打开 OneMem。Debian 或 Ubuntu 也可使用以下命令。把示例文件名替换为已下载的版本及架构。只有安装 DEB 需要管理员权限，初始化和服务运行使用日常账户。

```bash
sudo apt install ./OneMem-1.1.0-preview-linux-x64.deb
onemem --setup
onemem --check
onemem --desktop
```

其他使用 glibc 的发行版或没有管理员权限时，在空目录解压用户包。

```bash
tar -xzf OneMem-1.1.0-preview-linux-x64.tar.gz
./OneMem/install.sh
~/.local/bin/onemem --check
~/.local/bin/onemem --desktop
```

用户包安装在 `~/.local/share/onemem`。如果已有同名命令，使用 `~/.local/share/onemem/onemem`。DEB 安装在 `/opt/onemem`，入口为 `/usr/bin/onemem`。

## 首次使用

- 选择 **SQLite** 可直接使用本机文件，断网也能读写。选择 **WeKnora** 时需要已有服务、API Key 和活跃库 ID。归档库和历史库选填，三个 ID 应各不相同。建议使用 HTTPS。
- 管理页仅监听本机。双击启动后按回车进入「只读查看」，或点击「可写管理」。点右上角当前模式可以切换，旧会话和未提交的预览将失效。终端运行时请保留窗口，按 Ctrl+C 停止。macOS 应用可用 Command+Q 退出。
- 浏览器未打开时，可运行 `onemem --desktop --no-open` 并在本机打开完整链接。桌面链接可以开启写入，启动后一小时失效，请勿分享。要固定为只读请用 `--console`。安装包不会自动启动服务、worker 或创建开机任务。
- 以用户主目录为起点，打开 `.config/memory-mcp/onemem-client.json`，将其中的 `onemem` 服务合并进支持 stdio 的 MCP 客户端。Windows 主目录通常为 `%USERPROFILE%`。这个示例使用内置运行时的绝对路径，无需把密钥复制到客户端。
- 管理页使用方法见[使用手册](USER_MANUAL.md#在管理页修改记忆)。原有命令行参数仍可通过程序入口使用。已部署项目隔离时请继续明确传入 `--project-config 文件路径 --project 项目名`，不要用共享配置示例替代项目凭据。

## 升级和卸载

先停止管理页、MCP 和 worker，并备份整个数据目录及自定义路径的数据。安装程序默认使用用户主目录下的 `.config/memory-mcp/.env`，发现已有配置时沿用。原来用仓库根目录 `.env` 的用户应先核对配置和数据位置，将相对路径改成绝对路径后再迁移。不要把未配置的全新库当作旧数据丢失。

重新安装对应架构的包。Windows 和 Linux 用户安装保留一份带随机后缀的旧程序目录，可在验证新版本后自行清理。若使用相同的默认用户配置，重复初始化会重建客户端示例，保留密钥与记忆。

卸载前先停止程序并移除客户端对应条目。Windows 删除程序目录和开始菜单中的 OneMem 入口。macOS 移除应用程序下的 OneMem 文件夹。Linux 用户包移除上述程序目录及指向它的快捷链接，DEB 使用 `sudo apt remove onemem`。卸载时保留数据目录。

## 构建及验证状态

开发者使用 `python3 deploy/desktop/build.py --fetch --target linux-x64` 构建单个平台，去掉 `--target linux-x64` 可构建全部包。下载步骤使用 uv 0.12.17 的 CPython 3.12.14 运行时（20260901）。Windows 安装程序由 Go 交叉编译，macOS 需要系统自带的 pkgbuild。输出为 `dist/desktop/`，不提交二进制到源码仓库。

`python3 deploy/desktop/verify.py --native` 核验 SHA-256、架构、包内容和源码一致性，并运行与本机匹配的包。分平台构建和验证任务见[安装包工作流](../.github/workflows/desktop.yml)。PR 和手动运行只生成预览产物。只有推送发布标签才会进入正式签名及发布流程。

### 维护者发布步骤

1. 在受控的 GitHub Actions Secrets 中配置 Windows 的 `WINDOWS_PFX_BASE64`、`WINDOWS_PFX_PASSWORD`。当前流程支持含私钥的 PFX，使用 Authenticode 签名并检查签名和时间戳。使用硬件密钥或云签名服务的团队需先接入相应签名工具。
2. macOS 设置 `MAC_P12_BASE64` 与 `MAC_P12_PASSWORD`，P12 应同时包含 Developer ID Application 和 Developer ID Installer 证书及私钥。另设 `MAC_APP_IDENTITY`、`MAC_INSTALLER_IDENTITY` 两个完整证书名称，以及 `APPLE_ID`、`APPLE_TEAM_ID`、`APPLE_APP_PASSWORD`。应用专用密码供公证使用。请勿把证书、密钥或密码提交到仓库、日志或对话。
3. 限制发布标签的创建权限。核对候选提交、版本号和验证结果后，由发布负责人推送对应的 `vX.Y.Z` 标签。macOS 对运行时及应用签名、对 PKG 签名和公证，并装订、验证公证票据。各平台在最终文件上计算 SHA-256。
4. 六个任务都成功后，发布任务核对版本、文件名、数量和各包摘要，上传八个文件和总校验表到 GitHub Release 草稿，再转为公开。若上传中断，先核查草稿，避免重复发布。未配置签名、未通过公证或校验失败时不得将预览包改名发布。

### 回归方法

`python3 deploy/desktop/verify.py --native --out dist/desktop --weknora-env /绝对路径/测试.env` 可选用现有 WeKnora 做只读检查，测试连接、目录和普通查询。该命令使用临时数据目录，只打印状态。SQLite 安装测试在独立临时目录运行。真实写入、合并及恢复应使用隔离测试库。

[常规 CI](https://github.com/yuyang-lion/OneMem/actions/runs/49096667365) 已通过 Python 3.10–3.13 和 Docker 集成。安装包构建见[六平台任务](https://github.com/yuyang-lion/OneMem/actions/runs/49096667333)。

| 范围 | 验证记录 |
| --- | --- |
| 本机构建 | 8 个文件的格式、架构、源码、资源及 SHA-256 已核对。Mac 两种架构均通过解包测试，Intel 版使用 Rosetta。另在临时目录替换解包程序，验证两个架构从 1.0.2 预览版到 1.1.0 时配置及原记忆 ID 不变 |
| 托管安装 | 提交 `4248237` 六平台通过。Windows 向导、macOS 系统安装、Linux DEB 和用户目录安装均验证了中文读写、worker、同版本重装保留数据和配置冲突拒绝。跨版本升级仍需单独验收 |
| 私网 WeKnora | 两种 Mac 包均完成连接、目录读取、普通检索。混合检索返回 HTTP 500，使用同一知识库关键词查询后命中。未写入真实库，模型重排未验收 |
| 官网 | Chromium 使用模拟 Release 清单验证系统、芯片、8 种文件及 5 种语言。缺包、限流时隐藏直链 |
| 正式发行 | 尚未使用发行证书签名、公证或推送版本标签。真实公开下载需在正式发布后验收 |

### 2026 年 12 月 14 日启动模式回归

在 9d84cb2 基础上的本地改动重新生成了 8 个预览文件，均通过架构、资源及 SHA-256 检查。macOS ARM64 原生和 x64 经 Rosetta 使用临时目录完成安装包解包、SQLite 初始化、启动器自检、只读到可写再回到只读、退出、中文记忆读写和后台任务测试。

提交 `ea2a90a` 的 [六平台安装测试](https://github.com/yuyang-lion/OneMem/actions/runs/49218290631) 及 [常规 CI](https://github.com/yuyang-lion/OneMem/actions/runs/49218290689) 已通过。Windows、macOS 和 Linux 的 x64 与 ARM64 均在对应托管环境中验证了安装、模式切换接口、退出、中文记忆读写、后台任务及同版本重装。模式接口测试使用 `--no-open`，Windows 和 Linux 实际桌面菜单与默认浏览器交互仍需单独验证。

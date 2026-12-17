# Paseo 0.21.3 的连接、设备与移动端交互

2026-12-15 · OneMem v0.5 设计依据 · [体验 OneMem 原型](memory-bootstrap.html) · [需求](MEMORY_BOOTSTRAP_PRD.md) · [规格](MEMORY_BOOTSTRAP_SPEC.md)

**关键判断**　Paseo 有两个方向。「添加连接」是当前设备去连接一台主机。「配对设备」是当前已连接的主机告诉另一台设备怎样进来。OneMem 还多一个决定，即用户允许某个 Agent 读取哪些具体记忆。三件事应分别呈现。

## 1. 研究边界

- 根据用户提供的三张桌面截图，核对本机安装版本和[官方 v0.21.3 所指提交 78ce8ef](https://github.com/getpaseo/paseo/tree/78ce8ef31e010c3aaa8045b946b644d2a57e6db1)。以下代码链接固定在该标签，在线文档可能随版本变化。
- 在隔离浏览器中打开已安装客户端随附的真实 Web 构建，使用中文、390×844、触控和手机浏览器标识。实际查看欢迎页、粘贴链接、直接连接、设置页。观察时禁用 WebSocket 和外部请求，无真实账户、主机连接、密码输入或配对。
- iPhone 参考[仓库中的原生界面截图](https://github.com/getpaseo/paseo/blob/v0.21.3/assets/store-screenshots/raw/iphone/sidebar.png)，它展示侧栏及设置入口。原生配对行为依据平台条件、组件、测试脚本和[移动端测试说明](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/e2e/mobile/modal-sheet/README.md#stacked-adaptive-sheets)。没有在 iOS 或 Android 真机上运行。仓库中 Android 前后对比录屏是通用弹层手势材料，不能证明配对已经通过。

## 2. 桌面三张图对应的实现

| 截图与用户任务 | 代码中的行为 | OneMem 采用的设计 |
| --- | --- | --- |
| 图一，添加连接 | [方式选择组件](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/hosts/add-host/internal/add-host-method-modal.tsx)按运行环境显示直连、Electron SSH、原生扫码和粘贴链接。不同输入汇入主机连接逻辑 | 新电脑选择已有主机。B1 显示已有 HTTPS 地址，B2 才增加邀请。没有实现的 SSH 不放占位按钮 |
| 图二，设备 | [连接设备页面](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/devices/connected-devices-view.tsx#L131-L191)把密码设置与在线会话分开。会话展开后可见应用、传输方式、认证、权限和时长等 | 把设备登记、在线状态和有效授权分别展示。离线设备仍可撤销。点开应用再看批准过的原句和到期时间 |
| 图三，配对设备 | [页头动作](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/devices/pair-device-header-action.tsx)在同一个弹层里切换连接方式、中继和密码；[方式列表](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/devices/ways-to-connect.tsx)将 Relay 作为详情入口、Tailscale 作为开关 | 主机端提供「让新设备找到我」。单独显示可用方式。只启用真实可用的连接，返回时保留上一步 |
| 图三继续进入 Relay | [配对内容](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/devices/pair-device-section.tsx)检查连接、服务能力和 Relay 启用状态，展示二维码、复制入口、密码提示；[Tailscale 状态](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/devices/tailscale-state.ts)区分不可用、等待、锁定和可复制地址 | B1 只使用已有可达网络。未来连接方式需区分「不可用」「正在开启」「地址已就绪」。不得把开关打开直接显示为配对成功 |

## 3. 移动端不能只缩小桌面页面

| 环境 | 首次进入 | 证据 |
| --- | --- | --- |
| Electron 桌面 | 直连、远程 SSH、粘贴配对链接 | 用户图一与 [WelcomeScreen](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/components/welcome-screen.tsx#L195-L250) |
| iOS / 常规 Android | 原生欢迎页以扫描二维码为主操作，直连、粘贴配对链接为备选。设置内的添加主机弹层顺序可能不同 | 同一欢迎组件的原生分支及[扫码页](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/hosts/add-host/internal/scan.tsx) |
| 手机 Web | 欢迎页以直接连接为主按钮，粘贴配对链接为次按钮，下方有设置。直连弹层可切换表单和 URI，表单有主机、端口、SSL、密码 | 本次浏览器实际操作。没有调用原生相机 |
| F-Droid | 欢迎页与 Web 共用无扫码分支 | 仅源码核对 |

三个容易漏掉的细节：

1. [扫码状态机](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/hosts/add-host/internal/pair-scan-model.ts)只在扫描状态接受帧，取消、关闭密码框或失败后暂停。需要用户主动重扫，同一二维码不会连续触发确认。
2. [iOS 配对用例](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/e2e/mobile/modal-sheet/stacked-pairing.ad)覆盖粘贴输入框自动聚焦、确认层取消返回、关闭重开、密码重试。它验证的是新端是否愿意连接目标主机。OneMem 还要增加所有者对新设备的确认。
3. [Android 用例](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/e2e/mobile/pair-device/android.mjs)要求二维码保持正方形，有左右留白，上下边界不裁切，复制按钮可用。未来 OneMem 原生验收还要检查软键盘、安全区和大字体。

## 4. 从代码看身份与授权

| 问题 | 同版本源码给出的答案 | 对 OneMem 的约束 |
| --- | --- | --- |
| 二维码是什么 | [生成逻辑](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/server/src/server/pairing-offer.ts)把主机 ID、公钥、中继参数和保护模式组织成连接邀请，二维码编码同一链接 | 此处没有证明邀请为一次性或十分钟有效。不能把 Hub 注册令牌规则推广到普通邀请 |
| 谁在确认谁 | [主机确认](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/runtime/host-confirmation.ts#L91-L112)区分新主机、公钥变化、连接变化和完全匹配。完全匹配可省去本轮确认 | 先在新端确认目的地，再由可信端批准设备。地址变动与主体变化分开提示，不能自动转授 |
| 怎样保存连接 | [连接导入](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/runtime/host-runtime.ts#L2526-L2600)处理链接、取消、补密码和按 serverId 更新主机。主机可有多条连接及首选连接 | 连接地址、主机身份、数据目标分开存。切换路径不能扩大授权 |
| 完全访问是什么意思 | [权限摘要](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/app/src/devices/scope-summary.ts)将会话权限显示为完全、只读或数量。该版本[权限表](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/protocol/src/daemon-permissions.ts)列出九项 | 标签来自当前权限集合，不能据此推断页面提供永久设备 ACL。OneMem 显示「只读 · 2 条 · 期限」更可核对 |
| 普通连接如何获得权限 | [普通会话准入](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/server/src/server/session-admission-auth.ts)的有效本机凭据、未配置密码和正确密码路径均可得到 owner 权限。[操作映射](https://github.com/getpaseo/paseo/blob/v0.21.3/packages/server/src/server/authorization/operation-permissions.ts#L95-L98)分别约束查看会话、取邀请和修改密码 | OneMem 登记设备后默认无数据权，不能将配对成功直接映射到全库用户。权限从发现、实际调用到返回前均需校验 |
| Hub 有何不同 | [Hub 安全模型](https://paseo.sh/docs/hub/security.md)区分登记和执行能力。[Hub API](https://paseo.sh/docs/hub/api.md)描述短期单次登记令牌 | 借鉴注册与授权分离思路。OneMem 的应用独立凭据、期限与逐句选择是本项目提案 |

## 5. 对原型的具体修订

1. 增加「新电脑」「记忆主机」「可信手机」三个演示入口，在「接入与采集」内复用连接与设备管理；真实产品按当前设备角色和已获权限展示，不能允许用户自行切换管理身份。
2. 主机端接待新设备。邀请演示只带入地址与身份提示，不能直接拿到工作偏好。新电脑发起配对，手机确认并审批应用，这个**反向审批**是 OneMem 提案。Paseo 常规原生扫码主要用于手机连接主机。
3. 保留显式短码作为无相机或不方便扫码时的入口。演示不生成真实二维码，不申请摄像头权限。真实扫码仅在可信手机已登记、目标主机可达且仍有请求时才可用。
4. 短码确认、应用授权和首次加载继续独立。原型默认演示直连，不承诺已提供 SSH、中继、Tailscale 管理或后台推送。

# 换台电脑，继续使用 OneMem 的工作偏好

试用手册 v0.6 · 2026-12-18 · [Paseo 对照研究](PASEO_CONNECTION_RESEARCH.md) · [本机手动复测](#本机手动复测) · [复测排查](#复测排查)

[SQLite 主机截图](assets/console-connect-sqlite-1280.png) · [WeKnora 主机截图](assets/console-connect-weknora-1280.png)

[当前版本实际接入方法](USER_MANUAL.md#换了电脑怎样找回已有记忆) · [测试场景](MEMORY_BOOTSTRAP_TESTS.md)

## 双击桌面 App 复测

适用于带「配对与授权测试」入口的 macOS 开发版。普通安装仍默认关闭此入口。**两款 App 各自完成一轮**，每轮只用同一个 App 打开的两个标签页。SQLite 使用临时库，WeKnora 使用模拟知识库。两边都使用本机回环服务和示例偏好，不会把测试授权写入真实客户端。

1. 双击 **OneMem SQLite**，在模式选择页点「配对与授权测试」。依次点「打开主机管理」和「打开新设备」。保留模式选择页，方便重新打开任一标签。
2. 在新设备页点「核对测试主机」。比对主机页显示的安装标识，确认一致后勾选并点「获取配对码」。测试地址已锁定，无需填写密钥。
3. 在主机页输入短码，点「核对该短码」，核对设备名并勾选确认，点「确认登记设备」。回到新设备页等待刷新，检查有效授权数为 0。
4. 在新设备页找到 Codex，点「申请读取」。回主机页点「刷新」和「核对并审批」，只选「先给结论，再列风险。」，点「批准只读授权」。
5. 新设备页自动领取授权，也可点「刷新申请状态」。点「试读」，应只显示刚才选中的一句。其他应用仍未授权。
6. 主机页点「刷新」，展开「设备与访问」下的设备，点「撤销」和「撤销应用授权」。新设备再次试读时应清除原文并提示授权不可用。
7. 双击 **OneMem WeKnora**，在它自己的主机和新设备页重复上述操作。请勿混用两个 App 的短码。模拟源用于检查授权流程，真实知识库的兼容性需要单独验证。

测试会话最长 1 小时。要从头再测，请在对应桌面 App 中按 Command + Q 退出后重新打开。仅关闭浏览器标签页会保留本次测试状态。如需检查真实记忆，回到原来的「只读查看」入口。

## 本机手动复测

适用于 `main` 的 `2f67220`。用一个终端模拟新设备，在浏览器里操作真实主机管理页。本次只启动本机回环 HTTP 服务和临时 SQLite，使用合成偏好与固定测试时钟。无需真实令牌、真实 Codex 账号或个人库。请只在自己的电脑上操作，勿分享浏览器完整地址或短码。

### 1. 启动测试主机

在 macOS 或 Linux 的仓库根目录执行整段命令。需要 Python 3.12、图形浏览器和本机回环端口。命令复用[仓库集成测试](../tests/test_connect_integration.py)，退出 Python 时关闭服务并清理临时目录。

```bash
python3.12 -B -i -c '
import sys, atexit, webbrowser
sys.path.insert(0, "tests")
import test_connect_integration as lab
t = lab.SQLiteIntegrationTests()
t.setUp()
atexit.register(t.doCleanups)
atexit.register(t.tearDown)
cfg = t.prepare_sqlite_host()
host = t.start_host(cfg)
owner = host.console
client = t.connector(host.port, "onemem")[0]
info = client.discover_host(lab.ORIGIN)["host"]
pair = client.start_pairing(lab.ORIGIN, "复测电脑", info["installation_id"])
print("本次短码", pair.user_code)
url = f"http://127.0.0.1:{owner.port}/#{owner.token}"
webbrowser.open(url)
def trial():
    try:
        result = client.trial("inst-codex-a")
        print(result["status"], [i["text"] for i in result["items"]])
    except lab.ConnectorFailure as exc:
        print(exc.code)
'
```

看到 `>>>` 后保留终端。若浏览器没有自动打开，在该提示符下输入 `webbrowser.open(url)` 重试。后续 Python 命令均在这个窗口输入。测试时间固定，页面的日期可能与今天不同。

### 2. 配对后检查零授权

在浏览器打开「接入与采集」，向下找到「新设备与访问」。在「设备登记」输入终端显示的短码，点「核对该短码」。核对设备名为「复测电脑」，勾选本人确认，再点「确认登记设备」。回终端执行以下两行。

```python
print(client.poll_pairing().active_grants)
request = client.request_grant("inst-codex-a", "Codex")
```

第一行应打印 `0`。第二行只提交应用申请，此时没有读取权限。

### 3. 只批准一句并试读

在「新设备与访问」点「刷新」。找到 Codex 的「应用读取申请」，点「核对并审批」，只选「先给结论，再列风险。」，保留 24 小时，点「批准只读授权」。回终端执行以下两行。

```python
issued = client.poll_grant(request.request_id)
trial()
```

应只看到 `ready ['先给结论，再列风险。']`。若出现称呼、其他偏好或项目内容，停止复测并记录异常。示例中的 Codex 只是测试应用名，试读不会启动模型。

### 4. 撤销后再次试读

在管理页点「刷新」，展开「设备与访问」下的「复测电脑」，对 Codex 点「撤销」，再点「撤销应用授权」。回终端执行一次 `trial()`，应显示 `grant_unavailable`，没有偏好正文。再次试读可能显示 `authorization_required`，因为连接器已移除失效凭据。输入 `exit()` 退出，关闭测试页。

如需验证故障恢复，在退出 Python 后于仓库根目录执行以下命令。它使用另一组临时库。两项均应通过，分别验证临时缺库不会新建空库、原库恢复可续读，以及同路径换库后旧授权被拒。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect_integration.py' -k test_missing_sqlite -k test_cross_process_same_path_replacement -v
```

身份解析期间换库、跨安装取消与全链路回归见[用户手册第 6 节](USER_MANUAL.md#复测新设备只读接入)。普通安装不提供上述临时入口。

## 复测排查

| 现象 | 怎么处理 |
| --- | --- |
| 找不到「新设备与访问」 | 确认浏览器打开的是本次测试自动启动的页面。常规桌面、固定管理页和锁定项目不会自动开放设备管理。 |
| 看不到 Codex 申请 | 先确认终端完成设备兑换，再执行一次申请命令并在管理页点「刷新」。不要在轮询前重复提交。 |
| 审批时提示预览已过期 | 重新打开申请并核对原文与期限，不沿用旧预览。 |
| 试读没有返回预期内容 | 区分 `partial`、`unavailable` 与授权失效，详见[结果说明](USER_MANUAL.md#复测新设备只读接入)。不要用全库凭据重试。 |
| 需要重新开始 | 在原终端执行 `exit()`，关闭旧页面，重新启动第 1 步。新服务会分配新端口和短码。 |

### 对照界面

以下是仓库中的示例截图。请核对本次终端显示的短码和设备名。截图中的设备、条目和审批状态可能不同。

![SQLite 主机上的应用审批](assets/console-connect-sqlite-approval.png)

![SQLite 主机上的只读试读](assets/console-connect-sqlite-trial.png)

### 其他接入方式

- **连接原库。** 先确认主机在线，再决定愿意分享的范围。只有本机 SQLite 时，新电脑上的空库不会自动取得旧内容。常规客户端配置见[换了电脑，怎样找回已有记忆](USER_MANUAL.md#换了电脑怎样找回已有记忆)。
- **验证 WeKnora。** 当前集成测试使用本机模拟服务，覆盖缺少原文、超时、恢复和读取中撤销。不要将真实知识库凭据填入上述测试。真实隔离环境仍待 FIX-03 验收。
- **查看历史方案。** 手机扫码、邀请、中继和自动加载的演示流程见[原型验收记录](MEMORY_BOOTSTRAP_TESTS.md#2-原型验收路径)。旧演示 HTML 未随当前主线提供。后续范围见[产品需求](MEMORY_BOOTSTRAP_PRD.md#分批交付顺序)。

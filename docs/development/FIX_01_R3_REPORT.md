# FIX-01-R3 第三轮授权安全复修报告

2026-12-17 · OneMem 1.1.0 · 分支 `codex/fix-01-auth-security`

**结论：FIX-01-R3 的实现、项目回归与外部脚本复测已完成，等待高级架构师独立复审；B1 仍不得发布。**
本轮只处理 `8733c6a` 复审退回的两个问题：默认进程内见证下的跨进程恢复，以及最终本地授权检查未遵守整体请求期限。未进入 FIX-02、FIX-03 或 B2，未推送、未合并、未发布。

## 1. 基线与提交

| 项目 | 值 |
| --- | --- |
| 复审基线 | `8733c6a0b010db00d523786a4261cf2d97eeac8a` |
| 本轮实现与测试提交 | `2f2b78d6d1b8c8abf5906935ecf821bdda943ef3` |
| 分支 | `codex/fix-01-auth-security`（未推送、未合并） |
| 实现差异 | `git diff 8733c6a0b010db00d523786a4261cf2d97eeac8a..2f2b78d6d1b8c8abf5906935ecf821bdda943ef3` |

复审交接文件来自只读工作树 `/Users/fanfan/.codex/worktrees/ddd7/OneMem/docs/development/`：
`FIX_01_R2_INDEPENDENT_REVIEW.md`、`review_fix01_r2.py`、`review_fix01.py`、`review_b1.py`。原始外部脚本未修改。

## 2. 根因

### 2.1 默认见证的当前代只存在于单进程

`ProcessContinuityWitness` 只保存在各自进程的内存中。文件锁会排序对状态文件和锚点的访问，但不会让进程 A 得知进程 B 已执行受控恢复。B 完成后，A 的内存见证仍指向旧代；只要还原旧状态和旧锚点，A 就会把旧快照当作当前代并接受旧应用凭据。

进程内见证无法与另一进程共享可信当前代，因此本轮采用显式拒绝：默认见证必须独占安装服务权。其他进程无法证明原服务已经停止或失去服务权时，不得执行恢复。

### 2.2 最终本地检查使用无期限阻塞锁

上一轮已把远端查询纳入同一个单调截止时间，但最终 `StateStore.read()` 和 `commit_delivery()` 仍使用无期限阻塞文件锁。远端目标查询返回后，如果另一个线程或进程持有状态写锁直到超过请求预算，读取方仍会等到锁释放并交付已经组装的正文。

`commit_delivery()` 返回后、socket 写出前也没有再次检查单调时钟。因此即使锁获取发生在期限内，序列化或调度跨越期限时仍可能继续发送正文。

## 3. 架构决策

### 3.1 安装服务权与见证模式

- 保留现有 `ContinuityWitness` 的 `observe` / `advance` / `replace` 接口，不强制新增 Redis、云服务或其他基础设施。
- 每个 `StateStore` 在有效状态操作前取得安装级 OS 文件锁 `connect-state.service.lock`，并在对象生命周期内保持：
  - 默认 `ProcessContinuityWitness` 使用独占服务权。同一安装同时只能有一个默认服务主体。
  - 注入外部可信见证时使用共享服务权。多个外部见证进程可以并行服务，但必须按契约注入同一个可信当前代见证。
  - 独占与共享锁基于同一个服务权文件，因此默认见证和外部见证模式不能同时存在，既保护正常服务混用，也阻断混合模式恢复。
- 默认服务权被占用时，另一进程读取或恢复返回 `ServiceOwnershipUnavailable`，其稳定错误码为 `service_ownership_unavailable`。该异常是 `StateRecoveryRequired` 的子类，继续保持旧调用方失败关闭语义。
- `reset_for_recovery()` 在读取目标、写入状态或更新见证前先取得服务权，再排除另一见证模式。拒绝路径不改写状态和锚点。
- 共享见证模式仍允许另一进程在同一外部见证下完成恢复；恢复后旧状态和锚点即使完整还原，也因外部见证记录的新 `state_id` 而返回 `StateRollbackDetected`。
- 默认服务显式 `close()` 时释放服务权并清除该进程内对应安装的当前代记录；重新打开含凭据的状态时必须重新证明连续性，不能凭已停止进程的旧内存重新接入。
- POSIX 使用 `flock` 的独占/共享锁；Windows 现有 `msvcrt` 路径使用独占锁作为保守降级，因此共享见证多进程并发在 Windows 上不会被放行，属于本环境未验证项。

### 3.2 最终本地检查与响应提交期限

- `StateStore._lock()` 接受整体单调截止时间，并在无法立即取得锁时按剩余时间轮询。超时抛出 `StateAccessTimeout`，不修改授权、设备、状态或锚点，也不把普通超时写成撤销或永久失效。
- `StateStore.read()`、`read_verified()` 和 `commit_delivery()` 接受显式或上下文期限；`commit_delivery()` 在取得锁后、校验前和校验后均检查单调时钟，保证通过交付栅栏的响应处在期限内。
- `GrantsService` 新增 `GrantVerificationUnavailable` 作为“本地无法确认授权”的基类：
  - `GrantTargetUnavailable` 保留原有目标不可用语义。
  - `GrantDeadlineExceeded` 表示状态锁或提交栅栏超过整体期限。
- 授权服务与策略层传递这两个临时不可核验异常，不把它们转换成 `AuthenticationError` 或 401。读方在整体期限内完成本地复核并确认撤销、到期或绑定变化时返回 401；若远端回调先提交真实撤销，但随后查询跨过截止时间，当前请求无法在期限内完成本地复核时丢弃正文，可返回 `unavailable` 零条，下一次请求重新鉴权为 401。
- `BootstrapService` 在任一次最终复核无法在期限内完成时丢弃已组装结果，返回 `unavailable`、空条目和空 `context_revision`。期限已到时不再等待记录读取事件。
- 受限 HTTP 处理器在初始认证、工具调用、最终复核、交付栅栏和提交后写出前分别处理期限：
  - 初始认证锁超时返回 503，不误报凭据失效。
  - 已建立会话的工具响应在任何最终核验超时后替换为无正文的 `unavailable`。
  - `commit_delivery()` 后、`_send_json_raw()` 前再次检查单调期限；过期时丢弃已序列化正文并发送无正文的 `unavailable`。
  - 所有状态锁、网络调用和 socket 写出边界保持分离，不扩大授权锁持有范围。

## 4. 改动文件

生产代码：

- `src/onemem_connect/state.py`
- `src/onemem_connect/grants.py`
- `src/onemem_connect/bootstrap.py`
- `src/onemem_connect/policy.py`
- `src/onemem_connect/__init__.py`
- `src/server.py`

测试：

- `tests/test_connect_state.py`
- `tests/test_connect_weknora.py`

文档：

- `docs/development/HANDOFF.md`
- `docs/development/FIX_01_R3_REPORT.md`

未修改 SQLite 业务读取、WeKnora 业务读取、配对/授权存储模型、默认启动开关、旧工具、依赖或生产配置，未访问真实用户记忆和密钥。

## 5. 新增测试与等价断言

项目测试由 398 项增加到 407 项，新增 9 项：

- `test_connect_state.py`（+6）
  - 存活默认服务拒绝另一进程的默认见证恢复，并验证错误码与状态/锚点字节不变。
  - 存活默认服务拒绝外部共享见证子进程恢复。
  - 存活共享见证服务拒绝默认见证进程恢复。
  - 同一外部见证允许存活对等进程受控恢复，恢复后旧凭据失败，还原旧状态和锚点返回 `StateRollbackDetected`。
  - 默认服务停止后，合法恢复成功；旧凭据失败；恢复期间还原旧快照被拒；恢复进程退出后再次打开旧快照仍为 `StateRecoveryRequired`。
  - 请求期限限制授权状态锁等待，超时不改变状态；交付栅栏在提交前检查期限。
- `test_connect_weknora.py`（+3）
  - 最后一次远端目标查询后等待状态写锁超过预算：200、`unavailable`、空条目、空版本、无正文，随后同一有效授权可重试成功。
  - 交付栅栏等待状态写锁超过预算：丢弃正文，随后同一有效授权可重试成功。
  - 响应已完成交付栅栏但提交前期限到期：不发送已序列化正文，返回无正文 `unavailable`，随后同一有效授权可重试成功。

上述断言替代的是 `review_fix01_r2.py` 中“默认见证子进程恢复必须成功”的旧预期。原脚本保持不变；新架构要求该场景返回 `ServiceOwnershipUnavailable`，而共享见证恢复继续成功。

## 6. 实际验证结果

| 命令 | 结果 |
| --- | --- |
| `python3.12 -B -m unittest discover -s tests -q` | Python 3.12.13：发现 407，通过 407，失败 0，错误 0，跳过 0，41.600 秒 |
| `/usr/bin/python3 -B -m unittest discover -s tests -q` | Python 3.9.6：发现 407，通过 405，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过），46.232 秒 |
| `python3.12 -I -B review_fix01.py "$PWD"` | 6/6 通过；期限用例 1.502 秒 |
| `python3.12 -I -B review_fix01.py "$PWD" --file-witness` | 6/6 通过；期限用例 1.503 秒 |
| `/usr/bin/python3 -I -B review_fix01.py "$PWD"` | Python 3.9.6：6/6 通过；期限用例 1.501 秒 |
| `/usr/bin/python3 -I -B review_fix01.py "$PWD" --file-witness` | Python 3.9.6：6/6 通过；期限用例 1.506 秒 |
| `python3.12 -I -B review_fix01_r2.py "$PWD"` | 5 项：4 通过，1 项预期失败；仅默认见证子进程恢复仍按旧契约要求成功；期限锁等待用例通过并返回 `unavailable` 零条 |
| `/usr/bin/python3 -I -B review_fix01_r2.py "$PWD"` | Python 3.9.6：同样 4 通过，1 项预期失败；期限锁等待用例通过 |
| `python3.12 -I -B review_b1.py "$PWD"` | 通过 2，失败 5，执行错误 0；5 项均为按范围保留的 FIX-02 |
| `python3.12 -B tests/project_brief_replay.py` | 正例 20/20，越界 0/20，边界 10/10 |
| `python3.12 -B tests/bootstrap_baseline.py` | 4/34/1004 条基线保持；首屏偏好标题 2/0/0，内部核验 `complete=true` |
| `git diff --check` | 通过，无输出 |

`review_fix01_r2.py` 的 4 项通过分别是：共享见证跨进程恢复、期限上下文清理、状态锁等待超时、目标故障时撤销优先。旧默认见证用例的唯一失败点是外部脚本把“子进程恢复成功”当作固定前提；项目新增的 `ServiceOwnershipTests` 对拒绝原因、状态未改写、合法恢复与旧授权不复活分别提供独立断言。

## 7. SQLite、WeKnora 和兼容性

- SQLite 绿色方案：临时 SQLite 库、只读快照、真实回环集成和跨进程测试随全量 407 项通过；SQLite schema 与业务数据路径未改动。
- WeKnora 蓝色方案：模拟传输与本地回环测试通过；原有锁外远端查询、目录—详情版本互证、目标不可用降级、交付顺序与撤销优先均保持通过。
- 未新增第三方依赖或外部基础设施；仅使用标准库和已有 OS 文件锁。
- `SCHEMA_VERSION`、`ANCHOR_VERSION` 和授权存储结构不变；新增的服务权锁文件只保存协调锁，不保存凭据或正文。
- 旧功能保持兼容，新功能仍默认关闭。

## 8. 未解决问题与风险

1. **等待独立架构复审**：本报告不构成复审通过，B1 仍不得发布。
2. **生产外部见证存储仍未选定**：本轮保留现有接口和共享模式契约，但不声称文件测试替身是生产级系统凭据或备份排除存储。所有共享见证进程必须注入同一个受信当前代见证。
3. **Windows 共享见证并发未验证**：Windows 保守使用独占服务锁，安全失败关闭但不会允许多个共享见证进程并行服务；真实跨平台验证仍属后续环境验收。
4. **FIX-02 五项失败继续保留**：同出口配对、正常轮询不失效、SQLite 原地恢复、试读不计应用读取、8 KiB 预算未修复或隐藏。
5. **FIX-03 环境与发行验证仍缺失**：真实 TLS、真实隔离 WeKnora、系统凭据、真实客户端/模型和发行制品未验证。
6. **响应提交边界**：提交后检查发生在 socket 写出前；一旦开始 socket 写出，已进入传输的字节仍按既有语义不可撤回。短响应网络写出不持有授权锁。

## 9. Token 实际消耗

- 缓存输入 Token：未知。
- 非缓存输入 Token：未知。
- 输出 Token：未知。
- 缓存命中率：未知。
- 实际费用：未知。

本环境未提供可读取的逐任务供应商计量或计费计数器；以上按实际情况记录为未知，不作估算，也未调用外部模型 API。

## 10. 停止点

FIX-01-R3 完成后停止，等待高级架构师独立复审。未经复审通过，不进入 FIX-02、FIX-03 或 B2，不推送、不合并、不发布。

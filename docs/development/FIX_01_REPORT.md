# FIX-01 授权安全与数据一致性修复报告

2026-12-17 · OneMem 1.1.0 · 修复分支 `codex/fix-01-auth-security`

**结论：FIX-01 的代码与回归测试已完成，等待高级架构师独立复审；B1 仍不得发布。**
本次只处理 FIX-01（问题 01、02、03、09），未实现 FIX-02、FIX-03、B2 或新增功能，未访问真实用户记忆、生产数据库、真实密钥或个人配置。

## 1. 修复前 Git 基线

| 项目 | 基线值 |
| --- | --- |
| 架构师审查基线 | `b6c423629ea75983197ca60e814ffd9a9a563f09` |
| 修复前分支 | `main`，跟踪 `origin/main` |
| 修复前工作区 | 干净，无未提交修改 |
| 独立审查交接文件 | 从只读工作树 `/Users/fanfan/.codex/worktrees/ddd7/OneMem/docs/development/` 读取 `T01_T09_INDEPENDENT_REVIEW.md` 与 `review_b1.py`；未修改该只读工作树 |
| 修复提交 | `33454ea64a276042ce05fe7ee3466a01a56ab995`（`codex/fix-01-auth-security`）；`dd4f038` 仅清理测试夹具末尾空白 |
| 复审代码差异 | `git diff b6c423629ea75983197ca60e814ffd9a9a563f09..HEAD`（实现提交为 `33454ea`，当前分支 HEAD 包含文档与空白清理） |

## 2. 每个问题的复现结果

所有复现均使用临时目录、合成数据、临时 SQLite 或本地模拟 WeKnora；未使用真实服务或个人数据。

| 问题 | 修复前复现 | 修复后观察 |
| --- | --- | --- |
| 01 整份快照恢复 | 在 `b6c4236` 的临时导出副本运行 `test_full_state_and_anchor_snapshot_restore_remains_release_blocker`，测试通过：该观察性测试明确断言撤销后同时恢复旧 `connect-state.json` 与 `rollback-anchor.json`，连接器试读再次为 `ready`。独立审查报告记录同一结果 | 修改后的 `test_full_state_and_anchor_snapshot_restore_is_rejected` 通过：重启后 `/host` 返回 503，旧应用令牌访问受限 MCP 返回 401，响应不含正文；`reset_for_recovery` 只能通过显式确认换新安装/目标并清空旧权限 |
| 02 最终目标核验期间撤销 | 修复前 `review_b1.py` 的 `Remote.test_last_check_revoke` 输出 `final KB check: 8 HTTP: 200 401 items: 1 status: ready`，断言失败：首次请求在最后一次目标查询返回后仍交付 1 条正文 | 修复后同一测试输出 `final KB check: 8 HTTP: 401 401 items: 0 status: None`，测试通过；撤销、设备撤销、过期、续期替换和绑定变更的独立回归均通过 |
| 03 WeKnora 原文变化 | 修复前 `review_b1.py` 的 `Remote.test_catalog_revision` 输出 `catalog recheck: ready old text: True`，断言失败 | 修复后输出 `catalog recheck: partial old text: False`，测试通过；独立项仍可读，变化项和依赖项不可读 |
| 09 远端请求占授权写锁 | 修复前用阻塞目标提供者线程复现，主线程调用授权撤销，结果为 `revoke_completed_while_target_blocked: False`（撤销被写锁阻塞） | 修复后同一复现输出 `revoke_completed_while_target_blocked: True`；新增授权、配对审批、WeKnora 远端阻塞期间的撤销、过期审批不提交回归均通过 |

## 3. 根因分析

### 01 整份快照恢复

- `StateStore._verify_anchor()` 只比较状态文件、独立锚点的安装/状态 ID、epoch 与摘要。
- 两个文件若同时回退到同一旧代，彼此仍相互吻合；纯本地文件不存在能够证明“这份旧副本不是当前代”的信息。
- 增加第三个同样位于快照内的文件不能解决该问题，因此没有采用本地文件兜底。

### 02 最后一次目标核验期间撤销

- `GrantsService.revalidate_grant()` 先读取本地状态快照，再调用可能阻塞的 `verify_target()`。
- 目标查询期间所有者撤销提交成功后，函数仍沿用查询前读取的快照并返回，导致服务器在撤销已完成时交付正文。
- `authenticate_app_token()`、`owner_trial_context()` 也存在同类“目标查询后不复读”窗口。

### 03 WeKnora 原文更新

- `WeKnoraMemorySource._scan_bound()` 的最终目录重枚举只比较文档 ID 顺序和 `total`。
- 同 ID、同数量下即使标题、正文、更新时间、归属或生命周期字段改变，也不会被识别；后续仍把旧详情集合标记为 `complete=True`。
- 若目录行既没有内联原文也没有可比较的版本/修订字段，则 ID 相同不足以证明原文未变化。

### 09 远端请求进入授权写锁

- `PairingService`、`GrantsService` 的 `mutate` 事务回调在持有独占状态锁时调用 `StateStore.verify_target_state()`。
- `WeKnoraTargetProvider` 的物理目标解析会执行远端 GET；阻塞时撤销事务无法取得写锁。
- 需要将可能阻塞的目标解析移到锁外，锁内只比较预先取得的不可变身份与候选状态。

## 4. 技术方案及架构决策

### 4.1 连续性见证（问题 01）

新增 `ContinuityWitness` 契约：

- `observe(state_id) -> Optional[int]`：读取备份域外的单调高水位 epoch。
- `advance(state_id, epoch) -> None`：提交后推进高水位；不得回退。
- 只传递不透明 `state_id` 与 epoch，不保存令牌、正文、目标物理身份或路径。

实现策略：

- `StateStore._commit()` 在状态与锚点完成原子写入和 `fsync` 后推进见证高水位；只有见证成功后写入才向调用方返回成功。
- `StateStore._read_locked()` 在锚点校验后比较见证高水位：见证高于状态 epoch 判定 `StateRollbackDetected`；见证缺失且状态含设备、授权、请求或历史时判定 `StateRecoveryRequired`，不返回旧权限。
- 默认 `ProcessContinuityWitness` 仅覆盖当前进程；新进程没有注入外部见证时对含凭据状态失败关闭。
- 测试只使用 `tests/connect_continuity_helpers.py` 中的 `FileContinuityWitness` 作为“备份域外单调服务”的替身，位于状态/锚点之外，不进入发行清单，不作为生产实现。
- 未擅自引入系统 Keychain、TPM、外部数据库或网络见证服务。生产环境应注入哪一种受保护单调存储，属于需要架构确认的部署决策；在确认前，没有见证的跨进程重启必须保持关闭。

取舍：

- 安全优先：无法证明连续性时拒绝受限读取，而不是返回可能已撤销的正文。
- 可用性影响：没有外部见证时，新进程不会自动延续旧授权；所有者需配置受信见证或走 `reset_for_recovery(confirm_rebind=True)` 换新身份并重新授权。
- 未改变状态文件 schema 版本、SQLite 绿色方案或 WeKnora 蓝色方案。

### 4.2 两次本地复核（问题 02）

`GrantsService.revalidate_grant()` 的顺序改为：

1. 读取本地快照，核对当前授权上下文。
2. 在状态锁外执行目标解析/核验。
3. 目标核验返回后重新读取本地快照，再核对设备、应用授权、授权请求、epoch、有效期、安装/目标 ID、绑定版本、清单 ID/版本、允许条目、能力与冻结审批项。

`authenticate_app_token()`、`owner_trial_context()` 同样在目标核验后复读。受限 MCP 在工具返回后和 HTTP 写出前分别复核，撤销、设备撤销、过期、续期替换或目标重绑先于最终复核完成时均返回 401，不交付正文。

### 4.3 目标身份锁外解析（问题 09）

- `StateStore` 新增 `capture_target_identity()`（锁外解析）和 `verify_resolved_target_state()`（锁内纯比较）。
- 配对与授权变更在进入 `mutate` 前取得不可变 `TargetIdentity`；事务锁内只比较该身份与当前候选状态；若期间 epoch 变化则以 `StateConflict` 重试并在新状态上重新做状态检查，过时审批不会提交。
- `WeKnoraTargetProvider.resolve_until(deadline)` 和 `StateStore.read_verified(deadline=...)` 把目标身份查询消耗纳入调用方的整体单调期限。

### 4.4 WeKnora 目录版本与原文一致性（问题 03）

- 对目录行做全字段规范 JSON 的 SHA-256 指纹，覆盖 ID、标题、归属、内联原文、更新时间、版本/修订/哈希与生命周期字段。
- 没有内联原文时，必须存在可识别的修订/版本证据；完全缺少版本证据时返回 `unavailable` 和零条。
- 最终目录保持 ID 序列与总数一致；同 ID 行指纹变化时重新取得其最终原文、重算生命周期，并把变化项及其受影响依赖标记为 `unverifiable`。
- 仅未被变化波及、且仍能独立核验的条目可以保留为 `partial`；无法证明扫描一致性时整组 `unavailable`、零条、`context_revision=null`。

## 5. 实际修改的文件

生产代码：

- `src/onemem_connect/state.py`
- `src/onemem_connect/grants.py`
- `src/onemem_connect/pairing.py`
- `src/onemem_connect/weknora_source.py`
- `src/onemem_connect/__init__.py`

测试与测试夹具：

- `tests/connect_continuity_helpers.py`（新增，仅测试）
- `tests/connect_integration_harness.py`
- `tests/test_connect_state.py`
- `tests/test_connect_pairing.py`
- `tests/test_connect_auth_grants.py`
- `tests/test_connect_weknora.py`
- `tests/test_connect_integration.py`

文档：

- `docs/development/HANDOFF.md`
- `docs/development/FIX_01_REPORT.md`（本文件）

## 6. 新增或修改的测试

新增 16 项自动化测试：

- `test_connect_state.py`（+3）：状态+锚点同时恢复；可信见证下正常重启保留记录；无可信见证的新进程失败关闭。
- `test_connect_auth_grants.py`（+6）：撤销应用后恢复旧快照；撤销设备后恢复旧快照；待审批请求恢复旧快照；正常重开保留合法授权；另一设备不受真实撤销影响；目标查询阻塞时撤销不被写锁阻塞。
- `test_connect_weknora.py`（+6）：最终目标核验期间撤销/过期/续期替换/绑定变更；目标查询阻塞期间撤销及时完成且过期审批不提交；最终目录同 ID 修改原文；归档/替代/范围/仅版本变化；缺少版本证据返回 unavailable；目标身份查询共享扫描期限。
- `test_connect_pairing.py`（+1）：目标查询阻塞期间所有者拒绝及时提交且旧批准不覆盖拒绝。

修改的原有测试：

- `test_connect_integration.py` 中原来记录已知缺陷的 `test_full_state_and_anchor_snapshot_restore_remains_release_blocker` 改为 `test_full_state_and_anchor_snapshot_restore_is_rejected`，说明原因是架构审核要求旧缺陷测试改为验证安全行为；断言由“旧授权复活为 ready”改为“状态回滚拒绝、旧令牌 401、无正文、控制台 503”。
- `test_connect_state.py`、`test_connect_pairing.py` 的跨进程并发测试注入仅测试用的备份域外连续性见证；未删除或弱化原并发、授权、隔离断言。

## 7. 修复前后测试结果对比

| 检查 | 修复前 | 修复后 |
| --- | --- | --- |
| Python 3.12 全量 unittest | 发现 372，通过 372，失败 0，跳过 0（34.001 秒） | 发现 388，通过 388，失败 0，跳过 0（34.646 秒） |
| Python 3.9 全量 unittest | 发现 372，通过 370，失败 0，跳过 2（`OK (skipped=2)`） | 发现 388，通过 386，失败 0，跳过 2（`OK (skipped=2)`，41.393 秒） |
| `review_b1.py` | 发现 7，通过 0，失败 7，执行错误 0 | 发现 7，通过 2，失败 5，执行错误 0 |
| `project_brief_replay.py` | 正例 20/20，越界 0/20，边界 10/10 | 正例 20/20，越界 0/20，边界 10/10 |
| `bootstrap_baseline.py` | 4/34/1004 条：偏好标题 2/0/0，个人标题 0/30/30，内部核验 4/34/3 且 complete=true | 4/34/1004 条：偏好标题 2/0/0，个人标题 0/30/30，内部核验 4/34/3 且 complete=true |
| `git diff --check` | 通过（无输出） | 通过（无输出） |

Python 3.9 的两项跳过均为既有 `tomllib` 条件跳过，不计为通过。

## 8. 全量测试实际发现数、通过数、失败数、跳过数

- Python 3.12.13，macOS arm64：发现 388，通过 388，失败 0，错误 0，跳过 0；耗时 34.646 秒。
- Python 3.9.6，macOS arm64：发现 388，通过 386，失败 0，错误 0，跳过 2；输出 `OK (skipped=2)`，耗时 41.393 秒。

## 9. 架构师独立测试的逐项结果

命令：`python3.12 -I -B /Users/fanfan/.codex/worktrees/ddd7/OneMem/docs/development/review_b1.py "$PWD"`

结果：发现 7，通过 2，失败 5，执行错误 0。

| 独立测试 | 所属问题 | 修复后结果 | 说明 |
| --- | --- | --- | --- |
| `Remote.test_catalog_revision` | FIX-01 / 03 | 通过 | `partial`，旧正文未返回，独立项保留 |
| `Remote.test_last_check_revoke` | FIX-01 / 02 | 通过 | 第一次和后续请求均 401，零条正文 |
| `Pairing.test_same_peer` | FIX-02 / 05 | 失败 | 同出口设备仍会取消另一待审/已批准请求；本次禁止提前处理 |
| `Pairing.test_normal_poll_does_not_invalidate_approval` | FIX-02 / 07 | 失败 | 正常轮询仍改写审批内容版本并返回 409；本次禁止提前处理 |
| `Local.test_in_place_restore` | FIX-02 / 06 | 失败 | SQLite 原地 backup 恢复逻辑库后旧凭据仍为 200；本次禁止提前处理 |
| `Trial.test_no_agent_read` | FIX-02 / 08 | 失败 | 向导试读仍推进 `last_agent_read_at`；本次禁止提前处理 |
| `Budget.test_full_result` | FIX-02 / 10 | 失败 | 完整 MCP result 为 8552 字节，超过 8192；本次禁止提前处理 |

上述 5 项失败均为 FIX-02 范围，已明确保留，未隐藏、未跳过，也未通过弱化断言处理。

## 10. SQLite 与 WeKnora 分别验证的结果

- SQLite 绿色方案：`test_connect_sqlite.py` 25/25 通过；`test_connect_integration.py` 使用真实临时 SQLite 文件和真实回环 HTTP 服务完成配对、授权、读取、撤销、重启与快照回滚拒绝。SQLite 业务库保持只读，未修改 schema 或数据。
- WeKnora 蓝色方案：`test_connect_weknora.py` 32/32 通过；目录版本/原文一致性、归档、替代、范围变化、版本变化、无版本证据、最终目标核验竞态均在内存模拟传输中通过；`test_connect_integration.py` 使用本地回环模拟 WeKnora 服务验证 HTTP 路径。
- 真实隔离 WeKnora：**未验证**。未连接任何真实实例，真实 API 的列表形状、排序稳定性、`updated_at` 行为与真实网络 P95 仍未知。
- SQLite/WeKnora 原有读取能力：两套适配器的既有测试、回放脚本和全量回归均通过；旧客户端和默认关闭路径未改动。

## 11. 兼容性、迁移和回退说明

- Python 3.9+：代码未使用 3.10+ 语法；Python 3.9.6 全量回归通过（2 项既有 `tomllib` 条件跳过）。
- 依赖：运行时仍仅使用标准库，未新增第三方依赖，未修改 `pyproject.toml`、Dockerfile 或桌面打包规则；新增测试夹具不进入发行包。
- 状态格式：`SCHEMA_VERSION`、`ANCHOR_VERSION` 未变化，不迁移已有字段；但没有连续性见证的既有含凭据状态在跨进程读取时会按 `StateRecoveryRequired` 失败关闭，这是安全行为变更，需要在部署时注入受信见证或显式执行受控恢复。
- 旧客户端：FIX-01 未修改旧 MCP 路由、旧工具、旧数据库、旧配置或默认关闭开关。
- 回退：可在不迁移状态格式的前提下回退到 `b6c4236`；回退会重新暴露本次修复的四个安全问题，因此回退只可用于故障处置，不得用于发布。受控恢复接口 `reset_for_recovery(confirm_rebind=True)` 继续是清空旧凭据的受信本地动作。

## 12. 尚未解决的问题及风险

1. **FIX-02 仍全部未处理**：正式入口接线、同出口配对、SQLite 原地恢复、轮询版本、试读事件、8 KiB 预算、授权内引用隔离等仍等待后续独立批次；本次未提前实现。
2. **FIX-03 环境与发行验证仍缺失**：真实 HTTPS/TLS、真实隔离 WeKnora、系统安全凭据存储、真实客户端/模型采用、wheel/Docker/桌面安装包及跨平台验证未执行。
3. **生产连续性见证存储尚未定型**：代码已提供 `ContinuityWitness` 边界并在无见证时失败关闭；生产采用何种备份域外单调存储（系统安全存储、硬件/平台服务或外部可信服务）需要架构确认，未擅自引入新的强制基础设施依赖。测试用的 `FileContinuityWitness` 仅是替身，不能替代生产级抗整机回滚能力。
4. **跨进程 CLI 需要接入同一受信见证**：当前 `owner.py` 的独立进程调用若要延续既有授权，需要部署层注入同一见证；在没有见证时会按设计失败关闭。正式入口统一注入属于 FIX-02/FIX-03 范围。
5. **远端真实时延与模型采用未测**：已有性能证据仍是回环模拟，不代表真实 WeKnora 或模型表现。
6. **最终复核与网络传输边界**：本次保证目标核验返回后、响应构造前复读本地状态，且不在授权写锁内等待远端或慢客户端；已交付到传输层的内容按规格不可追回。

## 13. 实际 Token 消耗、缓存命中及费用

- 缓存输入 Token：未知。
- 非缓存输入 Token：未知。
- 输出 Token：未知。
- 缓存命中率：未知。
- 实际费用：未知。

本运行环境没有可读取的逐任务供应商计量或计费计数器；未估算、未伪造用量。本次所有测试仅使用本地临时数据和模拟服务，未调用外部模型 API。

## 14. 提交版本及供独立复审的代码差异

- 审查基线：`b6c423629ea75983197ca60e814ffd9a9a563f09`
- 代码与测试修复提交：`33454ea64a276042ce05fe7ee3466a01a56ab995`
- 测试夹具空白清理：`dd4f038`
- 分支与提交：`codex/fix-01-auth-security`，未推送、未合并到 `main` 或发布分支
- 供独立复审的代码差异：

```bash
git diff b6c423629ea75983197ca60e814ffd9a9a563f09..HEAD
```

本次仅完成 FIX-01 并在此停止；等待高级架构师独立代码复审。未经复审通过，不进入 FIX-02/FIX-03，不发布，不合并到正式发布分支。

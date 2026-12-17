# FIX-01-R2 第二轮授权安全修复报告

2026-12-17 · OneMem 1.1.0 · 修复分支 `codex/fix-01-auth-security`

**结论：第二轮代码与回归测试完成，等待高级架构师再次独立复审；B1 仍不得发布。**
本轮只处理独立复审退回的五个问题，保留上一轮写锁修复、双后端兼容和 FIX-02 已知失败；未进入 FIX-02、FIX-03、B2，未合并到主分支或发布。

## 1. 基线与提交

| 项目 | 值 |
| --- | --- |
| 本轮复审基线 | `55eba81f8f8bfc56de75cb04788a34dfa8d95193`（FIX-01 首轮交付） |
| 原始架构审查基线 | `b6c423629ea75983197ca60e814ffd9a9a563f09` |
| 修复分支 | `codex/fix-01-auth-security`（未推送、未合并） |
| 本轮代码与测试提交 | `5a88dab88e8e93bde08f855655c53a4d80b427a7` |
| 本轮代码差异 | `git diff 55eba81f8f8bfc56de75cb04788a34dfa8d95193..5a88dab88e8e93bde08f855655c53a4d80b427a7` |
| 完整复审差异 | `git diff b6c423629ea75983197ca60e814ffd9a9a563f09..HEAD` |

复审文件来自只读工作树 `/Users/fanfan/.codex/worktrees/ddd7/OneMem/docs/development/`：
`FIX_01_INDEPENDENT_REVIEW.md`、`review_fix01.py`、`review_b1.py`。

## 2. 五个问题的修复前复现

在 `55eba81` 上分别运行 `review_fix01.py` 与 `review_fix01.py --file-witness`，两次均为 6 项中 1 项通过、5 项失败、执行错误 0。

| 问题 | 默认见证修复前 | 文件见证修复前 |
| --- | --- | --- |
| 01 受控恢复后还原旧安装 | 恢复换代后还原旧状态+锚点，旧应用得到 HTTP 200、`ready`、1 条正文 | 同左 |
| 02 最后本地快照后撤销 | 暂停后真实撤销完成，当前请求仍为 200、`ready`、1 条 | 同左 |
| 02 最后目标核验 503 | 最后一次 KB 身份查询返回 503，响应仍为 200、`ready`、1 条 | 同左 |
| 03 目录与详情矛盾 | 目录两次为 8 月版本、详情为 1 月版本，仍返回 200、`ready`、1 条 | 同左 |
| 09 整次请求期限 | 8 次身份查询约 1.847 秒，超过 1.5 秒预算及 0.1 秒调度容差 | 约 1.839 秒，同失败 |

## 3. 根因分析

### 01 受控恢复后旧代快照复活

- 首轮见证仅按 `state_id` 记录该身份的最高 epoch。
- `reset_for_recovery()` 生成新 `state_id` 后没有废止旧身份在见证中的“当前代”地位；旧安装最后一份状态与锚点仍能通过旧 ID 的 epoch 校验。
- 需要在见证中保存安装存储空间对应的唯一当前代 `(state_id, epoch)`，恢复换代时显式替换当前代。

### 02 最终本地快照与响应交付之间的撤销竞态

- `revalidate_grant()` 在目标核验后复读本地快照，但快照读锁在返回时已释放。
- 后续校验/序列化/发送前若撤销提交，旧结果仍可继续发送；再增加一次无锁快照读取只会移动竞态窗口。
- 撤销与“响应已承诺进入传输”的操作必须共享同一有序边界；边界内不能包含远端读取或慢客户端写出。

### 02 最后目标核验失败仍发送正文

- `revalidate_grant()` 捕获 `TargetIdentityUnavailable` 后直接忽略。
- 此时授权本地仍有效，但已组装的 `ready` 正文无法证明来自当前目标。
- 需要区分授权失效（401）与授权仍有效但目标不可核验（结构化 `unavailable`、零条、空版本）。

### 03 目录与详情版本相互矛盾

- 首轮分别验证了两次目录一致、两次详情一致，却没有交叉比较目录行与详情原件的共同版本证据。
- 同 ID、同正文但目录与详情的更新时间/修订字段冲突时，无法证明二者描述同一版本。
- 需要共享可比修订字段或内容摘要；无可比字段、值冲突时不得宣称核验完成。

### 09 多轮身份查询未共享整体期限

- 单个扫描入口收到截止时间，但认证、扫描前复核、目录回源、清单构建后复核和发送前复核各自重新获得默认 1.5 秒预算。
- 8 次查询累计可超过请求总预算。
- 需要从首个远端操作前建立单调绝对截止时间，并由认证、扫描、回源、复核和交付前检查共同使用剩余预算。

## 4. 修复方案

### 4.1 安装当前代与受控恢复（01）

- `ContinuityWitness` 改为按不可恢复的安装存储空间键（状态目录与锚点目录的域分离 SHA-256 命名空间）保存唯一当前代 `(state_id, epoch)`。
- `observe()` 返回当前代；正常提交只能在同一 `state_id` 上单调推进 epoch。
- `reset_for_recovery()` 通过 `replace()` 显式切换到新 `state_id`；旧代文件即使状态与锚点完全一致也因 `state_id` 不是当前代而返回 `StateRollbackDetected`。
- 初始 `initialize()` 要求见证为空；旧状态文件被删除后不能绕过恢复直接重建新代。
- 换代中途崩溃：状态/锚点先写完、见证更新失败时，后续读取按 `StateRollbackDetected` 失败关闭；所有者再次执行显式恢复可建立更新的代。
- 测试用 `FileContinuityWitness` 更新为 v2 契约，仅位于测试夹具、不进入发行包；生产见证选型仍待架构确认，没有擅自增加强制基础设施。

### 4.2 撤销与响应交付的统一有序边界（02）

- 新增 `StateStore.commit_delivery(validate)`：只持有与撤销相同的共享状态锁执行本地、有界授权校验；远端查询和 socket 写出都在锁外。
- 撤销使用独占状态锁。若撤销先提交，交付校验看到撤销/过期/绑定变化并丢弃正文；若交付校验先完成，则该响应已按顺序承诺进入传输，后续撤销不回滚已承诺的交付。
- 服务端先序列化响应，再调用 `commit_mcp_delivery()`，最后把已序列化字节写出；慢客户端不占用授权锁。
- 覆盖应用撤销、设备撤销、到期和另一合法设备正常读取。

### 4.3 目标不可核验与授权失效分离（02）

- 新增 `GrantTargetUnavailable`：仅当本地授权、设备、条目、版本和期限仍有效，但目标身份无法验证时抛出。
- 目标替换/绑定不符仍返回 401；目标暂时不可用或超时在受限 `memory_bootstrap` 中返回 HTTP 200、`status=unavailable`、`items=[]`、`context_revision=null`。
- `BootstrapService` 对应用读取返回空 `unavailable`；可信端试读保持既有 503 `target_unavailable` 语义。
- 服务端在最终复核目标不可用时替换已组装的 `memory_bootstrap` 结果，提交交付边界前仍复核本地授权；恢复目标后原有效授权可重试成功。

### 4.4 WeKnora 目录—详情共享版本证据（03）

- 提取统一版本证据：`updated_at`/修订/版本/哈希等字段、精确原文 SHA-256、受控身份字段。
- 目录行与详情必须至少有一个共同且可比的修订证据，并且所有共同身份/修订字段值一致；仅标题或 ID 相同不构成证明。
- 受影响的可选条目转为 `unverifiable` 且不输出；其他可独立证明的条目可继续 `partial`。
- 影响生命周期判断的非可选记录若版本冲突，整组返回 `unavailable` 零条。

### 4.5 整次请求共享截止时间（09）

- 新增 `onemem_connect.deadline`：使用 `ContextVar` 安装一个单调绝对截止时间。
- 受限 HTTP 请求在首个远端认证操作前建立预算；预算默认取清单提供者 `deadline_seconds`，可由运行时显式覆盖。
- `StateStore` 目标解析、`GrantsService` 认证/复核、`SourceManifestProvider`、`WeKnoraMemorySource` 和扫描内目标/回源请求全部取最早剩余期限。
- 到期后不再继续核验正文，响应转为 `unavailable` 零条；原授权写锁外查询约束保持不变。

## 5. 实际修改的文件

生产代码：

- `src/onemem_connect/deadline.py`（新增）
- `src/onemem_connect/state.py`
- `src/onemem_connect/grants.py`
- `src/onemem_connect/bootstrap.py`
- `src/onemem_connect/policy.py`
- `src/onemem_connect/weknora_source.py`
- `src/onemem_connect/__init__.py`
- `src/server.py`

测试：

- `tests/connect_continuity_helpers.py`
- `tests/test_connect_state.py`
- `tests/test_connect_auth_grants.py`
- `tests/test_connect_weknora.py`

文档：

- `docs/development/HANDOFF.md`
- `docs/development/FIX_01_R2_REPORT.md`

## 6. 新增与修改的测试

新增 10 项项目自动化测试（388 → 398）：

- `test_connect_state.py`（+5）：换代后恢复旧安装快照被拒；换代文件提交与见证更新之间崩溃失败关闭并可重试；损坏状态恢复后旧快照被拒；删除文件不能绕过显式恢复；交付提交与撤销共享有序锁。
- `test_connect_auth_grants.py`（+1）：受控恢复后旧应用、旧设备、待审批请求在旧快照恢复时均拒绝，新代正常重开保留。
- `test_connect_weknora.py`（+4）：目录/详情版本冲突（详情滞后、目录滞后、同版本、无共享字段）及独立项保留；整次请求共享期限；交付边界前应用/设备撤销和到期；最后目标 503 返回空 `unavailable` 且恢复后原授权可重试。

测试夹具更新：

- `FileContinuityWitness` 改为保存安装命名空间的当前代 `(state_id, epoch)`，并实现 `replace()`；仍只用于隔离测试。

## 7. 验证结果

| 命令 | 结果 |
| --- | --- |
| `python3.12 -B -m unittest discover -s tests -q` | 发现 398，通过 398，失败 0，跳过 0，耗时 34.594 秒 |
| `/usr/bin/python3 -B -m unittest discover -s tests -q` | Python 3.9.6：发现 398，通过 396，失败 0，跳过 2（`tomllib` 条件跳过），40.959 秒 |
| `python3.12 -B tests/project_brief_replay.py` | 正例 20/20，越界 0/20，边界 10/10 |
| `python3.12 -B tests/bootstrap_baseline.py` | 4/34/1004 条；偏好标题 2/0/0，个人标题 0/30/30，内部核验 4/34/3 且 `complete=true` |
| `python3.12 -I -B review_b1.py "$PWD"` | 7 项：通过 2，失败 5，执行错误 0；5 项均为 FIX-02 |
| `python3.12 -I -B review_fix01.py "$PWD"` | 6/6 通过；期限用例 1.508 秒，7 次查询后返回 `unavailable` 零条 |
| `python3.12 -I -B review_fix01.py "$PWD" --file-witness` | 6/6 通过；期限用例 1.503 秒，7 次查询后返回 `unavailable` 零条 |
| `/usr/bin/python3 -I -B review_fix01.py "$PWD"`（默认） | Python 3.9.6：6/6，期限 1.507 秒 |
| `/usr/bin/python3 -I -B review_fix01.py "$PWD" --file-witness` | Python 3.9.6：6/6，期限 1.507 秒 |
| `git diff --check` | 通过，无输出 |

## 8. 独立复审六项逐项结果

| 独立测试 | Python 3.12 默认见证 | Python 3.12 文件见证 | 修复后观察 |
| --- | --- | --- | --- |
| `test_revoke_then_restore_control` | 通过 | 通过 | 同代撤销后恢复双文件仍 401 |
| `test_recovery_then_restore_previous_installation` | 通过 | 通过 | 受控恢复后旧安装最后快照仍 401 |
| `test_revoke_after_final_snapshot_before_validation` | 通过 | 通过 | 撤销先提交，当前请求 401，零正文 |
| `test_last_target_unavailable` | 通过 | 通过 | 200、`unavailable`、零条、空版本、无正文 |
| `test_catalog_and_detail_disagree` | 通过 | 通过 | `partial` 或 `unavailable`，零条旧正文 |
| `test_end_to_end_provider_deadline` | 通过 | 通过 | 约 1.503–1.508 秒，预算 1.5 秒；超时返回 `unavailable` |

## 9. `review_b1.py` 回归结果

保持上一轮结果：7 项中发现 2 项通过、5 项失败、执行错误 0。

- 通过：`Remote.test_catalog_revision`、`Remote.test_last_check_revoke`。
- 仍失败且按指令保留：
  - `Pairing.test_same_peer`（FIX-02 / 05）
  - `Pairing.test_normal_poll_does_not_invalidate_approval`（FIX-02 / 07）
  - `Local.test_in_place_restore`（FIX-02 / 06）
  - `Trial.test_no_agent_read`（FIX-02 / 08）
  - `Budget.test_full_result`（FIX-02 / 10）

以上失败未隐藏、未跳过、未弱化断言，也未在本次提前修复。

## 10. SQLite / WeKnora 验证

- SQLite 绿色方案：真实临时库单测 25/25；真实回环 HTTP 集成验证正常重启、撤销、恢复换代和旧快照拒绝；SQLite schema 与业务数据未改动。
- WeKnora 蓝色方案：`test_connect_weknora.py` 36/36；内存模拟与本地回环集成验证目录/详情版本交叉证明、同 ID 变更、归档/替代、目标不可用、共享期限及写锁外查询。
- 真实隔离 WeKnora 未验证；真实 HTTPS/TLS、系统凭据、真实客户端与模型采用仍属于 FIX-03。

## 11. 兼容性、迁移和回退

- 运行时仍仅标准库，无新第三方依赖；Python 3.9.6 全量通过（2 项既有 `tomllib` 条件跳过）。
- `SCHEMA_VERSION` 与 `ANCHOR_VERSION` 不变，无状态文件迁移。
- `ContinuityWitness` 契约升级为“安装命名空间 → 当前 `(state_id, epoch)`”；首轮的测试替身已同步，项目正式启动尚未注入该功能，B1 仍默认关闭。
- 没有生产级外部单调见证时，跨进程重启面对含凭据状态继续失败关闭；这仍是需要架构确认的部署决策，未擅自引入 Keychain、TPM 或外部服务依赖。
- 回退到 `55eba81` 或 `b6c4236` 会重新暴露对应安全问题，不得作为发布回退方案。

## 12. 未解决问题与风险

1. **生产连续性见证存储选型未定**：当前只定义契约并在无受信见证时失败关闭；测试文件替身不提供整机快照级抗回滚保证，生产部署需架构批准具体安全存储。
2. **FIX-02 仍全部保留**：正式入口、同出口配对、SQLite 原地恢复、轮询审批版本、试读事件、8 KiB 预算、引用隔离尚未修复。
3. **FIX-03 环境与发行验证仍缺失**：真实 TLS、真实隔离 WeKnora、系统安全凭据、真实客户端/模型、wheel/Docker/跨平台安装包未验证。
4. **真实 WeKnora 版本字段语义未实测**：当前按目录与详情共同可比的更新时间/版本/内容摘要判断；真实 API 的字段稳定性和时延需隔离实例确认。
5. **期限验收为模拟传输测量**：1.5 秒整体期限在本机模拟中通过，不代表真实远端 P95。
6. **交付边界语义**：撤销与响应交付通过共享锁建立顺序；一旦响应已通过交付边界进入传输，按 SPEC 已交付内容不可撤回。

## 13. 实际 Token 消耗、缓存命中及费用

- 缓存输入 Token：未知。
- 非缓存输入 Token：未知。
- 输出 Token：未知。
- 缓存命中率：未知。
- 实际费用：未知。

本环境没有可读取的逐任务供应商计量或计费计数器，未估算、未伪造；未调用外部模型 API。

## 14. 提交版本与复审差异

- 上一轮审查版本：`55eba81f8f8bfc56de75cb04788a34dfa8d95193`
- 本轮代码与测试提交：`5a88dab88e8e93bde08f855655c53a4d80b427a7`
- 分支：`codex/fix-01-auth-security`（未推送、未合并）
- 本轮实现差异：

```bash
git diff 55eba81f8f8bfc56de75cb04788a34dfa8d95193..5a88dab88e8e93bde08f855655c53a4d80b427a7
```

- 完整独立复审差异：

```bash
git diff b6c423629ea75983197ca60e814ffd9a9a563f09..HEAD
```

本次仅完成 FIX-01-R2 并在此停止，等待高级架构师再次独立复审。未经复审通过，不进入 FIX-02/FIX-03，不发布、不合并到主分支或正式发布分支。

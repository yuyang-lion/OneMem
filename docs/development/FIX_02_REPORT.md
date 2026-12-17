# FIX-02 配对隔离、SQLite 代次、试读事件与响应预算修复报告

2026-12-17 · OneMem 1.1.0 · 分支 `codex/fix-01-auth-security`

**结论：FIX-02 的原五项独立失败均已修复并通过双版本回归，等待高级架构师独立复审；B1 仍不得发布。**
本轮以 FIX-01 正式通过版本 `5d153b4` 为基线，只处理原独立审查中的问题 05、06、07、08、10。FIX-01 的安装权威机制、问题 09 的交付顺序与整体期限设计保持不变；未进入 FIX-03 或 B2，未推送、未合并、未发布。

> **FIX-02 最终验收（2026-12-18）**：高级架构师已正式通过 FIX-02-R5，最后一项 P1 关闭、未发现新的阻塞性问题。FIX-02 已结项，允许进入 FIX-03；三项技术债维持后续维护裁决，B1 正式发布仍等待 FIX-03。实现与验收记录见 [FIX-02-R5 单项收尾整改报告](FIX_02_R5_REPORT.md) 和 `HANDOFF.md`；本文保留初版历史记录。

## 1. 基线与提交

| 项目 | 值 |
| --- | --- |
| 本轮基线 | `5d153b42b1e1fe1ac0dfe3c146d88d145c0552f3` |
| 本轮实现与测试提交 | `1b757ef9121659c472b72810a207419e3d2ad64f` |
| 分支 | `codex/fix-01-auth-security`（未推送、未合并） |
| 实现差异 | `git diff 5d153b42b1e1fe1ac0dfe3c146d88d145c0552f3..1b757ef9121659c472b72810a207419e3d2ad64f` |

## 2. 修复前失败基线

在 `5d153b4` 上原样运行 `review_b1.py`：7 项中只有 `Remote.test_catalog_revision` 与 `Remote.test_last_check_revoke` 通过，其余 5 项失败，精确对应本轮五项任务。

| 编号 | 独立失败 | 修复前观察 |
| --- | --- | --- |
| 05 同出口设备互相取消 | `Pairing.test_same_peer` | 同 IP 不同端口的 B 新建申请取消了 A 已批准但尚未领取的请求 |
| 07 正常轮询使审批失效 | `Pairing.test_normal_poll_does_not_invalidate_approval` | 正常轮询 202 改写了审批视图版本，随后批准返回 409 |
| 06 SQLite 原地恢复 | `Local.test_in_place_restore` | 另一逻辑库经 SQLite backup 恢复到同一 inode 后，旧凭据仍为 200 |
| 08 试读误记为 Agent 读取 | `Trial.test_no_agent_read` | 只运行连接器向导试读，`last_agent_read_at` 已被写入 |
| 10 完整工具结果超预算 | `Budget.test_full_result` | MCP `result` 完整序列化 8552 字节，超过 8192 |

## 3. 修复方案

### 3.1 问题 05：区分连接归属与 IP 限流来源

- 默认 `ConnectRuntime.source_for()` 现在把客户端端点和端口编码为连接来源，例如 `https-peer:192.0.2.10:7010`。同 IP 不同端口代表不同连接，不再互相取消待领取申请。
- 新增 `rate_source_for()` 返回不含端口的 IP 来源。`ControlRequest` 新增可选 `rate_source`，由服务端与连接来源一起传入控制层。
- 配对记录同时保存：
  - `source_digest`：连接来源摘要，用于“同一连接重发替换旧申请”的归属判断；
  - `rate_source_digest`：IP 来源摘要，用于创建与轮询限流，并用于持有私有 `device_code` 的兑换/取消复核。
- 因此 NAT 下两个不同端口可以独立配对，创建/轮询限流仍按同一出口 IP 计算；同一连接来源重发仍取消并替换旧申请。
- 旧配对记录缺少 `rate_source_digest` 时回退使用原 `source_digest`，保持升级兼容。
- 注入自定义 `source_resolver` 时，连接来源与限流来源继续使用同一受信解析结果。

### 3.2 问题 07：轮询元数据不推进审批版本

- 待审批请求的正常 202 轮询只更新 `last_polled_at`、轮询限流槽位和全局状态 epoch，不再改写请求记录的 `updated_epoch`。
- 所有者预览的乐观版本继续来自请求的审批记录版本，普通轮询不会使它过期。
- 真正改变审批内容或状态的操作仍推进版本：批准、拒绝、取消、过期、消费、目标换绑和上游替换。
- 旧预览仍会因实际状态变化返回 409；测试新增了“同来源新申请取消旧请求后，用旧预览批准返回 409”的对照。

### 3.3 问题 06：SQLite 持久数据库代次

- `SQLiteBackend._init_schema()` 在每个数据库首次初始化时，把标准 SQLite 头部的 `application_id` 与 `user_version` 两个 31 位字段设置为随机非零代次值；已有非零字段保持不动。
- 代次写入后执行一次 WAL checkpoint，确保数据库主文件头在服务开始绑定前持久可见。
- `sqlite_target_identity()` 在原有路径、设备号、inode、出生时间之外，只读读取 SQLite 文件头的前 100 字节，并把两个代次字段加入物理身份摘要。
- 普通业务行更新不会改变这两个头字段，因此不会误判换库。
- SQLite `backup` 将另一逻辑库写回同一 inode 时会复制其不同的头代次，目标摘要随之变化；现有 `TargetReplaced` 流程会拒绝旧应用凭据、待审批准和试读，直到所有者显式重绑并重新授权。
- 目标解析和记忆读取继续保持只读；未修改业务表、业务行或扫描只读连接数量。

### 3.4 问题 08：连接器向导试读事件分离

- `Connector.trial()` 只在最终 `tools/call` 请求上添加 `X-OneMem-Request-Kind: trial` 请求头。
- 受限 MCP 处理器把该值映射为冻结 `RestrictedSession.trial=True`。策略层通过上下文变量为该次工具调用选择 `bootstrap.trial`，普通 Agent/应用中继仍记录 `bootstrap.call`。
- `BootstrapService.handle_tool()` 从当前请求上下文读取事件类型；所有者直接试读仍明确记录 `bootstrap.trial`。
- `OwnerService.device_detail()` 的 `last_agent_read_at` 继续只汇总成功的 `bootstrap.call`，因此向导试读不会推进该时间。可信端展示文案仍按“最近应用请求/最近应用读取”描述，不声称模型已采用。
- 该请求头只影响观测事件，不提供权限或身份；旧客户端不发送该头时继续按普通应用工具调用记录。

### 3.5 问题 10：按最终 MCP 工具结果执行 8 KiB 预算

- `bootstrap._response_bytes()` 不再只计量内部 bootstrap 结果，而是构建策略层最终返回的 MCP `result`：
  - `content[0].text` 中的缩进 JSON；
  - 重复承载同一结果的 `structuredContent`。
- 同时检查紧凑和缩进序列化大小；超过 `BOOTSTRAP_MAX_SERIALIZED_BYTES=8192` 时，从末尾按整条移除记忆项，重新计算 `status`、覆盖原因和 `context_revision`。
- 不截断句子、不修改条目正文；转义字符和多字节内容按最终 UTF-8 字节计量。

## 4. 改动文件

生产代码：

- `src/onemem_connect/bootstrap.py`
- `src/onemem_connect/connector.py`
- `src/onemem_connect/control.py`
- `src/onemem_connect/pairing.py`
- `src/onemem_connect/policy.py`
- `src/onemem_connect/sqlite_source.py`
- `src/server.py`

测试：

- `tests/test_connect_pairing.py`
- `tests/test_connect_sqlite.py`
- `tests/test_connect_bootstrap.py`
- `tests/test_connect_client.py`
- `tests/test_connect_integration.py`

文档：

- `docs/development/HANDOFF.md`
- `docs/development/FIX_02_REPORT.md`

FIX-01 的 `state.py` 权威实现、问题 09 的交付与期限路径、SQLite 业务表、WeKnora 读取实现、默认关闭状态和依赖均未修改。

## 5. 项目回归覆盖

项目测试由 424 项增加到 426 项，并更新了受语义变更影响的既有断言：

1. `test_connect_pairing.py`
   - 默认来源解析区分同 IP 不同端口，但 IP 限流来源相同；
   - 同 IP 不同端口的第二设备不取消已批准请求；
   - 同一 IP 的多个连接共享 6 次创建限流；
   - 正常轮询不使待审批预览版本失效；
   - 同来源替换等真实状态变化仍使旧预览返回 409。
2. `test_connect_sqlite.py`
   - 物理身份包含 SQLite 头部的数据库代次字段；
   - 原地 backup 恢复改变代次，旧应用令牌 401，待审批准与试读失效；
   - 正常业务写入不改变代次，原有用例继续通过。
3. `test_connect_bootstrap.py`
   - 完整 MCP `result`、文本表示和结构化结果同时不超过 8192 字节；
   - 预算裁剪仍按整条执行并重算版本。
4. `test_connect_client.py`
   - 连接器向导试读发送 trial 标记；
   - 服务端记录 `bootstrap.trial` 而非 `bootstrap.call`；
   - `last_agent_read_at` 保持空。
5. `test_connect_integration.py`
   - 真实回环完整流程分别产生应用工具调用与可信端试读事件；
   - 配对、授权、SQLite/WeKnora、重启、撤销与隐藏内容断言保持。

## 6. 实际验证结果

| 命令 | 结果 |
| --- | --- |
| `python3.12 -B -m unittest discover -s tests -q` | Python 3.12.13：发现 426，通过 426，失败 0，错误 0，跳过 0，42.127 秒 |
| `/usr/bin/python3 -B -m unittest discover -s tests -q` | Python 3.9.6：发现 426，通过 424，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过），49.816 秒 |
| `python3.12 -I -B review_b1.py "$PWD"` | 7/7 通过 |
| `/usr/bin/python3 -I -B review_b1.py "$PWD"` | Python 3.9.6：7/7 通过 |
| `python3.12 -I -B review_fix01_r6.py "$PWD"` | 5/6；唯一失败是已获架构师记录放行的 P2-01 派生时序技术债 |
| `/usr/bin/python3 -I -B review_fix01_r6.py "$PWD"` | Python 3.9.6：同样 5/6，唯一失败为同一 P2-01 |
| `review_fix01_r5.py` | 两版本均 8/8 |
| `review_fix01_r4.py` | 两版本均 5/5 |
| `review_fix01_r3.py` | 两版本均 5/5 |
| `review_fix01_r2.py` | 两版本均 4/5；唯一失败仍为已接受等价验收的旧恢复前提；期限约 1.503–1.504 秒 |
| `review_fix01.py` 默认/文件见证 | Python 3.12 与 3.9.6 四次均 6/6 |
| `python3.12 -B tests/project_brief_replay.py` | 正例 20/20，越界 0/20，边界 10/10 |
| `python3.12 -B tests/bootstrap_baseline.py` | 4/34/1004 条；首屏偏好标题 2/0/0；内部核验 `complete=true` |
| `git diff --check` | 通过，无输出 |

## 7. 兼容性、迁移与回退

- FIX-01 的权威文件 v2、固定见证模式、PID 租约隔离、并发读取和权限契约未修改。
- `PairingService` 新参数均为可选，旧调用方和旧状态记录继续可用；旧记录没有 `rate_source_digest` 时回退到原来源摘要。
- SQLite 业务 schema 与业务行不变。首次启动 FIX-02 后端时会为头部代次为零的既有库补写随机 `application_id`/`user_version`，原绑定因此改变并要求重新授权，属于失败关闭迁移。
- 连接器新 trial 头是可选的；旧连接器继续发送普通工具调用并记录为 `bootstrap.call`。
- 8 KiB 预算现在按最终 MCP 工具结果计量，可能比旧实现提前移除少量末尾条目；这是规范口径收紧。
- 回退到 `5d153b4` 会重新暴露问题 05、06、07、08、10，不得作为发布回退。功能仍默认关闭，回退产品行为应保持新入口不注入/关闭并保留旧业务路径。

## 8. 已承接的维护技术债

架构师在 FIX-01-R6 复审中记录的 P2-01 保持未处理：

- 特定时序下，若宿主在实例锁持有期间派生进程，且子进程使用继承实例，目录权限守卫可能先尝试获取继承的实例锁并等待。
- 该问题无越权、旧授权复活或数据泄露；常规派生隔离测试通过，默认启动路径未发现该调用模型。
- 按架构师指令登记为后续维护技术债，不阻断 FIX-02。后续应将 PID 判断前移到任何可能继承的实例锁之前。

## 9. 未解决问题与风险

1. **等待独立架构复审**：本报告不构成 FIX-02 通过，B1 仍不得发布。
2. **P2-01 派生进程锁等待技术债**：按批准范围保留。
3. **SQLite 头代次采用两个 31 位字段**：用于识别独立逻辑库与原位备份恢复，不是认证秘密；普通更新不改变，已有非零字段不覆盖。
4. **生产级外部见证、整机快照绝对单调性、Windows 实机**仍未解决。
5. **FIX-03 未进入**：真实 TLS、真实隔离 WeKnora、系统凭据、真实客户端/模型和发行制品仍未验证。

## 10. Token 实际消耗

- 缓存输入 Token：未知。
- 非缓存输入 Token：未知。
- 输出 Token：未知。
- 缓存命中率：未知。
- 实际费用：未知。

本环境未提供可读取的逐任务供应商计量或计费计数器；以上按实际情况记录为未知，不作估算，也未调用外部模型 API。

## 11. 停止点

FIX-02 完成后停止，等待高级架构师独立复审。未经复审通过，不进入 FIX-03 或 B2，不推送、不合并、不发布。

# FIX-02-R2 有限整改报告

2026-12-17 · OneMem 1.1.0 · 分支 `codex/fix-01-auth-security`

**结论：FIX-02-R1 复审退回的三项问题已有限整改，并通过 Python 3.12 / Python 3.9 全量回归与独立复审脚本复验；等待高级架构师再次独立复审，B1 仍不得发布。**

> **FIX-02-R3 更新**：R2 独立复审确认私有代次表校验关闭，但并发扫描、取消状态机及两项 P2 仍需整改；当前实现与验收以 [FIX-02-R3 有限整改报告](FIX_02_R3_REPORT.md) 为准。本文保留 R2 历史记录，并修正 Python 3.9 统计口径。

本轮只处理 P1-A（SQLite 已确认换库后的持续失效与历史恢复边界）、P1-B（配对取消的严格终态确认）和 P2（SQLite 私有代次表结构校验）。随机代次、只读事务快照、配对归属隔离、审批版本、试读事件、8 KiB 预算及 FIX-01 权威机制保持不变；未进入 FIX-03，未推送、未合并、未发布。

## 1. P1-A：已确认目标失效持续生效

### 1.1 私有授权状态中的持久失效标记

- 目标行观察和失效状态保存在连接私有状态的现有 `requests` 扩展命名空间 `_target_lifecycle` 中，不改变顶层状态 schema 版本，也不写业务数据库。
- 记录绑定到当前 `target_id`、`binding_version`、目标物理摘要和 scope；其中仅保存目标元数据、时间、计数和不透明 SHA-256 指纹，不保存正文、搜索词或路径。
- 任一受信路径确认 `TargetReplaced` 后，先在授权状态锁内原子提交 `invalidated_at` 与原因，再向调用方返回失败。覆盖 `read_verified()`、令牌认证、可信端试读、待审批预览以及授权写事务中的目标核验。
- 失效标记持久化后，旧物理代次再次出现不会重新满足绑定条件；应用读取继续返回 401，旧试读与审批被拒绝，显式撤销仍可执行。所有者只有调用受信本地 `rebind_target()` 才能轮换目标 ID/绑定版本并清除旧授权、请求与观察记录。
- 同一安装进程重启或重新打开 `StateStore` 后，失效标记仍从私有状态加载；跨进程重启路径由完整集成测试覆盖。

### 1.2 同库历史恢复的有限自动识别

- 受限 SQLite 读取仍只执行 `mode=ro`、`PRAGMA query_only=ON` 的同一个只读事务。除该 scope 的业务行外，只在事务内读取 `docs` 的物理行数，用于区分“同 ID 正常改写/回退”和“物理行被删除后再出现”。
- 源为每行计算不透明身份指纹与内容指纹，并保存已观察到的当前行集合。只有数据库总行数下降、某个已观察行随之消失时，才把该行身份及内容指纹放入有限墓碑集合；之后相同身份与相同内容重新出现即判定为历史恢复，持久化失效状态并拒绝返回。
- 正常业务写入保持同一行身份，即使内容暂时变为不可映射片段、随后改回原值，也不会生成墓碑或误撤销授权。
- 观察记录带单调 `observation_revision`。并发读取中较晚提交的新快照若已写入，较旧的只读快照不会反向覆盖或触发误判。

### 1.3 恢复边界与受控换绑

以下情况不会自动认定为换库，保持原有可用性或要求所有者受控重绑：

- 目标文件暂时缺失、不可读或失败关闭：只返回 `target_unavailable` / `unavailable`，不写失效标记；同一文件和代次恢复后，原有效授权可继续使用。
- 同一逻辑库中仅把仍存在的行改成旧内容，没有观察到物理行先消失：可能与正常编辑回退完全不可区分，不自动撤销。知悉做过历史备份恢复的所有者必须执行 `rebind_target()`，即使物理代次相同也会产生新目标 ID/绑定版本并清空旧授权。
- 行内容被观察到后，在两次扫描之间同时发生删除与插入并保持总行数不变；或观察行数超过 1024 行、墓碑超过 512 条后的更早记录：自动判断不完整，同样以受控换绑为恢复入口。
- 同时恢复连接状态、回滚锚点与外部连续性见证的整份备份不在本地协议的绝对单调性承诺内；该边界仍依赖受保护外部见证或 `reset_for_recovery(confirm_rebind=True)`。

## 2. P1-B：取消终态严格确认

- `cancel_pairing()` 与 `cancel_grant()` 只在 HTTP `204` 且响应体为空时视为取消失败确认成功；`202`、`200`、携带 JSON 的 `204` 均不是确认。
- 错误响应只有在 HTTP 状态、协议错误码和原 `request_id` 三者都匹配时才视为对应请求的明确终态：
  - 配对：`403 pairing_denied`、`410 pairing_expired/pairing_cancelled/pairing_consumed`、`404 pairing_not_found`；
  - 应用授权：相应的 `grant_denied`、`grant_expired/grant_cancelled/grant_consumed`、`grant_request_not_found/grant_not_found`。
- 空响应 `403` 不再被推断为 `pairing_denied`，改为不可确认响应；`401`、`503`、`202`、缺协议码或 `request_id` 不匹配均保留原本地请求与私有重试凭据。
- `start_pairing()` 不再按错误码自行决定重发，只检查本地原请求是否确实已被 `cancel_pairing()` 清除；未清除就原样上抛，不调用新申请创建接口。

## 3. P2：SQLite 私有代次表结构可信性

- 受限目标解析和普通 `SQLiteBackend` 启动均通过 `main.sqlite_schema` 验证 `_onemem_target_identity` 是唯一普通表，而非同名视图或其他对象。
- 校验精确列定义、顺序与类型：`singleton INTEGER` 主键、`generation TEXT NOT NULL`；同时校验规范化 DDL 中的单例主键及 `CHECK(singleton = 1)` 约束。
- 拒绝附着在该表上的索引或触发器；查询使用 `main.` 限定，避免临时 schema 中同名对象遮蔽。
- 任一结构、约束或元数据行不符合预期时，两处入口都失败关闭，不覆盖、不修复。

## 4. 改动文件

- 生产代码：`src/onemem_connect/state.py`、`sqlite_source.py`、`grants.py`、`connector.py`、`src/server.py`
- 测试：`tests/test_connect_state.py`、`test_connect_sqlite.py`、`test_connect_client.py`、`test_connect_auth_grants.py`
- 文档：本报告、`FIX_02_REPORT.md`、`HANDOFF.md`

## 5. 回归覆盖

- 目标替换：A → B → A、重开状态存储、旧应用令牌、旧审批、试读、显式撤销、正常业务写入与受控重绑。
- 同库恢复：删除已观察授权行后恢复旧备份会持续失效；普通编辑与改回原值仍可用；数据库暂时移走再恢复不会误作废。
- 取消响应：`202`、空 `403`、错 `request_id` 的 `410`、`401`、`503`、真实拒绝终态、取消已提交但 `204` 丢失后重试。
- 私有代次表：同名视图、缺 `CHECK` 约束、非法行值及正常表结构重开。

## 6. 实际验证结果

| 检查 | 结果 |
| --- | --- |
| `python3.12 -B -m unittest discover -s tests -q` | 437/437 通过，0 失败、0 错误、0 跳过（43.418 秒） |
| `/usr/bin/python3 -B -m unittest discover -s tests -q` | Python 3.9.6：发现 437，通过 435，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，49.966 秒） |
| `review_fix02_r1.py` Python 3.12 / 3.9.6 | 均 13/13 通过 |
| `review_fix02.py` Python 3.12 / 3.9.6 | 均 10/10 通过 |
| `review_fix01_r4.py` / `review_fix01_r5.py` | 两版本均 5/5、8/8 |
| `review_fix01_r6.py` | 两版本保持 5/6；唯一失败仍为已记录放行的 P2-01 |
| `py_compile` | 两版本通过 |
| `git diff --check` | 通过 |

## 7. 停止点

等待高级架构师独立复审；通过前不进入 FIX-03，不推送、不合并、不发布。

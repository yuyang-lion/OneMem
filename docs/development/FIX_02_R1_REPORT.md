# FIX-02-R1 有限整改报告

2026-12-17 · OneMem 1.1.0 · 分支 `codex/fix-01-auth-security`

**结论：FIX-02 的两项 P1 已完成有限整改并通过 Python 3.12 / Python 3.9 全量回归及独立复审脚本复验，等待高级架构师再次独立复审；B1 仍不得发布。**
本轮基线为 `fd49fec`。只处理高级架构师复审退回的 P1-A（问题 06）与 P1-B（问题 05），同步 409/410 与启动迁移语义。问题 07、08、09、10、FIX-01 权威机制、受限路由默认关闭及已放行的 P2-01 技术债均未改变；未进入 FIX-03 或 B2，未推送、未合并、未发布。

## 1. R1-01：SQLite 已提交逻辑代次与迁移

### 可信代次来源

- `SQLiteBackend._init_schema()` 在正常 SQLite 后端启动时维护私有表 `_onemem_target_identity(singleton, generation)`。`singleton` 固定为 1；`generation` 为首次创建时生成的 64 位随机十六进制值。
- 已有有效记录保持不变，因此重启和普通业务写入、归档、更新均不会改变目标身份。
- 两个独立旧库即使预先写入相同的非零 `application_id` 与 `user_version`，正常后端首次启动后也各自获得独立随机代次。
- 现有表为空时并发启动使用 `INSERT OR IGNORE`；表结构、行数、单例行值或代次格式不可信时，后端启动与目标解析均失败关闭，不覆盖、不修复。

### SQLite 事务内一致验证

- `sqlite_target_identity()` 不再读取主文件头作为代次。它通过 `mode=ro` 只读 SQLite 连接执行 `PRAGMA query_only=ON` 和只读事务，从 `_onemem_target_identity` 读取当前已提交代次，再与规范化路径、设备号、inode 和可用出生时间组成目标身份。
- 因此 WAL 中已提交的 backup 恢复在目标写连接仍保持打开时就可见；旧绑定无需等待连接关闭即可识别为 `TargetReplaced`。
- `SQLiteMemorySource` 把代次校验与 `docs` 业务行读取放在同一个只读事务和同一个连接中。校验失配、缺身份元数据或格式异常均不会读取正文；整个受限读取过程不创建表、不写入、不 checkpoint、不触发迁移。
- 扫描结束后仍检查路径的 dev/inode 未变化；业务更新在既有快照隔离语义下不会误换代，下一次扫描读取新的已提交业务内容。

### 既有库迁移与失败关闭

- 受限记忆读取永远不迁移数据库；没有可信代次表的既有库在普通 SQLite 后端启动前无法完成目标绑定或扫描，返回目标不可用。
- 普通 `SQLiteBackend` 启动会迁移既有库：创建并填充 `_onemem_target_identity`；同时保留上一版的兼容迁移，即把为零的 `application_id`/`user_version` 补为非零并执行一次 checkpoint。头字段不再承担身份判定。
- 从旧 FIX-02 头部摘要升级的既有连接，其持久绑定摘要会因新代次来源变化而触发 `TargetReplaced`。旧设备、授权、待审批与试读全部失败关闭；所有者必须通过受信本地 `rebind_target()` 重新绑定并重新授权，旧权限不会自动恢复。

## 2. R1-02：配对申请归属与重发

- 新建配对申请不再因来源摘要相同而自动取消其他 active 请求。同 IP、同端口或同连接来源均不能证明新申请拥有旧请求。
- IP 仍用于创建/轮询限流；端口仅描述当前连接，不用于取消或归属判定。
- `Connector.start_pairing()` 在已有本连接器待处理申请时，先调用现有 `/memory-connect/v1/requests/cancel`，出示旧 `request_id` 与私有 `device_code`。只有收到已确认的取消结果或明确的终态（已拒绝、已过期、已取消、已消费或不存在）后才创建新请求并替换本地待处理状态。
- 取消请求超时、503、401 等未确认结果会直接向上报告；原申请保持 pending，连接器不发送新的创建请求，也不覆盖内存中的原 `request_id`/`device_code`。
- 两个独立连接器复用完全相同的可见端点时互不取消；已批准但尚未领取的申请保持 `approved`。
- 跨端口连续轮询、使用原审批预览完成批准和重复领取保护继续沿用已通过的实现。

## 3. 409 / 410 与迁移语义

- 审批版本冲突（真实状态、版本或绑定已变化）返回 `409 state_conflict`。
- 请求仍未过期时，审批操作首次在执行到该请求时发现 `now >= expires_at`，写入 `expired` 状态并返回 `410 pairing_expired`；继续重放旧操作不会恢复请求。
- 受限连接路由默认关闭，不注入 `ConnectRuntime` 时不暴露新端点和 MCP 路由。
- 受限记忆读取保持只读：`mode=ro`、`PRAGMA query_only=ON`，不创建代次表或业务 schema，不修改业务行。
- 普通 `SQLiteBackend` 启动可能迁移数据库：补建 `_onemem_target_identity`，并可能把为零的 `application_id`/`user_version` 头字段补为非零后 checkpoint。此行为不要求启用受限连接服务。

## 4. 改动文件

生产代码：

- `src/server.py`：正常 SQLite 后端维护可信代次表，校验元数据并保留零头字段兼容迁移。
- `src/onemem_connect/sqlite_source.py`：代次表只读事务读取；身份与业务快照同事务；无法可靠识别时失败关闭。
- `src/onemem_connect/pairing.py`：移除按来源摘要自动取消其他申请。
- `src/onemem_connect/connector.py`：重发前用旧请求凭据确认取消，失败时保留原申请。

测试与文档：

- `tests/test_connect_sqlite.py`
- `tests/test_connect_pairing.py`
- `tests/test_connect_client.py`
- `tests/test_connect_integration.py`
- `docs/development/HANDOFF.md`
- `docs/development/FIX_02_REPORT.md`
- `docs/development/FIX_02_R1_REPORT.md`

未修改 WeKnora 读取、问题 07/08/09/10 的实现、FIX-01 的 `state.py` 权威机制、SQLite 业务表结构或业务行格式。

## 5. 回归覆盖

### SQLite

- WAL 模式下 SQLite backup 已提交、目标连接保持打开：旧 `store.read_verified()` 立即 `TargetReplaced`；旧应用令牌 401，无新旧正文；待审批返回 409；试读失败且无正文。
- 关闭目标连接后旧绑定仍被拒绝；完成受信 `rebind_target()` 后旧授权/请求仍无效，重新授权的新请求可读取替换库内容。
- 两个独立旧库共享相同 `application_id` 与 `user_version` 时，正常后端启动后目标代次不同。
- 普通业务行插入/更新保持原绑定；修改旧头字段不改变可信身份。
- 缺代次表、非 SQLite 文件或非法代次均无法绑定；合法身份但缺业务 schema 的库返回不完整扫描而非空库。
- 单次扫描仅使用一个 `mode=ro` SQLite 连接，身份与行在同一事务读取，连接返回前关闭。

### 配对与连接器

- 同一连接器换端口重发：先以旧 `request_id` + `device_code` 取消，旧请求变 `cancelled`，新请求为 `pending`。
- 两个独立连接器复用相同端点：A 的已批准申请保持 `approved`，B 的新申请为 `pending`。
- 取消接口返回 503：命令报告 `service_unavailable`，只保留原请求，不创建新请求；恢复后重发可正常替换。
- 同 IP 限流保持；旧请求无私有兑换凭证不能被取消。
- 正常轮询不推进审批记录版本；显式取消等真实状态变化使旧预览返回 409。

## 6. 实际验证结果

| 检查 | 结果 |
| --- | --- |
| `python3.12 -B -m unittest discover -s tests -q` | 发现 430，通过 430，失败 0，错误 0，跳过 0（43.366 秒） |
| `/usr/bin/python3 -B -m unittest discover -s tests -q` | Python 3.9.6：发现 430，通过 428，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，48.989 秒） |
| `review_fix02.py` Python 3.12 | 10/10 通过 |
| `review_fix02.py` Python 3.9.6 | 10/10 通过 |
| `review_fix01_r6.py` | 两版本保持 5/6，唯一失败为已获架构师记录放行的 P2-01 |
| `review_fix01_r5.py` | 两版本均 8/8 |
| `git diff --check` | 通过，无输出 |

## 7. 残留边界与停止点

- 代次表是本地数据库的持久“逻辑库代次”，不是密码学认证秘密；拥有同一本地文件写权限的攻击者仍属于部署边界之外，需由文件系统/服务权限保护。
- 复制同一逻辑库得到的备份保留同一代次；替换为独立逻辑库才产生新代次。普通业务版本与代次有意分离，避免正常写入使授权失效。
- 升级前基于文件头的连接绑定会失效关闭，必须由所有者显式重绑；这是代次来源收紧的预期迁移结果。
- 等待高级架构师独立复审；复审通过前不进入 FIX-03，不推送、不合并、不发布。

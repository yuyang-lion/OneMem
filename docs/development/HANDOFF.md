# B1 开发进度与交接

[开发计划](MASTER_PLAN.md) · [启动提示](DEEPSEEK_PROMPT.md) · [独立审查](REVIEW_CHECKLIST.md)

**FIX-02 已于 2026-12-18 正式通过并结项；当前阶段为 FIX-03 已批准进入但尚未启动，B1 正式发布仍需完成 FIX-03 真实环境与发行验收。** FIX-01 已正式通过；FIX-02 初版交付为 `fd49fec`，R1–R5 在其工作树上完成整改（分支 `codex/fix-01-auth-security`，未推送、未合并）。最后一项身份解析换库阻塞已关闭，三项技术债维持后续维护裁决。详细证据见 [FIX-02-R5 报告](FIX_02_R5_REPORT.md)，FIX-03 验收范围见 [开发计划](MASTER_PLAN.md)。

| 批次 | 状态 | 本批待验证的关键结果 |
| --- | --- | --- |
| T01 | 待复核 | 私有状态包、绑定、恢复、并发、构建收录已实现并测试 |
| T02 | 待复核 | 短码配对、单次兑换、取消/过期/限流与零读取权已实现并测试 |
| T03 | 待复核 | 应用授权、预览/期限/续期替换、撤销与旧入口隔离已实现并测试 |
| T04 | 待复核 | 合成来源清单、摘录交集、输出预算、停发与试读/调用事件已实现并测试 |
| T05 | 待复核 | 真实临时 SQLite 只读快照、精确 scope、生命周期、过时预览与停发已实现并测试 |
| T06 | 待复核 | 模拟 WeKnora 主库原文、分页/重复/超时、最终回源、故障恢复与替换已实现并测试；真实隔离库未验 |
| T07 | 待复核 | 可信端短码/授权审批、逐句预览、期限、试读、分页、离线撤销、旧预览清理与 SQLite/WeKnora 两套主题已实现并做浏览器验收；新端连接器待 T08 |
| T08 | 待复核 | 新电脑 HTTPS 连接器、受限 stdio 桥、按应用独立授权/试读、凭据隔离、冲突保护配置写入与新端向导已实现并测试；真实 TLS/客户端/Keychain 未验 |
| T09 | 受阻 | 真实回环 SQLite/模拟 WeKnora 集成、跨进程重启、撤销、配置回退与静态发行导入已测；整份状态+锚点回滚、真实环境和实际制品仍阻断发布 |
| FIX-01 | 待独立复审 | 01 连续性见证、02 最终目标复核、03 WeKnora 目录版本/原文一致性、09 授权锁外目标解析已修复；FIX-02 的 5 项独立边界测试仍按范围保留失败 |
| FIX-01-R2 | 二轮待复审 | 跨代恢复废止、交付前有序边界、目标不可用降级、目录—详情版本互证、整次请求共享期限已修复；双模式独立测试 6/6 |
| FIX-01-R3 | 三轮待复审 | 默认见证独占安装服务权并显式拒绝外部恢复；共享见证允许对等恢复；最终读锁、交付栅栏和提交后期限均失败关闭零正文 |
| FIX-01-R4 | 四轮待复审 | 权威当前代绑定射外权威记录、锁 inode/内容、见证对象和固定模式；私有目录替换、同进程分叉及模式切换均失败关闭，合法同模式恢复保留 |
| FIX-01-R5 | 五轮待复审 | 物理目录身份统一见证键；租约绑定 PID 并隔离 fork；定点读取保护并发；共享见证稳定身份必填；权威权限持续校验 |
| FIX-01-R6 | 六轮待复审 | 显式空共享见证不再降级；锚点与私有目录按物理身份拒绝相同/嵌套；私有目录权限异常永久失权并清除见证，合法新实例恢复保留 |
| FIX-02 | 初版已复审 | 07/08/10 通过；05/06 各有一项 P1 未关闭，退回 R1 |
| FIX-02-R1 | R1 已复审 | 随机代次与配对归属隔离正常路径通过；复审新增两项 P1、一项 P2，退回 R2 |
| FIX-02-R2 | 已复审退回 R3 | 私有代次表校验关闭；并发扫描、取消状态机及两项 P2 未关闭 |
| FIX-02-R3 | 已复审退回 R4 | 上轮 14 项与并发重试、精确删除、取消状态机通过；发现跨安装取消与两条旧正文恢复路径 |
| FIX-02-R4 | 已最终复审退回 R5 | 跨安装取消、首次 stat/打开间换库、删除版本历史均通过；身份解析阶段换库仍未阻断 |
| FIX-02-R5 | ✅ 正式通过 | 最后一项 P1 关闭；7 项额外边界对照双版本各三轮 7/7；三项技术债维持放行 |
| FIX-03 | 已批准，未启动 | 真实 HTTPS/TLS、隔离 WeKnora、系统凭据、真实客户端/模型、生产连续性见证与跨平台发行验收 |

## 每批追加一段

更新上表和首行指针。状态可用「进行中、待复核、已验证、受阻」。不要改写历史验证结果。只记录可以安全共享的摘要。

```text
批次 / 日期 / 基线 / 当前状态
改动文件与已有用户改动的边界
落地接口与下一批可复用的测试夹具
命令、环境、发现数、通过与失败数、未测原因
SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据
授权、只读、撤销、打包与回退方面的实际观察
阻断项、待复核决定、下一批入口
用量（可选）  缓存输入 / 非缓存输入 / 输出 / 实际费用 / 未知
```

## FIX-02 最终验收结论

- **验收日期**　2026-12-18。
- **结果**　高级架构师正式批准 FIX-02 结项；最后一项 `TargetReplaced` 身份解析阻塞关闭，未发现新的阻塞性问题。
- **最终证据**　R5 新增 7 项边界对照在 Python 3.12 / 3.9.6 各连续三轮 7/7；R4 7/7、R3 原阻塞 3/3、R2 14/14、R1 13/13、原 FIX-02 10/10、`review_b1.py` 7/7；全量 unittest 两版本分别为 451 通过、449 通过加 2 跳过。
- **保留技术债**　FIX-02 P2-01（异常 204 HTTP 正文解析）、FIX-02 P2-02（未确认取消后错配轮询终态）、FIX-01 P2-01（fork 继承实例锁等待）；均不阻断 FIX-02 结项。
- **阶段状态**　FIX-01 ✅、FIX-02 ✅、FIX-03 已批准进入但尚未启动；B1 发布等待 FIX-03，B2 暂不进入。
- **本轮边界**　只更新验收与交接文档，未改生产代码、测试、依赖或外部环境；未提交、未推送、未合并、未发布。

## FIX-02-R5 身份解析换库信号收尾

- **批次 / 日期 / 基线 / 当前状态**　FIX-02-R5 / 2026-12-17 / 基线为 `fd49fec` 加 R1–R4 工作树 / 待高级架构师最终独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　只修改 `src/onemem_connect/sqlite_source.py`、`state.py`、`grants.py`、`pairing.py` 与 `tests/test_connect_sqlite.py`；新增 [FIX-02-R5 报告](FIX_02_R5_REPORT.md)，更新 R4/初版报告指针与本交接。未处理三项已放行技术债，未扩大范围。
- **P1-02 身份解析换库**
  - `sqlite_target_identity()` 在前后均为普通文件但物理身份不同时抛出 `TargetReplaced`；缺失、不可读、非普通文件仍抛 `TargetIdentityUnavailable`。
  - `StateStore._resolve_target_identity()` 保留 `TargetReplaced`；`capture_target_identity(snapshot=...)` 按解析前原绑定快照条件持久失效，不误伤并发新重绑。
  - Grants 与 Pairing 在事务前捕获身份时传入原快照，换库分别返回 `target_mismatch`，旧令牌当次及后续保持 401。
- **实际验证**
  - 项目 Python 3.12：发现 451，通过 451，失败 0，错误 0，跳过 0（44.146 秒）。
  - 项目 Python 3.9.6：发现 451，通过 449，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，51.280 秒）。
  - `review_fix02_r4.py` 两版本均 7/7；`review_fix02_r3.py` 原阻塞项两版本均 3/3，完整脚本两版本均 12/14（余下为既有技术债）。
  - `review_fix02_r2.py` 两版本均 14/14；`review_fix02_r1.py` 两版本均 13/13；双版本 `py_compile`、`git diff --check` 通过。
- **阻断项、停止点**　等待高级架构师最终复审 FIX-02；通过前不进入 FIX-03，不推送、不合并、不发布。三项技术债维持原放行决定。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。未估算、未调用外部模型 API。

## FIX-02-R4 跨安装取消与旧授权持续失效

- **批次 / 日期 / 基线 / 当前状态**　FIX-02-R4 / 2026-12-17 / 基线为 `fd49fec` 加 R1–R3 工作树 / 待高级架构师最终独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　只修改 `src/onemem_connect/connector.py`、`sqlite_source.py`、`state.py` 与客户端/SQLite 测试；新增 [FIX-02-R4 报告](FIX_02_R4_REPORT.md)，更新 R3/初版报告指针与本交接。未扩大修复范围；两项异常 HTTP 模拟问题和 FIX-01 fork 锁问题登记技术债。
- **P1-01 跨安装取消保护**
  - `_cancel_pairing_request()` 发送前同时核对原 pending `host`、当前 profile 配置和 `_verify_pinned()` 实际主机的 `origin` 与 `installation_id`。
  - 任一不一致立即 `identity_changed`，不发送原 `request_id`/`device_code`，不创建新申请，并保留原 `_pairing` 与原主机绑定。同地址同安装正常取消保持通过。
- **P1-02 所有确认换库路径持久失效**
  - 首次 `stat` 与 SQLite 打开后文件身份不一致时，先按旧绑定版本条件调用 `invalidate_target_binding()`，再抛 `TargetReplaced`；暂时缺库不误写，并发新重绑不受晚到旧观察影响。
  - 删除历史改为有界 `[row_identity, content_digest]` 组合列表；同 ID 中间版本不再清除旧删除证据，原版本恢复会重新命中并持续失效；正常未删除行的编辑回退仍通过。
- **允许带债项**
  - 标准库 `http.client` 提前丢弃异常 `204` 声明正文（仅模拟字节流可见）。
  - 未确认取消后错配轮询 `410 pairing_expired` 清理本地引用（未观察到跨安装凭据或旧正文恢复）。
  - FIX-01 fork 继承实例锁问题保持原有放行裁决。
- **实际验证**
  - 项目 Python 3.12：发现 448，通过 448，失败 0，错误 0，跳过 0（44.264 秒）。
  - 项目 Python 3.9.6：发现 448，通过 446，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，51.009 秒）。
  - `review_fix02_r3.py` 仅阻塞项两版本均 3/3；完整脚本两版本均 12/14，剩余两项为已允许技术债。
  - `review_fix02_r2.py` 两版本均 14/14；R1 13/13、原 FIX-02 10/10、`review_b1.py` 7/7；FIX-01 R4/R5/R6 两版本保持 5/5、8/8、5/6。
  - 双版本 `py_compile`、`git diff --check` 通过。
- **阻断项、停止点**　等待高级架构师最终复审 FIX-02；通过前不进入 FIX-03，不推送、不合并、不发布。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。未估算、未调用外部模型 API。

## FIX-02-R3 并发重试、精确删除与取消状态机

- **批次 / 日期 / 基线 / 当前状态**　FIX-02-R3 / 2026-12-17 / 基线为 `fd49fec` 加 R1/R2 工作树 / 待高级架构师再次独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　只修改 `src/onemem_connect/state.py`、`sqlite_source.py`、`connector.py` 与状态/SQLite/客户端测试；新增 [FIX-02-R3 报告](FIX_02_R3_REPORT.md)，更新 R2/初版报告指针与本交接；修正 R2 的 Python 3.9 统计为“发现 437、通过 435、跳过 2”。未改业务库 schema/正文、WeKnora、问题 07/08/09/10、FIX-01 权威机制、依赖或默认开关。
- **P1-A 并发扫描与扫描末期替换**
  - `observe_target_rows()` 的观察版本冲突返回 `False`，扫描器丢弃旧 SQLite 快照与映射结果，从新私有状态和新的只读事务重试；期限内仍冲突或耗尽则返回不完整扫描，由上层转为 `unavailable` 零正文。
  - 打开后和返回前均核对物理文件身份；返回前确认路径已换到另一物理文件时按旧绑定版本条件持久化失效，再返回 `target_changed` 无正文。暂时缺失/不可读不误写失效；旧观察不误伤新重绑。
- **P1-A / P2-A 精确删除判断**
  - 私有生命周期保存最多 1024 个已观察文档引用与不透明行/内容摘要；同一只读事务仅对已知 ID 执行分块 `SELECT id FROM docs`，不读取范围外标题或正文。
  - 仅当行离开当前 scope 且精确 ID 在 `docs` 中已不存在时写入墓碑；无关私人删除与暂时无 scope 的正常编辑不再误伤。原观察窗口及内容型历史回退继续以 `rebind_target()` 为恢复边界。
- **P1-B 取消三态**
  - `_cancel_pairing_request()`/`_cancel_grant_request()` 显式区分：`None` 为空体 `204` 成功；返回 `ConnectorFailure` 为同请求已核实终态；抛出为身份变化或未知结果。
  - 仅前两者允许重发；身份变化保留原 `_pairing`、原主机/profile 与私有凭据，不发送取消请求也不创建新申请。
  - `_http()` 在 JSON 解码前确认 `204` 原始体为空；`b"null"`/`b"{}"` 均拒绝。错误码只取协议 `code`，不使用 `error`；`grant_not_found` 纳入已知映射。
- **P2-B 失败事务回滚**
  - `TargetReplaced` 分支从原始可信状态重新复制，只提交失效标记与 epoch/时间；回调中的合成请求、设备和授权修改全部丢弃；已有失效标记时不再重复提交。
- **实际验证**
  - `python3.12 -B -m unittest discover -s tests -q`：发现 445，通过 445，失败 0，错误 0，跳过 0（46.010 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 445，通过 443，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，49.755 秒）。
  - `review_fix02_r2.py` 两版本均 14/14；`review_fix02_r1.py` 两版本均 13/13；`review_fix02.py` 两版本均 10/10；`review_b1.py` 两版本均 7/7。
  - `review_fix01_r4.py`/`r5.py` 两版本保持 5/5、8/8；`review_fix01_r6.py` 两版本保持 5/6（既有 P2-01）；双版本 `py_compile`、`git diff --check` 通过。
- **阻断项、停止点**　等待高级架构师再次独立复审；通过前不进入 FIX-03，不推送、不合并、不发布。生产外部见证、整机快照、Windows 实机、真实 TLS/隔离 WeKnora/凭据/客户端与发行验收仍保留。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。未估算、未调用外部模型 API。

## FIX-02-R2 目标失效持续化、取消终态与私有表结构

- **批次 / 日期 / 基线 / 当前状态**　FIX-02-R2 / 2026-12-17 / 基线为 `fd49fec` 加 R1 有限整改工作树 / 待高级架构师再次独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　在 R1 工作树上只修改 `src/onemem_connect/state.py`、`sqlite_source.py`、`grants.py`、`connector.py`、`src/server.py` 与对应状态/SQLite/客户端/授权测试；新增 [FIX-02-R2 报告](FIX_02_R2_REPORT.md)，更新初版报告指针与本交接。未改业务数据库 schema/业务行、WeKnora 读取、问题 07/08/09/10、FIX-01 权威机制、依赖或默认开关；未进入 FIX-03。
- **P1-A：目标失效持续生效**
  - 私有状态现有 `requests` 扩展命名空间新增 `_target_lifecycle`，保存目标绑定元数据、失效时间/原因、物理行计数、观察版本及不透明行指纹；不保存正文、搜索词或路径，顶层 state schema 版本不变。
  - 受信目标核验确认 `TargetReplaced` 后，在授权写锁内原子持久化失效标记再返回失败。旧物理代次 A 在 B 被观察后重新出现，不再恢复令牌、待审批或试读；进程重开仍失效，显式撤销继续可用。
  - 受限 SQLite 读取仍只用同一 `mode=ro` 事务；通过 `docs` 总行数与哈希行集合识别“观察为删除后原样复活”，普通同 ID 编辑/回退不触发。失效保留到所有者受控 `rebind_target()`；该动作轮换目标 ID/版本并清除旧授权、请求与观察。
  - 暂时缺失/不可读保持 `unavailable` 且不写失效；内容型历史回退、总行数不变的删除+插入、超出 1024 行/512 墓碑窗口，以及整份状态+锚点+见证恢复需要所有者受控换绑/恢复。并发观察用 `observation_revision` 拒绝旧扫描倒写。
- **P1-B：取消结果严格确认**
  - `cancel_pairing()` / `cancel_grant()` 仅接受空响应 `204` 为成功；终态必须同时匹配 HTTP 状态、协议错误码和原 `request_id`。
  - `202`、空体 `403`、错 `request_id` 的 `410`、`401`、`503`、超时均有测试保留原审批/请求与本地重试材料；`start_pairing()` 仅在本连接器旧请求已被确认清除后创建新申请。
- **P2：私有代次表校验**
  - SQLite 目标解析与正常后端启动均验证 `main.sqlite_schema` 中唯一对象为普通表，精确校验列、主键、`CHECK(singleton = 1)`、`NOT NULL`，并拒绝附着索引/触发器；同名视图不再通过。
- **实际验证**
  - `python3.12 -B -m unittest discover -s tests -q`：437/437 通过，0 失败、0 错误、0 跳过（43.418 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 437，通过 435，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，49.966 秒）。
  - `review_fix02_r1.py` 两版本均 13/13；`review_fix02.py` 两版本均 10/10；`review_fix01_r4.py`/`r5.py` 保持 5/5、8/8；`review_fix01_r6.py` 两版本保持 5/6（既有 P2-01）。
  - `py_compile`、`git diff --check` 通过。
- **阻断项、停止点**　等待高级架构师再次独立复审；通过前不进入 FIX-03，不推送、不合并、不发布。生产外部见证、整机快照、Windows 实机、真实 TLS/隔离 WeKnora/凭据/客户端与发行验收仍保留。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。未估算、未调用外部模型 API。

## FIX-02-R1 SQLite 已提交代次与配对重发归属

- **批次 / 日期 / 基线 / 当前状态**　FIX-02-R1 / 2026-12-17 / 基线 `fd49fec`（FIX-02 初版，独立复审退回）/ 待高级架构师再次独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　只修改 `src/server.py`、`src/onemem_connect/sqlite_source.py`、`pairing.py`、`connector.py` 与对应 SQLite/配对/客户端/集成测试；新增 [FIX-02-R1 报告](FIX_02_R1_REPORT.md)，更新初版报告指针与本交接。未修改 WeKnora、问题 07/08/09/10、FIX-01 `state.py` 权威机制、业务表结构或旧工具入口；未访问真实记忆、凭据或外部服务。
- **R1-01：SQLite 可信代次与迁移**
  - `SQLiteBackend._init_schema()` 在正常后端启动时维护 `_onemem_target_identity(singleton=1, generation=64 hex)`。首次缺失时生成随机 64 位十六进制代次；已有有效值保持不变；表存在但结构/行数/值非法时失败关闭，不覆盖修复。两个共享相同 `application_id/user_version` 的独立旧库会获得不同代次。
  - `sqlite_target_identity()` 只通过 `mode=ro`、`PRAGMA query_only=ON` 的只读 SQLite 事务读取已提交代次，再与路径/dev/inode/出生时间组成身份；不再读取主文件头作为代次。WAL 中已提交的 backup 在目标写连接仍打开时立即可见为 `TargetReplaced`，不依赖连接关闭或强制 checkpoint。
  - `SQLiteMemorySource` 在同一个 `BEGIN` 只读事务和同一个连接内先核对快照代次，再读取业务行，返回前关闭；普通业务更新不换代，旧绑定被替换后不再读取正文。受限读取不建表、不写入、不迁移。
  - 没有代次表的既有库在普通 SQLite 后端启动前拒绝绑定/扫描。正常 `SQLiteBackend` 启动会创建该表与随机代次，并保留把为零 `application_id/user_version` 补写为非零后 checkpoint 的兼容迁移。由此从旧头部摘要升级的连接会失败关闭并触发 `TargetReplaced`，需所有者显式 `rebind_target()`，旧授权/请求自动清空。
- **R1-02：配对重发归属**
  - `PairingService.create_pairing()` 不再按 `source_digest` 自动取消任何 active 请求；端口和端点仅描述连接，IP 继续用于创建/轮询限流，不能作为取消归属证明。
  - `Connector.start_pairing()` 发现本连接器已有 pending 时，先用旧 `request_id` 与私有 `device_code` 调用现有取消接口；仅收到已确认取消或明确终态后才创建新请求并替换本地 pending。取消失败（超时/503/401 等）保留原请求与本地状态，不上报新请求。
  - 独立连接器复用完全相同的可见端点时互不取消；A 已批准未领取的请求保持 approved。跨端口轮询、原审批预览与重复领取保护保持。
- **409 / 410 与启动行为**
  - 审批版本/绑定/状态的真实冲突返回 `409 state_conflict`；请求未过期时审批首次发现 `now >= expires_at` 会写入 expired 并返回 `410 pairing_expired`，无需统一改成 409。
  - 受限路由默认关闭；未注入 `ConnectRuntime` 不开放新端点。受限读取保持只读；普通 SQLite 后端启动（即使未启用受限服务）可能创建代次表并执行头字段兼容迁移。这三点在部署和回退说明中分别记录，不能混写为“启动永远不改库”。
- **实际验证**
  - `python3.12 -B -m unittest discover -s tests -q`：发现 430，通过 430，失败 0，错误 0，跳过 0（43.366 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6 发现 430，通过 428，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，48.989 秒）。
  - 独立 `review_fix02.py`：Python 3.12 与 3.9.6 均 10/10；`review_fix01_r6.py` 两版本保持 5/6，唯一失败仍为已获放行的 P2-01；`review_fix01_r5.py` 两版本 8/8；`git diff --check` 通过。
  - 新增对照：WAL backup 后目标连接保持打开及关闭后；两个旧库共用头字段；重启保持代次；非法代次失败关闭；普通写入保持绑定；同连接器换端口重发、不同连接器共用端点、取消失败保留原申请。
- **残余边界**
  - 代次表不是认证秘密；能改写同一数据库文件的本地攻击者属于部署权限边界。同一逻辑库的备份保留原代次，独立逻辑库有不同的随机代次。
  - 初版头部摘要绑定升级后必须受控重绑；这是代次来源收紧的失败关闭迁移。P2-01 派生进程锁技术债按原决定保留，不阻断本次复审。
- **停止点**　等待高级架构师再次独立复审；通过前不进入 FIX-03，不推送、不合并、不发布。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。未估算、未调用外部模型 API。

## FIX-02 配对、SQLite 代次、试读事件与响应预算

- **批次 / 日期 / 基线 / 当前状态**　FIX-02 / 2026-12-17 / 基线 `5d153b42b1e1fe1ac0dfe3c146d88d145c0552f3`（FIX-01 正式通过）/ 待高级架构师独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　开始本轮时分支干净；修改 `src/onemem_connect/pairing.py`、`control.py`、`policy.py`、`bootstrap.py`、`connector.py`、`sqlite_source.py` 与 `src/server.py`；更新配对/SQLite/bootstrap/客户端/集成测试并新增本报告。FIX-01 的 `state.py` 权威实现、问题 09、SQLite 业务表、WeKnora 读取、默认关闭、依赖及旧客户端主路径保持兼容。
- **问题 05：配对来源与 IP 限流分离**
  - 默认 `ConnectRuntime.source_for()` 包含客户端端口，同 IP 不同端口不再互相取消待领取申请；新增 `rate_source_for()` 只返回 IP。
  - `ControlRequest` 携带可选 `rate_source`。配对记录同时保存连接来源摘要和 IP 限流摘要；创建/轮询限流按 IP，重发替换只按同连接来源；兑换/取消用私有 device code 加 IP 复核。
  - 旧配对记录缺少 `rate_source_digest` 时回退原 `source_digest`。自定义 `source_resolver` 保持原行为。
- **问题 07：普通轮询不使审批失效**
  - 待审批请求的正常 202 轮询只更新 `last_polled_at` 和限流元数据，不再改写请求记录 `updated_epoch`。批准、拒绝、取消、过期、消费与真实替换仍推进请求版本，旧预览继续 409。
- **问题 06：SQLite 持久数据库代次**
  - SQLite 后端首次初始化时，仅在标准头字段为零时生成随机非零 `application_id` 与 `user_version` 两个 31 位代次值并 checkpoint；已有非零值保持不动。
  - `sqlite_target_identity()` 只读读取文件头前 100 字节，将代次加入现有路径/设备/inode/出生时间身份。普通行更新不改变代次；另一逻辑库经 SQLite backup 原地覆盖同一 inode 时会改变代次，触发 `TargetReplaced`，旧应用令牌 401、待审批准与试读失效。
  - 业务表和业务行不改，目标解析与扫描仍只读。既有零代次数据库首次启动后绑定会变化，属于失败关闭迁移，需重新授权。
- **问题 08：向导试读与应用调用分离**
  - `Connector.trial()` 仅在最终受限 `tools/call` 上发送 `X-OneMem-Request-Kind: trial`。服务端通过冻结 `RestrictedSession` 的 `trial=True` 和上下文变量，把该次调用记录为 `bootstrap.trial`；普通中继/Agent 调用仍记录 `bootstrap.call`。
  - `last_agent_read_at` 只汇总成功 `bootstrap.call`，向导试读不推进该时间；可信端继续按“最近应用请求”描述。该头仅影响观测事件，不提供权限，旧客户端不发送时保持普通调用语义。
- **问题 10：最终 MCP 工具结果 8 KiB 预算**
  - `bootstrap._response_bytes()` 现在计量最终 MCP `result`：含缩进 JSON 文本与 `structuredContent` 两份表示，并同时检查紧凑/缩进形式。
  - 超预算时从末尾整条移除记忆项，重算 status、coverage 与 context_revision；不截断正文。
- **验证结果**
  - 原始 `review_b1.py` 从修复前 2/7 变为 Python 3.12 与 3.9.6 均 7/7；SQLite 原地恢复输出 HTTP 401、零条。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 426，通过 426，失败 0，错误 0，跳过 0（42.127 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 426，通过 424，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，49.816 秒）。
  - `review_fix01_r6.py` 两版本保持 5/6，唯一失败为已获架构师记录放行的 P2-01；`review_fix01_r5.py` 两版本 8/8，`review_fix01_r4.py` 两版本 5/5，`review_fix01_r3.py` 两版本 5/5，`review_fix01_r2.py` 两版本 4/5（旧等价验收失败），`review_fix01.py` 两版本默认/文件见证四次均 6/6。
  - 检索回放 20/20、0/20、10/10；首屏基线 4/34/1004 与 `complete=true` 保持；`git diff --check` 通过。
- **承接的维护技术债**　FIX-01-R6 复审的 P2-01 按批准范围保留：特定宿主锁持有期间 fork 且子进程使用继承实例时，目录守卫可能先等待继承实例锁。无越权或旧授权复活，默认启动路径未发现该模型；后续维护应把 PID 判断前移到任何可能继承的实例锁之前。不作为 FIX-02 前置条件。
- **兼容性、迁移与回退**　FIX-01 权威机制与问题 09 未改；配对新增参数可选、旧记录兼容；SQLite schema/业务行未改但首次补写头代次会要求既有绑定重签；8 KiB 口径按最终 MCP result 收紧。回退到 `5d153b4` 会重新暴露问题 05/06/07/08/10，不得发布；产品回退应保持新入口不注入/关闭。
- **阻断项、待复核决定、下一批入口**　FIX-02 可交独立复审。重点复核配对来源/限流语义、SQLite 头代次迁移与原地恢复、试读标记的非权限属性、最终 MCP 结果预算及旧客户端兼容。问题 09、生产外部见证、整机快照、Windows、FIX-03 真实环境与发行验收仍保留。复审通过前停止，不进入 FIX-03，不推送、合并或发布。
- **未解决问题**　P2-01 维护技术债；生产外部见证与整机绝对单调性；Windows 实机；真实 TLS/隔离 WeKnora/系统凭据/客户端/模型/发行制品。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；缓存命中率：未知；实际费用：未知。未估算、未伪造；未调用外部模型 API。

## FIX-01-R6 见证选择、目录隔离与权限契约

- **批次 / 日期 / 基线 / 当前状态**　FIX-01-R6 / 2026-12-17 / 基线 `e8f0a7f21de5bd475c55ddd35b40ab7efbd14f97` / 待高级架构师独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　开始本轮时分支干净；只修改 `src/onemem_connect/state.py` 与 `tests/test_connect_state.py`；新增本报告并更新本交接。未修改问题 09、SQLite/WeKnora 业务路径、状态/锚点/权威 v2 格式、独立复审脚本、旧客户端、默认启动开关、依赖或生产配置；未访问真实记忆和密钥，未进入 FIX-02、FIX-03 或 B2。
- **修复内容**
  - 见证选择：仅在 `continuity_witness is None` 时使用默认 `ProcessContinuityWitness`。显式传入对象始终保留，映射型空共享见证不会再因 `__len__ == 0` 被降级；缺少稳定 `authority_id()` 时继续在写前拒绝。
  - 物理目录隔离：保留路径字符串检查，并对锚点路径及所有现有祖先执行物理 `samefile` 检查；锚点未创建时检查最近现有祖先。相同目录和物理嵌套目录均在写入前拒绝；合法同级目录、目录大小写别名和真实独立目录保持正常，没有全局小写化路径。
  - 权限恢复契约：目录权限异常与权威文件权限异常统一为活跃租约永久失效。新增目录守卫在读取、交付提交、初始化、恢复和状态入口前检查私有/锚点目录；放宽权限时立即清理进程内当前代与租约并永久标记实例失权。恢复 `0700` 后旧实例仍失败，新实例可按固定模式合法恢复。
  - R5 已通过的物理身份绑定、PID 租约隔离、`pread`/租约级并发读取、稳定共享见证身份和固定模式设计保留。
- **命令、环境、发现数、通过与失败数**
  - `python3.12 -B -m unittest discover -s tests -q`：发现 424，通过 424，失败 0，错误 0，跳过 0（42.621 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 424，通过 422，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，49.686 秒）。
  - `review_fix01_r5.py`：修复前两版本均 3/8；修复后两版本均 8/8，并各连续 3 轮通过。
  - `review_fix01_r4.py` 两版本均 5/5；`review_fix01_r3.py` 两版本均 5/5；`review_fix01_r2.py` 两版本保持 4/5（旧默认成功前提不变）；`review_fix01.py` 两版本默认/文件见证四次均 6/6；`review_b1.py` 保持 2 通过、5 项 FIX-02 保留失败。
  - `project_brief_replay.py`：20/20、0/20、10/10；`bootstrap_baseline.py`：4/34/1004 条及 `complete=true` 保持；`git diff --check` 通过。
- **新增与更新测试**　新增 5 项：显式空共享见证保留 shared 模式与稳定见证记录；缺少稳定标识的空见证写前拒绝；锚点别名私有目录拒绝；锚点经别名嵌套拒绝；私有目录权限异常清除见证并使旧实例永久失权、新实例合法恢复。原权限测试按新契约改用独立新实例执行后续文件权限子用例，未弱化原断言。
- **SQLite / WeKnora / 环境证据**　SQLite 临时实库、真实回环和 WeKnora 模拟/回环集成随全量通过；业务数据与读取路径未改。真实 TLS、真实隔离 WeKnora、系统凭据、真实客户端/模型、Windows 实机和发行制品未验证。
- **兼容性、迁移与回退**　本轮不改变状态、锚点或服务权威 v2 格式，不新增依赖，新功能仍默认关闭。历史错误目录配置会失败关闭，不自动搬迁。回退到 `e8f0a7f` 会重新暴露 R5-A/R5-B/R5-C，不得据以发布；产品行为回退应保持新入口不注入/关闭并保留旧客户端路径。
- **阻断项、待复核决定、下一批入口**　FIX-01-R6 可交独立复审。重点复核显式空见证保留、物理目录祖先检查、权限异常时租约/见证清理及权限恢复后旧实例拒绝。生产外部见证、整机快照、Windows 与真实环境验收仍开放。复审通过前停止，不进入 FIX-02，不推送、合并或发布。
- **未解决问题**　生产级外部见证、整机回滚、Windows 实际执行、FIX-02 五项和 FIX-03 环境验收仍未解决。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；缓存命中率：未知；实际费用：未知。未估算、未伪造；未调用外部模型 API。

## FIX-01-R5 安装身份、租约生命周期与并发安全

- **批次 / 日期 / 基线 / 当前状态**　FIX-01-R5 / 2026-12-17 / 基线 `102dd4cf64f61bc1c9bdc54199154e71fc4594c3` / 待高级架构师独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　开始本轮时分支干净；只修改 `src/onemem_connect/state.py` 与 `tests/test_connect_state.py`；新增本报告并更新本交接。未修改问题 09、SQLite/WeKnora 业务路径、状态/锚点 schema、测试夹具、独立脚本、旧客户端、默认启动开关、依赖或生产配置；未访问真实记忆和密钥，未进入 FIX-02、FIX-03 或 B2。
- **共同根因与统一方案**
  - 安装键：改用私有状态目录与锚点目录的真实物理身份共同派生（POSIX 为 `(st_dev, st_ino)` 四元组，缺少 inode 的平台保守使用 `normcase(realpath)`），不再用路径字符串摘要。大小写不敏感卷上的目录别名共用同一见证键，真实独立目录不被误合并；绑定 `sha256:` 写入服务权威记录 v2，复制其他安装的记录会被拒绝。
  - 派生进程：租约记录 `owner_pid`，`StateStore` 记录取得租约的 PID。派生实例在任何操作或 `close()` 前检测 PID 不一致，立即失权、detach finalizer、仅关闭本进程重复描述符且不调用 `LOCK_UN`，不修改父进程锁。`register_at_fork` 在子进程清空租约表并重建锁；`ProcessContinuityWitness` 检测 PID 后重建锁和当前代表。子进程新建实例会被父进程仍持有的 OS 锁拒绝；父进程停止后合法恢复继续可用。
  - 并发读取：POSIX 使用 `os.pread` 定点读取权威记录，不改变共享文件偏移；无 `pread` 平台在租约级 `_io_lock` 内完成 `lseek + read`。保留 16 KiB 上限和短读循环。
  - 见证身份：`ContinuityWitness.authority_id()` 删除 Python 对象地址回退，默认抛 `NotImplementedError`；共享模式缺失稳定标识时在写入前返回 `ServiceOwnershipUnavailable`。`FileContinuityWitness` 继续提供稳定路径摘要。
  - 持续权限：活跃实例每个操作都重新验证权威文件类型/所有者/权限、目录私有权限、物理安装绑定、路径 inode/设备号和记录字节；放宽权限或身份改变会永久失权并在读取、变更、交付提交前拒绝。
  - Python 3.9 稳定性：服务租约登记锁改为 `RLock`，避免 GC 同步执行旧实例 finalizer 时同线程重入死锁；finalizer 不注册解释器 atexit，正常 GC 仍执行清理，进程退出由 OS 关闭文件描述符释放锁。
- **修复前后测试证据**
  - 修复前原样 `review_fix01_r4.py`：Python 3.12 与 3.9.6 均 0/5，A–E 五项全部复现。
  - 修复后 `review_fix01_r4.py`：两个 Python 版本均 5/5，且各连续 3 轮通过；并发场景每轮两实例各读取 500 次。
  - `review_fix01_r3.py` 两版本均 5/5；`review_fix01_r2.py` 两版本保持 4/5（旧默认成功前提不变）；`review_fix01.py` 两版本默认/文件见证四次均 6/6；`review_b1.py` 保持 2 通过、5 项 FIX-02 保留失败。
- **全量、基线与环境**
  - `python3.12 -B -m unittest discover -s tests -q`：发现 419，通过 419，失败 0，错误 0，跳过 0（39.316 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 419，通过 417，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，47.256 秒）。
  - `project_brief_replay.py`：20/20、0/20、10/10；`bootstrap_baseline.py`：4/34/1004 条及 `complete=true` 保持；`git diff --check` 通过。
  - SQLite 临时实库、真实回环与 WeKnora 模拟/回环集成随全量通过。真实 TLS、真实隔离 WeKnora、系统凭据、真实客户端/模型和发行制品未验证。
- **新增项目回归**　新增 6 项：物理目录别名共用见证键；复制权威记录被拒；派生继承/新建/关闭及父停止后合法恢复；两实例并发各读 500 次；缺失稳定见证身份拒绝；活跃权限放宽后读取和交付提交均拒绝。
- **兼容性、迁移与回退**　状态/锚点版本和业务字段未变，无新依赖，功能默认关闭。服务权威记录升至 v2 并增加物理 `installation_binding`；R4 临时 v1 记录明确拒绝，不自动改写。共享见证实现缺少稳定 `authority_id()` 现改为 fail-closed。回退到 `102dd4c` 会重新暴露 R4-A 至 R4-E，不得发布；产品行为回退应保持新入口不注入/关闭并保留旧客户端路径。
- **阻断项、待复核决定、下一批入口**　FIX-01-R5 可交独立复审。重点复核物理目录身份、PID 租约隔离、定点读取、稳定见证身份必填和权限持续校验。生产外部见证、整机快照绝对单调性、Windows 验证仍开放。复审通过前停止，不进入 FIX-02，不推送、合并或发布。
- **未解决问题**　生产级外部见证、整机回滚、Windows 实际执行、FIX-02 五项和 FIX-03 环境验收仍未解决。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；缓存命中率：未知；实际费用：未知。未估算、未伪造；未调用外部模型 API。

## FIX-01-R4 安装权威当前代统一

- **批次 / 日期 / 基线 / 当前状态**　FIX-01-R4 / 2026-12-17 / 基线 `5118665be5f8eb2a1df6421f1b283a4b4f53b373` / 待高级架构师独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　开始本轮时分支干净；只修改 `src/onemem_connect/state.py`、`tests/test_connect_state.py` 和仅测试使用的 `tests/connect_continuity_helpers.py`；新增 R4 报告并更新本交接，另按复审要求仅修正 R3 报告的撤销/超时措辞。未修改问题 09 的授权交付代码、SQLite/WeKnora 业务路径、状态/锚点 schema、旧客户端、默认启动开关、依赖或生产配置；未访问真实记忆和密钥，未进入 FIX-02、FIX-03 或 B2。
- **共同根因与统一方案**
  - 根因：同一安装的“权威当前代”没有形成单一绑定。锁只绑定旧 inode，进程内租约未绑定具体见证对象，见证模式未成为安装属性，因此目录替换、同进程第二见证和共享→默认切换都能产生第二个权威。
  - 权威记录：服务锁文件移至私有状态目录之外的锚点目录 `connect-service-authority.json`，不可变记录包含 `mode=process|shared`、`witness_id` 和 `authority_id`。`process` 持独占锁，`shared` 持共享锁；记录不保存凭据、正文或路径。
  - 锁身份校验：每次读取、变更、撤销、重绑、初始化、恢复和交付提交都在入口及状态锁内重新核对当前路径的 `(st_dev, st_ino)`、持有描述符与权威字节。路径缺失、替换或内容变化时，当前实例永久失去服务权、清除进程内当前代并返回 `service_ownership_unavailable`，不会无条件重取新锁。
  - 进程内唯一权威：多个默认 `StateStore` 只有共用同一个 `ProcessContinuityWitness` 对象时才复用租约；显式传入另一个实例会被拒绝。共用同一见证及关闭其中一个后其余实例继续工作保持正常。
  - 固定见证模式与稳定身份：同一安装不能通过关闭和重开切换 `shared`/`process`，缺失权威不会自动重建。`ContinuityWitness.authority_id()` 有兼容默认实现；跨进程共享实现必须覆盖为稳定、非秘密的后端标识。不同外部见证不能接管同一安装。
  - 合法恢复：同模式且权威记录仍完整时，默认服务停止后的恢复、共享对等进程恢复、缺失/损坏状态或锚点后的恢复均保留；恢复后旧应用、设备、待领取请求不能复活。整份更改信任模式需建立新安装，本轮不提供在线迁移。
- **修复前后测试证据**
  - 修复前 `review_fix01_r3.py` 5 项中 2 通过、3 失败，精确对应 A 私有目录替换、B 同进程双见证、C 共享→默认切换。
  - 修复后 `review_fix01_r3.py`：Python 3.12 与 3.9.6 均 5/5；A、B、C 三条失败被状态/权威校验阻断，显式拒绝与合法恢复对照、撤销跨期零正文对照继续通过。
  - `review_fix01_r2.py` 两版本均 4/5：原脚本旧的默认子进程成功恢复前提保持不变，已获上轮等价验收。
  - `review_fix01.py` 两版本默认与文件见证四次均 6/6；`review_b1.py` 仍为 2 通过、5 项 FIX-02 保留失败。
- **全量、基线与环境**
  - `python3.12 -B -m unittest discover -s tests -q`：发现 413，通过 413，失败 0，错误 0，跳过 0（41.663 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 413，通过 411，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，47.835 秒）。
  - `project_brief_replay.py`：20/20、0/20、10/10；`bootstrap_baseline.py`：4/34/1004 条及 `complete=true` 保持；`git diff --check` 通过。
  - SQLite 临时实库、真实回环与 WeKnora 模拟/回环集成随全量通过；业务数据和读取路径未改。真实 TLS、真实隔离 WeKnora、系统凭据、真实客户端/模型和发行制品仍未验证。
- **撤销与超时语义**
  - 若读方在期限内完成本地复核并确认撤销，当次返回 401 且无正文。
  - 若远端回调先提交真实撤销，但查询随后跨过截止时间，当前请求无法在期限内完成本地复核时可返回 200 `unavailable`、零条、空版本；下一次请求重新鉴权并返回 401。不得无限等待以强求当次 401。
- **新增项目回归**　新增 6 项：私有目录整体替换后拒绝第二服务、权威 inode 替换使原实例永久失效、权威缺失拒绝恢复且不重建、同进程见证对象一致性与冲突、共享模式固定切换拒绝并保留同模式恢复、不同外部见证拒绝接管。
- **兼容性、迁移与回退**　状态/锚点版本与业务字段未变，未新增依赖，新功能仍默认关闭。R3 临时状态没有射外权威记录，会失败关闭；该分支未发布，本轮不提供历史开发状态的在线迁移。回退到 `5118665` 会重新暴露 A/B/C，不得作为发布回退；产品回退应保持新入口不注入/关闭新功能并保留旧客户端路径。
- **阻断项、待复核决定、下一批入口**　FIX-01-R4 可交独立复审。重点复核射外权威记录、锁 inode/内容持续校验、进程内见证对象绑定、固定模式与稳定共享见证身份，以及拒绝时状态/锚点/权威均不写入。生产外部见证存储仍未选定；整机同时恢复状态、锚点与权威文件的绝对单调性仍依赖未来受保护外部见证；Windows 未运行且共享锁采用保守独占降级。复审通过前停止，不进入 FIX-02，不推送、合并或发布。
- **未解决问题**　生产级外部见证、整机快照绝对单调性、跨平台/Windows 验证、FIX-02 五项和 FIX-03 环境验收仍未解决。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；缓存命中率：未知；实际费用：未知。未估算、未伪造；未调用外部模型 API。

## FIX-01-R3 第三轮授权安全复修

- **批次 / 日期 / 基线 / 当前状态**　FIX-01-R3 / 2026-12-17 / 基线 `8733c6a0b010db00d523786a4261cf2d97eeac8a` / 待高级架构师独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　开始本轮时分支干净；只修改 `src/onemem_connect/state.py`、`grants.py`、`bootstrap.py`、`policy.py`、`__init__.py`、`server.py`；新增 9 项状态与 WeKnora 回归测试；新增本报告并更新本交接。未修改 SQLite/WeKnora 业务读取、授权存储结构、旧入口、默认启动开关、依赖、生产配置或真实数据；未进入 FIX-02、FIX-03 或 B2。
- **落地接口与架构决定**
  - 01 安装服务权：保留 `ContinuityWitness` 的既有 `observe/advance/replace` 契约，增加安装级 OS 服务权锁。默认 `ProcessContinuityWitness` 持有独占锁，同一安装只允许一个默认服务主体；注入外部可信见证时持有共享锁，多个共享见证进程可并行并通过同一见证同步当前代。两种情况共用同一锁文件，因此默认与外部见证模式不能同时服务或混合恢复。
  - 01 显式拒绝与合法恢复：另一进程无法取得安装服务权时，读取或 `reset_for_recovery()` 返回 `ServiceOwnershipUnavailable`（`service_ownership_unavailable`），且在解析目标、写状态和锚点前拒绝。共享见证模式下，另一进程在同一见证下恢复仍成功；旧状态和锚点还原返回 `StateRollbackDetected`。默认服务 `close()` 时清除该进程内当前代，重新打开含凭据状态必须重新证明连续性；默认服务停止后的合法恢复不会复活旧应用凭据。
  - 09 本地期限：`StateStore._lock()` 按整体剩余单调期限等待状态锁，超时返回 `StateAccessTimeout`，不修改状态、不记为撤销或永久失效。`read()`、`read_verified()` 与 `commit_delivery()` 共享上下文期限；交付栅栏在锁内校验前、后均检查期限。
  - 09 交付替换：新增 `GrantVerificationUnavailable` 基类和 `GrantDeadlineExceeded`，由策略层原样传递，不误映射成 401。`BootstrapService` 在最终复核或本地检查超时时丢弃已组装结果，返回 `unavailable`、空条目、空版本。受限 HTTP 在工具调用、最终复核、交付栅栏和提交后写出前都检查期限；响应已序列化但提交前到期时，不发送该正文。网络调用和 socket 写出仍不持有授权锁；期限内确认撤销时返回 401，撤销已提交但复核跨期时当前请求可返回 `unavailable` 零正文并在下一次请求返回 401。
- **命令、环境、发现数、通过与失败数**
  - `python3.12 -B -m unittest discover -s tests -q`：发现 407，通过 407，失败 0，错误 0，跳过 0（41.600 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 407，通过 405，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，46.232 秒）。
  - `review_fix01.py`：Python 3.12 与 3.9.6 的默认见证、文件见证均为 6/6；末次期限用例约 1.501–1.506 秒。
  - `review_fix01_r2.py`：两个 Python 版本均为 4 通过、1 项预期失败；唯一失败是原脚本要求“默认见证子进程恢复成功”。新契约明确拒绝并给出独立项目断言：`ServiceOwnershipTests` 验证具体错误码、状态/锚点未改写、默认/共享双向混用阻断、共享见证恢复成功、合法恢复后旧凭据失败；`test_connect_weknora.py` 的 3 项期限测试通过，原脚本的期限锁等待也改为 `unavailable` 零条。
  - `review_b1.py`：通过 2，失败 5，执行错误 0；5 项均为继续保留的 FIX-02 失败。
  - `project_brief_replay.py`：20/20、0/20、10/10；`bootstrap_baseline.py`：4/34/1004 条和 `complete=true` 保持；`git diff --check` 通过。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora**
  - SQLite 临时实库、真实回环集成和跨进程测试随全量通过；未改动业务库、schema 或读取语义。
  - 模拟 WeKnora 与本地回环测试全部通过；原有撤销交付顺序、目标不可用降级、目录—详情互证和写锁外查询保持通过。
  - 真实隔离 WeKnora、真实 TLS、系统凭据、真实客户端/模型和发行制品未验证，仍属 FIX-03。
- **授权、只读、撤销、打包与回退的实际观察**
  - 默认服务存活时，另一默认进程与外部见证进程都不能读取或恢复该安装；共享见证服务存活时，默认见证进程不能加入；共享见证对等进程仍可恢复。
  - 超时只影响当前核验：响应无正文且状态未改；若期限内已确认撤销则 401，若远端回调提交撤销后查询跨期则当前可为 `unavailable` 零条、下一次请求 401。
  - 无 schema/锚点版本迁移、无新依赖；回退到 `8733c6a` 会重新暴露跨进程默认见证接受旧凭据和锁等待超期限发送正文的问题，不得据此发布。
- **阻断项、待复核决定、下一批入口**　FIX-01-R3 可交独立复审。重点复核安装服务权独占/共享语义、默认与外部见证混用阻断、合法恢复后旧凭据失效，以及最终读锁/交付栅栏/提交后期限的零正文结果。生产外部见证存储选型仍未确定；Windows 当前保守使用独占服务锁，共享见证多进程并发未验证。复审通过前停止，不进入 FIX-02，不推送、合并或发布。
- **未解决问题**　生产外部见证存储待架构确认；FIX-02 五项已知失败继续保留；FIX-03 真实环境与发行验收未完成；Windows 共享见证并发未验证。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；缓存命中率：未知；实际费用：未知。未估算、未伪造；未调用外部模型 API。

## FIX-01-R2 第二轮授权安全复修

- **批次 / 日期 / 基线 / 当前状态**　FIX-01-R2 / 2026-12-17 / 基线 `55eba81f8f8bfc56de75cb04788a34dfa8d95193` / 待高级架构师再次独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　开始本轮时分支干净；只修改 `src/onemem_connect/state.py`、`grants.py`、`bootstrap.py`、`policy.py`、`weknora_source.py`、`__init__.py`、`server.py`、新增 `deadline.py`；更新测试夹具及状态/授权/WeKnora 测试；新增本报告并更新本交接。未触碰 FIX-02、FIX-03、B2、默认启动开关、真实数据、真实密钥或生产配置。
- **落地接口与架构决定**
  - 01：连续性见证从“按可恢复的 state_id 存 epoch”改为按安装存储命名空间保存唯一当前代 `(state_id, epoch)`。`reset_for_recovery()` 通过 `replace()` 显式换代，旧安装最后一份完整状态+锚点返回 `StateRollbackDetected`；`initialize()` 要求见证为空；换代文件写入与见证更新之间崩溃时失败关闭并允许再次显式恢复。
  - 02 交付边界：`StateStore.commit_delivery()` 用共享状态锁执行本地有界校验，撤销使用独占锁；服务端先序列化响应，再提交交付边界，最后写出。撤销先提交则丢弃正文并 401；交付边界先完成则响应已按顺序进入传输。远端请求和 socket 写出均不占用授权锁。
  - 02 目标不可用：新增 `GrantTargetUnavailable`，仅当本地授权/设备/条目/期限仍有效而目标身份无法核验时产生；受限 `memory_bootstrap` 返回 200、`unavailable`、零条、空版本，不交付已组装正文；目标替换仍 401，可信端试读保留 503 语义。
  - 03：目录与详情通过共同可比的更新时间/修订/版本/内容摘要贯通验证；无可比字段或值冲突的条目停发，独立项可 `partial`；生命周期相关记录冲突时整组 `unavailable`。
  - 09：新增 `onemem_connect.deadline`，受限请求在首个远端操作前建立单调截止时间；认证、扫描、目录/详情回源、清单及发送前复核共享剩余预算。超时转为 `unavailable` 零条。
- **命令、环境、发现数、通过与失败数**
  - `python3.12 -B -m unittest discover -s tests -q`：发现 398，通过 398，失败 0，错误 0，跳过 0（34.594 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 398，通过 396，失败 0，跳过 2（`OK (skipped=2)`，40.959 秒；两项均为既有 `tomllib` 条件跳过）。
  - `python3.12 -I -B review_fix01.py "$PWD"`：6/6 通过；期限用例 1.508 秒，7 次查询后 `unavailable` 零条。
  - `python3.12 -I -B review_fix01.py "$PWD" --file-witness`：6/6 通过；期限用例 1.503 秒。
  - Python 3.9.6 下 `review_fix01.py` 默认与文件见证各 6/6 通过（期限 1.507 秒）。
  - `python3.12 -I -B review_b1.py "$PWD"`：通过 2（`test_catalog_revision`、`test_last_check_revoke`），失败 5，执行错误 0；5 项为 FIX-02 的 05、06、07、08、10，继续明确保留。
  - `project_brief_replay.py`：20/20、0/20、10/10；`bootstrap_baseline.py`：4/34/1004 条及 complete=true 保持基线；`git diff --check` 通过。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora**
  - SQLite 临时实库及真实回环集成全部通过；业务库、schema 与只读行为未改变。
  - 模拟 WeKnora 36/36；覆盖目录/详情双向滞后、同版本、无共享字段、独立项保留、目标 503 恢复、共享期限及写锁外查询。
  - 真实隔离 WeKnora、真实 TLS、系统凭据、真实客户端/模型和发行制品未验证，仍属 FIX-03。
- **授权、只读、撤销、打包与回退的实际观察**
  - 恢复换代后旧应用 401、旧设备认证失败、待领取申请不签发；新代正常重开保留。
  - 应用撤销、设备撤销、到期在最终本地快照之后先提交时，当次响应 401 且无正文；另一合法设备继续正常读取。
  - 最后目标 503 时返回空 `unavailable`，原有效授权在目标恢复后可重试成功；不再出现 ready 正文。
  - 状态 schema/锚点版本未变，无迁移；新增 `deadline.py` 为标准库模块，无需改依赖或打包清单。回退会重新暴露五项问题，不得据此发布。
- **阻断项、待复核决定、下一批入口**　FIX-01-R2 可交独立复审。重点复核：交付边界线性化语义、目标不可用与授权失效分离、目录—详情版本共证规则、安装当前代见证契约；生产单调见证存储选型仍未确定，未擅自增加强制基础设施。复审通过前停止，不进入 FIX-02、不发布、不合并主分支。
- **未解决问题**　生产连续性见证实现待架构确认；FIX-02 全部（含保留的 5 项独立失败）；FIX-03 真实环境与发行验收；真实 WeKnora 版本字段语义、真实 TLS/Keychain/客户端/模型和真实远端时延未验证。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；缓存命中率：未知；实际费用：未知。未估算、未伪造；未调用外部模型 API。

## FIX-01 授权安全与数据一致性

- **批次 / 日期 / 基线 / 当前状态**　FIX-01 / 2026-12-17 / 基线 `b6c423629ea75983197ca60e814ffd9a9a563f09` / 待高级架构师独立复审；B1 仍不得发布。
- **改动文件与已有用户改动的边界**　修复前 `main` 工作区干净，无用户未提交修改。本次仅修改 `src/onemem_connect/state.py`、`grants.py`、`pairing.py`、`weknora_source.py`、`__init__.py`；新增/修改连接安全测试、`tests/connect_continuity_helpers.py`（仅测试夹具）与 `tests/connect_integration_harness.py`；新增本报告并更新本交接。未修改 SQLite/WeKnora 旧业务读取路径、旧 MCP 工具、控制台 UI、模型配置、依赖或正式启动入口；未访问真实用户记忆、生产数据库、真实密钥或个人配置。
- **落地接口与架构决定**
  - 问题 01：新增可注入的 `ContinuityWitness`（单调高水位 `state_id/epoch`）与默认 `ProcessContinuityWitness`。`StateStore.read()` 在锚点校验后验证连续性见证；旧状态+旧锚点同时恢复且见证代次更高时返回 `StateRollbackDetected`；无可信见证的新进程面对含设备/授权/请求的状态返回 `StateRecoveryRequired`，失败关闭。未擅自选定/引入系统 Keychain、TPM 或远端见证；生产存储选择待架构确认。
  - 问题 02：`GrantsService.revalidate_grant`、`authenticate_app_token`、`owner_trial_context` 在可能阻塞的目标核验后重新读取本地快照，重新核对设备、应用、授权请求、epoch、期限、安装/目标、绑定版本、清单、条目和能力；受限 MCP 最终写出前再次复核。
  - 问题 03：WeKnora 最终目录比对全字段规范 JSON 摘要及版本/修订证据；同 ID 变化会重读最终原文并重算生命周期，变化项及依赖停发，独立项可 `partial`；缺少版本证据或无法证明一致性时整组 `unavailable` 零条。
  - 问题 09：目标身份在授权写锁外解析为不可变 `TargetIdentity`，锁内只做纯比较；期间 epoch 变化则冲突重试并重验状态，过时审批不提交。WeKnora 目标身份查询共享扫描整体期限（`resolve_until`）。
  - 仅测试夹具 `FileContinuityWitness` 放在状态/锚点之外模拟备份域外见证，不进入发行包，不作为生产实现。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -q`：Python 3.12.13 / macOS arm64，发现 388，通过 388，失败 0，错误 0，跳过 0（34.646 秒）。
  - `/usr/bin/python3 -B -m unittest discover -s tests -q`：Python 3.9.6，发现 388，通过 386，失败 0，错误 0，跳过 2（`OK (skipped=2)`，41.393 秒；两项均为既有 `tomllib` 条件跳过）。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。
  - `python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条样本，偏好标题 2/0/0、个人标题 0/30/30、内部核验 4/34/3 且 `complete=true`。
  - `python3.12 -I -B /Users/fanfan/.codex/worktrees/ddd7/OneMem/docs/development/review_b1.py "$PWD"`：发现 7，通过 2（`Remote.test_catalog_revision`、`Remote.test_last_check_revoke`），失败 5，执行错误 0；5 项均为 FIX-02（05、06、07、08、10），按指令保留并明确列出，未隐藏。
  - `git diff --check`：通过（无输出）。
  - 未执行 FIX-02/FIX-03 的真实 TLS、真实隔离 WeKnora、系统 Keychain、真实客户端/模型、wheel/Docker/跨平台安装包；它们不属于本次修复范围。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**
  - SQLite 临时实库：`test_connect_sqlite.py` 25/25；集成测试使用真实临时 SQLite 与回环 HTTP，验证正常重启保留授权、应用撤销后另一设备仍可读、整份状态+锚点恢复后旧令牌 401 且正文为零；业务库只读不变。
  - 模拟 WeKnora：`test_connect_weknora.py` 32/32；验证同 ID 修改原文/仅版本变化/归档/替代/范围变化、无版本证据、最终目标核验期间撤销/过期/续期替换/绑定变更及目标查询阻塞期间撤销。
  - 真实隔离 WeKnora：未验证。真实客户端/系统凭据/模型采用：未验证。测试夹具不冒充这些环境的结果。
- **授权、只读、撤销、打包与回退的实际观察**
  - 撤销/过期/续期替换/绑定变更在最终目标核验完成前提交时，响应 401 且不含正文或 `structuredContent`；正常路径与另一合法授权不受错误影响。
  - 远端目标查询或 WeKnora 请求阻塞时，可信所有者撤销仍能在不持有授权写锁的情况下完成；恢复后原审批因状态冲突或终态检查不提交。
  - 整份旧状态+旧锚点恢复不再复活旧授权：`/host` 503、旧令牌 401、控制台 503、连接器试读失败且无正文；无外部见证的新进程同样失败关闭。
  - 状态 schema/锚点版本未变、无迁移；新增接口向后兼容（`continuity_witness`、`deadline` 均为可选）。回退到 `b6c4236` 会重新暴露本次四个安全问题，不得据此发布。
- **阻断项、待复核决定、下一批入口**　FIX-01 可交高级架构师独立复审。请重点确认：生产连续性见证采用何种系统级/外部单调存储（本次未擅自引入强制依赖；无见证默认失败关闭）；`FileContinuityWitness` 仅为测试替身；FIX-02 的 5 项独立测试失败保持原状。复审通过前停止，不进入 FIX-02、不发布、不合并到 `main` 或发布分支。
- **未解决问题**　生产级连续性见证存储选型与正式启动接线（后者属 FIX-02/FIX-03）；真实 TLS/隔离 WeKnora/系统凭据/真实客户端与模型/发行制品验证；FIX-02 全部 7 项、FIX-03 全部环境验收。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；缓存命中率：未知；实际费用：未知。本运行无可读的逐任务计量/计费计数器，未估算、未伪造；未调用外部模型 API。

## T01 安装身份、目标绑定与设备状态

- **批次 / 日期 / 基线 / 当前状态**　T01 / 2026-12-15 / `29fcd72` + 工作区 v0.5 设计 / 待独立审查。
- **改动文件与已有用户改动的边界**　当前工作区起点落后 3 个提交且没有开发包，已快进至 `29fcd72`，并从相邻只读工作树保留复制 v0.5 设计文档（`docs/development/`、`docs/MEMORY_BOOTSTRAP_*`、`docs/PASEO_CONNECTION_RESEARCH.md` 及原有文档修订、`tests/bootstrap_baseline.py`）；这些是用户原有设计资料，不是本批改写。本批新增 `src/onemem_connect/__init__.py`、`src/onemem_connect/state.py`、`tests/test_connect_state.py`、`.dockerignore`；修改 `pyproject.toml`、`deploy/Dockerfile`、`deploy/desktop/build.py`、`deploy/desktop/verify.py`、`tests/test_desktop.py` 和本交接。未修改 `server.py`、控制台、旧 RPC、模型设置或任一真实后端，未访问真实 `.env`、用户记忆、密钥或服务。
- **落地接口与 T02 可复用夹具**
  - `StateStore(private_dir, *, clock, target_provider, anchor_dir)`：构造不建文件；仅显式 `initialize()` 启用。`read()` 只读打开，缺失/未启用/失败均不建库、不重建、不清理文件；`read_verified()` 先校验物理目标。
  - 快照为不可变 `StateSnapshot`，含安装、目标、设备与单调 `epoch`，并以只读映射暴露预留的 `grants`/`requests` 供 T02/T03 读取；新状态默认 `devices`、`grants`、`requests` 均为空，设备没有读取权限。`register_device`、`rename_device` 和 `revoke_device` 是合成/内部调用，不开放 HTTP。
  - T02 原子兑换使用 `store.mutate(expected_epoch, change, now=...)`，在回调的候选字典中调用 `store.add_device_to_state(state, label=..., token=..., now=...)`，可同时修改 `requests` 并创建无权限设备；回调抛错或版本冲突不落盘。凭证须为至少 32 字节、无空白的字符串，落盘只有带域分离的 SHA-256 摘要。
  - `revoke_device(expected, device_id, invalidator=...)` 首次撤销递增 epoch 并写 `revocation_version`；`invalidator(state, device_id, revoked_at_utc, new_version)` 与状态在同一锁和同一次提交中执行，可作废 `grants`/`requests`；重复撤销幂等且不重跑回调。设备 30 天有效期从兑换时刻起算，UTC 截止瞬间即失效。
  - `TargetIdentity(backend, physical_id, scope)` 由注入的 `target_provider` 返回。后端、scope 或物理身份摘要任一不符分别抛 `TargetBackendMismatch`、`TargetScopeMismatch`、`TargetReplaced`；提供者异常统一为 `TargetIdentityUnavailable`，不泄露原异常文本。物理身份必须是真实存储身份（例如文件 inode/库标识/实例与主库标识），不能只是路径名；具体 SQLite/WeKnora 解析留给 T05/T06。
  - `rebind_target(expected_epoch)` 为可信本机所有者动作：生成新 `target_id`、递增 `binding_version`、清空 `grants`/`requests`；设备登记保留安装归属且仍无应用权限。T03 授权还必须固定并复核 `target_id` 与 `binding_version`。
  - 稳定错误类型：`StateNotEnabled`、`AlreadyInitialized`、`StateCorrupt`、`UnsupportedStateVersion`、`InsecurePermissions`、`StateRecoveryRequired`、`StateRollbackDetected`、`StateConflict`、`StateWriteError`、`InvalidDeviceLabel`、`InvalidCredential`、`InvalidOwner`、`AuthenticationError`、`DeviceNotFound`、`DeviceNotYetValid`、`DeviceExpired`、`DeviceRevoked`、`RecoveryNotConfirmed` 及目标绑定错误；均只带固定安全消息/版本号，不含路径、原始令牌或物理身份。
- **同路径替换与旧状态恢复**
  - 同路径替换由注入目标提供者返回不同物理身份并在 `verify_target()`/`read_verified()` 中被拒绝；T01 不把路径或文件内 epoch 当作身份证明。目标被替换后需所有者显式 `rebind_target()`，恢复旧授权文件不能自行改绑。
  - 状态文件与 `rollback-anchor.json` 分开存放，默认锚点目录是私有状态目录的同级隐藏目录，均要求目录 `0700`、文件 `0600`（POSIX）。锚点单独记录安装/状态 ID、已提交 epoch 和状态文件字节摘要；读取必须同时匹配。只恢复旧 `connect-state.json` 会触发 `StateRollbackDetected`；锚点/锁缺失或状态超前锚点触发 `StateRecoveryRequired`；损坏或未知格式分别触发 `StateCorrupt`/`UnsupportedStateVersion`，都不返回快照或旧权限。
  - `reset_for_recovery(confirm_rebind=True)` 是受控恢复：重新解析目标并提供新安装/目标/状态 ID，清空设备、授权和请求，重写锚点；旧设备令牌随即认证失败。迁移写入先完整落临时文件并 fsync，再原子替换；替换前失败保留原状态并清理临时文件；状态替换后锚点失败会尽力恢复原状态，否则后续读取因状态超前锚点失败关闭。
  - **未解决的信任边界**：若攻击者或整机快照把状态文件与独立锚点同时恢复到同一旧代，单机本地文件无法从信息上识别；本批没有声称其已受保护。发布前需将锚点放入备份范围外、具有单调性的受保护存储（或外部见证），无法取得该证据时按发布阻断处理，由 T09 复验。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_state.py' -v`：发现 31，通过 31，失败 0（Python 3.12.13，macOS）。
  - `python3.12 -B -m unittest discover -s tests -p 'test_desktop.py' -q`：发现 11，通过 11，失败 0；其中 2 项为本批新增的桌面收录与拒绝凭据/测试库测试。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 183，通过 183，失败 0（原基线 150 + 本批 31 状态 + 2 桌面）。
  - `python3 -B -m unittest discover -s tests -p 'test_connect_state.py' -q`：Python 3.9.6 下发现 31、通过 31，用于核对声明的 ≥3.9 语法兼容。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界查询 0/20、边界 10/10。
  - `python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条临时 SQLite 回放完成；旧首屏偏好标题数分别 2/0/0，个人标题数 0/30/30，内部核验分别 4/34/3 条且 `complete=true`。这是旧行为回归，不代表新协议真实模型通过。
  - `git diff --check`：通过（无输出）；未跟踪文件另以测试与脚本核对。
  - 实际 wheel 构建未完成：离机尝试要求 `setuptools>=61`，本机 Python 3.12 无 setuptools 且离线缓存为空；仅验证了 `pyproject.toml` 包清单和测试，不把构建记为通过。
  - 实际 Docker 镜像和桌面安装包未构建：环境无 `docker`，未下载独立 Python 运行时。Dockerfile 的 `.py`/静态资源白名单、`.dockerignore` 排除规则、桌面 `stage()` 的实际复制结果已由单测核对。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**　状态包本身不导入 `sqlite3`、不使用 socket；独立 `-S` 子进程在审计钩子中禁止导入 `sqlite3`/`_sqlite3` 和 `socket.connect`，完成初始化、设备登记（`weknora` 合成目标）、认证与撤销，未触发后端或网络。未运行真实 SQLite/WeKnora 新协议、真实客户端或模型；T01 明确不包含这些能力。
- **授权、只读、撤销、打包与回退的实际观察**　未启用读取不创建私有目录、锚点或数据库；失效目标、错 scope、损坏、未知版本、缺文件、权限扩大均拒绝且原文件保持不变。双进程从同一 epoch 更新只有一个成功，另一个得到 `StateConflict`，无丢失更新。替换前失败保留原文件、无临时文件残留。令牌和物理身份原文未进入状态/锚点/错误。旧入口、SQLite 与 WeKnora 现有路由未改动，新功能只在显式调用私有包时开启。
- **阻断项、待复核决定、下一批入口**　T01 可交独立审查，确认无阻断后再进入 T02；本次按用户要求停止。待复核点包括锚点信任边界与备份策略、是否接受 `rebind_target` 清空全部保留集合、POSIX 私有权限检查在 Windows 上的对应策略。T02 直接复用 `mutate`、`add_device_to_state`、错误码和双时钟夹具，不修改旧 RPC。
- **未解决问题**　(1) 旧状态与锚点整份同时恢复无法由本地文件证明，需部署面外部单调锚点并在 T09 做恢复演练；(2) 真实物理目标身份提供者及两种后端接入属于 T05/T06；(3) 实际 wheel、Docker 镜像、跨平台桌面制品及 Windows `msvcrt` 锁路径未在本机执行；(4) 原始凭证安全存储、短码/授权/受限路由均待后续批次，未宣称可用。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务 token/计费计数器，按总计划「拿不到计量就写未知」记录，不作估算；无外部模型 API 或真实服务调用，无供应商重试。

## T09 双后端集成、验收与回退

- **批次 / 日期 / 基线 / 当前状态**　T09 / 2026-12-17 / `a9d3555`（T01–T08）+ T09 实现 / 受阻（自动化集成通过，发布阻断未关闭）。
- **改动文件与已有用户改动的边界**　保留 T01–T08 与原有设计资料，未修改 `src/` 生产实现、默认启动路径、数据库、模型设置、旧 RPC 或真实服务。新增 `tests/connect_integration_harness.py`、`tests/test_connect_integration.py`、`tests/connect_t09_benchmark.py`、`docs/development/T09_ACCEPTANCE_REPORT.md`；修改本交接。T08 复核先跑 `test_connect*.py` 现有 201 项，全部通过；未复现需改生产代码的新缺陷。全套仅用临时 HOME、随机 loopback 端口、合成 SQLite/模拟 WeKnora 数据，未读取真实 `.env`、私人记忆、真实密钥或外部服务。
- **落地接口与可复用夹具**
  - `tests/connect_integration_harness.py` 启动真实 `MCPHTTPHandler`、真实可写/只读 `ConsoleServer/Handler` 和真实 `ConnectRuntime` 子进程；支持 SQLite、只读 loopback 模拟 WeKnora、独立 UUID/状态及确定性测试密钥。`stdio` 模式用生产 `Connector.for_connection` 与 `stdio_bridge` 做跨进程客户端，凭据仅写入标注为 synthetic-test-only 的 0600 临时文件，不冒充 macOS Keychain。
  - `tests/test_connect_integration.py` 的 `IntegrationBase` 提供临时 SQLite 初始化、模拟 WeKnora HTTP 服务、真实连接器 HTTPS 适配器、可信控制台会话、合成 P1–P4/私人项目/凭据样式记录和脱敏文件扫描。测试专用 `X-OneMem-Test-Source` 仅在测试夹具中让同一台机器的两个回环客户端拥有不同来源；生产仍只从传输取得来源。
  - `tests/connect_t09_benchmark.py` 对 0、30、1,000、1,001、10,001 条同范围合成记录各执行新进程冷读、10 次预热和 100 次真实回环 HTTP 读取，输出 P50/P95、状态与覆盖原因；只测服务返回，不推断模型采用。
  - 独立报告：[T09_ACCEPTANCE_REPORT.md](T09_ACCEPTANCE_REPORT.md)，含 I/A/U 映射、R12–R14 分环境结论、性能原始结果、发行导入和回退演练。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect*.py' -v`：212/212，通过 0 失败（Python 3.12.13，macOS arm64；含 T09 11 项）。
  - `python3.12 -B -m unittest discover -s tests -p 'test_console_connect.py' -v`：8/8，通过 0 失败。
  - `python3.12 -B -m unittest discover -s tests -q`：372/372 通过。`/usr/bin/python3 -B -m unittest discover -s tests -q`（3.9.6）：372 项，`OK (skipped=2)`；两项均为无 `tomllib` 的条件跳过，不计为通过。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条，偏好标题 2/0/0、个人标题 0/30/30、内部核验 4/34/3 且 `complete=true`。
  - `python3.12 -B tests/connect_t09_benchmark.py`：SQLite P95 为 5.144–12.822 ms；本地模拟 WeKnora P95 为 6.765–45.333 ms；10 组共 1,000 次测量无传输/协议失败。SQLite 1,001 仍 ready，10,001 为 unavailable；模拟 WeKnora 1,001/10,001 为 unavailable。均为本机回环服务证据，不是实际远端或模型时延。
  - 实际 wheel 未生成：`uv build --offline` 因缓存无 `setuptools>=61` 失败，`pip wheel --no-build-isolation` 报 `Cannot import 'setuptools.build_meta'`。实际 Docker/桌面安装包未生成：无 `docker`/`podman`、无 Go、无 `build/runtimes`。已按 `pyproject.toml`、Dockerfile 三组 COPY、生产 `desktop/build.stage()` 生成临时布局并以 `-I -B -S` 实际导入全部模块、执行连接器/server/launcher `--version`，均通过；不把静态布局导入写成镜像/安装包构建通过。
  - `git diff --check`：通过（无输出）。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**
  - SQLite 实库（真实临时文件 + 真实回环 HTTP/控制台/子进程）：默认关闭时新路由 404、旧 `/mcp` 200；启用后旧令牌仍可访问旧入口，而设备/应用令牌互不通用。两台合成设备、A/B 与第二台同名应用隔离、P1/P2/P3 精确输出、撤销 A 后 B/D2 可用、撤销设备和跨进程重启、跨进程 stdio、同路径换库 401、缺库 unavailable 且不创建文件、恢复后同一授权可读均通过。业务 DB、归档、伴随 history/job/receipt 原字节或逻辑摘要不变，隐藏文本/密钥零命中。
  - 本地模拟 WeKnora（真实 loopback HTTP 替身，只开放主库元信息/目录/详情）：SQLite 未在启动时导入；仅发 GET、无 chunks/搜索；主库/项目精确 scope、同名异目标、A/B 隔离、仅索引 partial、2 秒目录延迟触发 unavailable、恢复 ready、最终回源挂起时撤销 A 后释放仅返回 401 且无正文、B 精确到期拒绝均通过；模拟文档集前后摘要一致，响应/错误/审计/状态/配置/日志无 API Key 或隐藏标记。
  - 真实隔离 WeKnora：未验证，未连接任何真实实例；仍缺列表响应形状、创建时间/排序稳定、原文回源、超时和真实性能证据。
  - 真实客户端/系统 Keychain/模型：未验证。跨进程客户端使用测试凭据文件替身验证了同一 `Connector.for_connection`/`stdio_bridge` 路径；T08 浏览器证据仍只代表本地模拟。服务成功返回、连接器试读和模型采用分开记录：试读后 `model_adopted=0`，只有显式 `record_model_adoption` 才变为 1。未以人工构造回答或空结果冒充真实首轮采用。
- **授权、只读、撤销、打包与回退的实际观察**
  - 撤销与竞态：撤销 A 后立即 401，连接器删除本地应用凭据；B/D2 不受影响；撤销设备保留登记并显示 revoked/active_grant_count=0；读中撤销丢弃已计算正文。跨进程 stdio 在服务重启后仍可读合法 B，撤销后新进程失败并删除应用凭据，缺凭据重启失败关闭。
  - 回退：默认关闭新服务时 `/memory-connect/v1/host` 与 `/memory-connect/mcp` 均 404，旧入口继续可用。只恢复旧 `connect-state.json` 时锚点检测生效，服务 503、旧令牌 401。配置外部编辑不覆盖；备份可恢复原字节；敏感原配置中止且无备份。
  - **整份回滚阻断**：同时恢复旧 `connect-state.json` 与旧 `rollback-anchor.json` 后，已撤销授权重新可读。`test_full_state_and_anchor_snapshot_restore_remains_release_blocker` 明确刻画该行为；现有本机双文件无法证明整机快照年龄，修复需备份范围外且攻击者不能回滚的单调见证/外部见证。
  - 发行：精确静态 Python、Dockerfile COPY、桌面 stage 布局均实际导入并可执行版本入口；控制台新资产与 `onemem_connector.py` 均在清单。因缺实际构建依赖/运行时，wheel、镜像、`.pkg`/`.deb`/Windows Setup 未实测，且真实 TLS/Keychain/WeKnora/客户端/模型未测。
- **阻断项、待复核决定、下一批入口**　T09 自动化与报告可交独立审查，但 **B1 不得发布**：(1) 状态+锚点整份旧快照可复活授权（P0）；(2) 真实 HTTPS/TLS、真实隔离 WeKnora、系统 Keychain、真实客户端与模型采用未验证（P0 发布门）；(3) 实际 wheel、容器与跨平台安装包未构建/运行（P1）；(4) Windows/Linux 锁与安装路径未执行；(5) 性能只测本机回环服务，无真实远端/模型样本。下一入口是独立复核本报告并决定外部单调见证和真实隔离环境的验收方式；B2 自动加载、项目工具、扫码/中继不进入本批。
- **未解决问题**　T01 全量双文件回滚边界仍在；T06 的真实 WeKnora 响应、并发窗口和容量策略仍未在实库确认；T08 的真实 TLS/Keychain/客户端未验；实际发行制品未生成。不得用本批模拟/回环通过替代真实环境或模型发布判定。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务计量，按总计划记录为未知；没有外部模型 API 或真实服务调用。

## T08 新电脑连接器与应用配置

- **批次 / 日期 / 基线 / 当前状态**　T08 / 2026-12-17 / `150d71f`（T01–T07）+ T08 工作区实现 / 待独立审查。
- **改动文件与已有用户改动的边界**　保留 T01–T07 与全部既有文档。本批新增 `src/onemem_connect/connector.py`、`src/onemem_connector.py`、`src/onemem_console/remote_config.py`、`src/onemem_console/client_connect.py`、`src/onemem_console/connect-client.html`、`src/onemem_console/client-connect.css`、`src/onemem_console/client-connect.js`、`tests/test_connect_client.py` 和 `docs/assets/console-client-connect-{1280,390,trial-1280}.png`。修改 `src/onemem_connect/__init__.py` 导出、`src/onemem_console/__init__.py` 的固定动作/HTTP 路由与会话隔离、`src/onemem_console/clients.py` 的无 `env` TOML 条目、`pyproject.toml`、`deploy/Dockerfile`、`deploy/desktop/build.py` 和本交接。新端只运行 `onemem_connector.py` 独立入口；未改 `server.py`、旧 MCP/工具、正式启动注入、数据库、模型设置、采集或默认客户端接入流程；未读取真实 `.env`、个人记忆、密钥或连接真实服务。
- **落地接口与契约**
  - `HTTPSJSONTransport` 使用标准库 `http.client.HTTPSConnection` 与 `ssl.create_default_context()`，强制证书与主机名校验，不跟随 3xx，不把 `Authorization` 发往第二个目标；响应上限 256 KiB，TLS/超时/网络异常只返回固定安全错误，不回显域名、证书或异常正文。`normalize_https_origin` 只接受明确 HTTPS origin，拒绝账号、路径、查询、片段、反斜线、百分比编码与非法端口。
  - `Connector` 只持有本机连接别名；首次先请求公开 `/memory-connect/v1/host`，核对 `installation_id` 后才允许携凭据请求。地址变化必须 `recheck_address=true` 且仍匹配原主机标识；同地址身份变化直接 `identity_changed`，不得自动重绑或重开权限。配对、授权申请和兑换遵守服务端间隔、429 `Retry-After`、取消、拒绝、过期与单次领取终态；设备登记完成返回 `active_grants=0`。持凭据请求前再次核对 pinned host，并按本次批准对象领取各自的应用凭据。
  - 每个应用独立申请、领取、试读、绑定到自己的本地连接别名；共享同一设备登记。`trial` 固定走 `initialize → tools/list → tools/call(memory_bootstrap)`，只接受唯一工具 `memory_bootstrap` 与白名单参数/结果，不缓存正文；撤销或 401/403 后删除本地应用凭据，后续调用立即失败且旧内容可由界面清除。配置成功、试读成功、应用已请求、模型已采用分别记录；`record_model_adoption` 只能显式调用，不由试读推断。B1 不安装自动注入钩子。
  - `Connector.for_connection(alias)` 为配置中的按需 stdio 启动项解析本地状态并仅转发 `initialize`、`notifications/initialized`、`ping`、`tools/list` 与 `tools/call(memory_bootstrap)`；其他工具、方法和参数在连接器侧拒绝。stdio 单行上限 16 KiB，超长行会排空并返回固定 JSON-RPC 错误，不读入无限缓冲。连接器模块不含 SQLite 导入路径、项目/采集/所有者能力。
  - 凭据存储：`MemoryCredentialStore` 仅限进程生命周期；macOS 默认 `MacOSKeychainCredentialStore` 固定调用系统 `/usr/bin/security`，读取用 `find-generic-password -w`，写入用 `security -i` 通过 stdin，密钥不出现在参数、状态、配置、备份或错误中。`default_credential_store()` 仅在 macOS 且固定系统二进制存在时返回 Keychain，其余平台返回内存存储。`persistent_config_supported=false` 时向导仍可完成本进程试读，但预览/写入配置固定返回 409 `credentials_required`。`--session-credentials` 或显式 `ui --profile-dir` 强制使用会话凭据，避免生成只能启动默认 profile 的别名配置。
  - `ConnectorStateStore` 只保存非敏感元数据：目录 `0700`、状态 `0600`、拒绝状态/目录/锁文件符号链接与宽权限，校验版本、来源规范化、应用/连接/孤立授权/事件字段并拒绝任何 token/secret/code 键。写入使用进程内锁 + 跨进程文件锁、同目录临时文件、`fsync` 和原子替换；失败保留旧文件并清理临时文件。设备/应用令牌与私有兑换码只在凭据存储或当前进程内。
  - `RemoteConfigPlanner` 复用 `clients._read/_parse/_fingerprint/_save`，为 Codex TOML 保留无关注释/条目，为其他 JSON 保留无关设置与已有本机 OneMem 条目。预览签发一次性随机 ticket（默认 300 秒），写入前重新解析并比较配置指纹；外部编辑、原文件变化、同名非远程条目、重复别名或保存失败都不覆盖原文件。原配置命中常见密钥模式时在创建备份前中止；非敏感备份保留原字节。生成的条目只有解释器、连接器脚本与 `stdio --alias <alias>`，不含 URL、数据库路径、令牌、环境变量或模型设置。
  - `ClientConnectConsole` 是独立固定动作面，只接受 `client_*` 动作；主机控制台 `Console.call` 不暴露向导，对合法 `client_*` 或携带 `scope` 的调用均拒绝。HTTP 使用随机会话 Bearer、CSRF、Host/Origin 校验、`no-store`、CSP 与 `127.0.0.1` 绑定，远程授权失败不会冒充本机会话 401。服务器用锁序列化重叠请求。向导只用 `createElement/textContent`（无 `innerHTML`），对发现、配对、授权轮询、试读与配置预览使用请求代次清理晚到响应；撤销/失败先清空旧试读，取消配置后展示待可信端撤销的孤立授权。页面只展示所应用，不预载候选正文。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_client*.py' -v`：发现 32，通过 32，失败 0（Python 3.12.13，macOS arm64）。覆盖 HTTPS/重定向/主机身份/地址变化、配对与限流终态、两应用独立凭据与撤销、Keychain 参数脱敏、状态损坏/权限/符号链接/原子失败/并发、配置冲突/外部编辑/敏感备份/保存失败/过期、控制台 HTTP/CSRF/序列化、stdio 限制/重启缺凭据失败关闭，以及无 SQLite 导入的 `-S` 子进程检查。
  - `python3 -B -m unittest discover -s tests -p 'test_connect_client*.py' -q`：Python 3.9.6 发现 32，输出 `OK (skipped=1)`；唯一跳过为 Python <3.11 不含 `tomllib` 的 Codex TOML 解析用例，不计为通过。
  - `python3.12 -B -m unittest discover -s tests -p 'test_console*.py' -q`：43/43；`test_desktop.py`：11/11；`node --check src/onemem_console/client-connect.js` 与四个新增 Python 模块的 `py_compile` 均通过。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 361，通过 361，失败 0（上一批 329 + T08 32）。`python3 -B -m unittest discover -s tests -q`：发现 361，输出 `OK (skipped=2)`（既有 `tomllib` 跳过 + 本批 Codex TOML 跳过）。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条临时 SQLite 回放完成，旧首屏偏好标题 2/0/0、个人标题 0/30/30、`verified_ids=3/3/3`、`examined=4/34/3` 且 `complete=true`。
  - 浏览器脚本环境：macOS arm64，系统 Python 3.9.6 Playwright 驱动本机无头 Chromium；真实 `ClientConnectConsole/ConsoleServer/Handler` 监听临时 `127.0.0.1`，连接器经 `RuntimeHTTPSHarness` 模拟 HTTPS 并调用真实内存 T02–T07 处理器。全流程通过：主机发现与人工确认、短码批准与零授权、Cursor 申请/批准/试读 P1/P2、配置预览与确认写入、外部撤销后旧试读清空、Claude 取消后展示孤立授权并由可信端撤销、晚到旧地址发现响应不覆盖新选择。1280/768/390/360 页面与外壳横向溢出均 0，`pageerror=0`；脱敏合成截图：[主页面 1280](../assets/console-client-connect-1280.png)、[主页面 390](../assets/console-client-connect-390.png)、[试读与证据 1280](../assets/console-client-connect-trial-1280.png)。
  - 实际 wheel、Docker 镜像、桌面安装包和跨平台构建未执行；本机用 `package_files/stage()` 验证 `onemem_connector.py`、新增 console 资产与 `onemem_connect/connector.py` 会进入发行清单。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**
  - SQLite：本批状态文件是独立非敏感 JSON，不打开 SQLite；子进程审计钩子禁止导入 `sqlite3`/`_sqlite3` 时，连接器导入与缺别名 CLI 失败路径仍通过。T08 浏览器/夹具中的记忆条目来自 `SyntheticMemorySource`，没有验证真实 SQLite 用户库。
  - 模拟 WeKnora：本批未访问 WeKnora 或任何实际后端；受限 MCP 结果只来自内存 handler。真实隔离 WeKnora 与 T06 的响应形状、原文和生命周期问题继续未验证。
  - 真实 TLS/HTTPS：未与真实证书服务联网；单测只验证 `ssl.CERT_REQUIRED`/主机名开启、固定 TLS 错误、禁止重定向和大小上限。不能据模拟传输宣称真实 TLS 互通已验证。
  - 真实客户端/系统 Keychain/模型：未启动 Codex、Claude Code、Cursor、WorkBuddy，也未修改真实 Keychain 或观察模型采用；macOS Keychain 适配只经 mock runner 验证密钥不进 argv/错误。真实客户端首轮新会话、凭据守卫提示和配置回退由 T09 或获准的真实隔离环境补验。
- **授权、只读、撤销、打包与回退的实际观察**
  - 凭据边界：本机状态、配置条目、备份与 CLI 错误不含设备/应用令牌、兑换码或候选正文；配置条目也不含服务地址，仅有锁定的别名启动项。浏览器只在明确的主机发现/状态界面显示用户输入的服务地址，候选正文只在已授权后的显式试读响应中出现。原配置含密钥时无备份、无写入；非敏感原配置的外部修改、同名冲突、重复别名与保存失败均保留原字节。配置写入仅在显式确认后发生，取消不会创建配置文件。
  - 撤销与重启：仅撤销应用 A 时应用 B 的独立凭据和读取保持有效；撤销后 A 的旧令牌认证失败、连接器删除本地凭据且不返回缓存。重启时若受保护的应用凭据缺失，`for_connection` 仍可加载别名但首次 MCP 调用固定失败关闭，不返回正文；恢复旧配置也不会复活服务器已撤销的授权。取消未写入配置的授权会先删除本地凭据并记录孤立授权，只把实际撤销留给可信端所有者。
  - 回退：`server.py` 与新端默认启动路径未接 T08；不运行 `onemem_connector.py`、不调用 `client_*`、不写远程配置时，T01–T07 与旧本地模式保持原有行为。配置备份和一次性 ticket 提供文件级恢复；本批没有自动迁移旧配置或安装常驻服务。
- **阻断项、待复核决定、下一批入口**　T08 可交独立审查；在真实 TLS、系统凭据和客户端补验前不要把新端标为已上线。请重点复核：(1) macOS Keychain 在真实系统上的首次授权、ACL 和并发命令行为；(2) 同名旧远程条目在仅有 basename/alias 特征时的替换策略是否足够保守；(3) 无持久凭据平台明确禁用配置、而 macOS 默认 Keychain 的产品取舍；(4) 已写配置后撤销授权仍保留客户端别名、要求重新申请而非自动删除，是否符合用户预期。确认无阻断后的下一批为 T09：真实隔离环境、跨进程重启/恢复、回退演练、发行包与真实首轮读取验收；本批不提前宣称这些结果。
- **未解决问题**　(1) 真实 TLS/HTTPS、真实隔离 WeKnora、真实 SQLite 用户库和真实客户端/模型尚未执行；(2) 实际 wheel、Docker 镜像和桌面制品未构建/验证跨平台；(3) Windows 持久凭据未实现，Linux/非 macOS 默认只保留进程凭据并禁用持久配置；(4) T01 状态与锚点同时回滚、T05/T06 的真实恢复窗口和既有平台锁风险继续存在；(5) 新端没有自动安装钩子或常驻守护，符合 B1 手动试点范围。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露逐任务计量，不作估算；无外部模型 API 或真实服务调用。

## T07 控制台可信审批、试读与双主题

- **批次 / 日期 / 基线 / 当前状态**　T07 / 2026-12-15 / `29fcd72` + 工作区 v0.5 设计 + T01–T06 未提交实现 / 待独立审查。
- **改动文件与已有用户改动的边界**　保留 T01–T06、用户原有 v0.5 设计及全部未提交改动。本批新增 `src/onemem_console/memory-connect.js`、`tests/test_console_connect.py` 和 15 张脱敏截图 `docs/assets/console-connect-*.png`；修改 `src/onemem_connect/owner.py`（只增加 `host_info`、待审授权的 `device_label` 与设备详情 `last_agent_read_at` 的安全摘要）、`src/onemem_console/__init__.py`（增加 `connect_host`、`connect_trial_grant`、`ConnectIssue`/`ConnectPermissionError`、安全 429/503 响应和 session 的 `connect` 可用性）、`src/onemem_console/app.js`、`src/onemem_console/capture.js`、`src/onemem_console/index.html`、`src/onemem_console/style.css`、`docs/development/HANDOFF.md`。未修改 `server.py`、旧 RPC/旧工具、本地客户端配置修改流程、SQLite/WeKnora 后端、模型设置或正式启动入口；未读取真实 `.env`、个人记忆、密钥或连接真实服务。本批所有测试/浏览器夹具使用临时目录、合成条目和内存传输。
- **落地接口与 T08 可复用的契约**
  - `OwnerService.host_info(context)` 接受本机可信上下文并返回且仅返回 `{installation_id, protocol_version:"v1", connection_methods:["https-direct"]}`；不返回后端、目标、scope、物理身份或凭据。控制台动作 `connect_host` 只在该认证会话中调用，公开 `/memory-connect/v1/host` 仍不含后端，未认证/只读/项目锁定/无所有者的行为由服务端强制。
  - `Console` 的 `CONNECT_ACTIONS` 新增读取动作 `connect_host` 和 `connect_trial_grant {grant_id, max_chars?}`；`connect_trial_grant` 直接调用 `OwnerService.trial_grant`，通过 `bootstrap.trial` 事件与 `bootstrap.call` 分开。`connect_preview_grant_state` 继续用于可信端查看当前授权实际可核验条目。现有 `connect_devices/device/pending_pairings/lookup_pairing/decide_pairing/pending_grants/preview_grant/decide_grant/revoke/events` 语义不变；`connect_pending_grants` 响应补充 `device_label`，不含正文/令牌；`connect_device` 的 `applications[].last_agent_read_at` 只取该 `grant_id` 最近一次成功（`ready/partial/empty`）的 `bootstrap.call` 时间，试读和 `unavailable` 不计入。
  - Console 只从已认证本机会话构造 `OwnerSession(local=True, project_locked=False, writable=本机管理模式)`；管理页只读会话仍可查看、核对短码、显式预览和试读，`connect_decide_pairing`、`connect_decide_grant`、`connect_revoke` 由 `connect_owner` 作者器和 `_connect_call` 双层拒绝。项目锁定或未注入 `connect_owner` 时 `session.connect.enabled=false`，任何直接调用 `connect_*` 都 `PermissionError`，页面不挂载该功能。
  - 浏览器可读错误保持固定安全文本：`ConnectIssue` 支持状态 409/429/503 与 `Retry-After`；短码错配/拒绝等 `ConnectPermissionError` 仍为 `PermissionError` 子类但 403 响应只带固定 `code/message`；未授权、异常正文、文件路径、API Key、原始短码/兑换码/令牌不进入响应。`api()` 仅对 403/429/503 解析服务器固定 message，其他错误保持原有回退。
  - `memory-connect.js` 在 `capture.js` 之前加载，`memoryConnectMount(work,id)` 只在认证后 `session.connect.enabled` 且非绑定时把主机面板插入「接入与采集」顶部；`stopMemoryConnect()` 在离开页面、刷新、登出及模式切换时递增所有请求代次、关闭并清空 `#connectDialog/#connectConfirm`。新面板共用 `:root[data-backend="weknora"]` 变量与 `session.local` 的真实安装选择，不提供角色切换、方案切换、虚构审批或模拟故障按钮。
  - 可信端页面：设备登记区不显示也不自动填入短码，需手动输入 `XXXX-XXXX`；核对后显示匹配请求、主机标识、设备名与绝对期限，要求键盘可操作的勾选确认后才允许登记；拒绝经二次确认。应用申请区逐句列出当前 `available_items`，默认不选；勾选/期限（1 或 24 小时）变化立即作废旧 `preview_version` 并重新请求服务端预览，无选择不能批准；批准使用最新 `manifest_id/manifest_version/preview_version/epoch/item_ids/duration_hours`。已批准但尚未被新端领取的记录显示“已批准·等待领取”而不是可重复审批。
  - 设备详情区分登记状态与在线状态，展示有效授权数、每应用已批准条目、绝对到期时间、最近成功应用读取时间；过期应用给出“新电脑重新申请”说明，离线设备仍可展开并撤销单个应用或整台设备。`connect_trial_grant` 明确标注“可信端试读·不记为应用请求”，与最近应用请求、授权/设备事件分栏。`connect_devices` 有 `next_cursor` 时显示“加载更多设备”。
  - 失效与并发：`memory-connect.js` 对所有条目、标签、设备和事件仅使用 `createElement/textContent`，无 `innerHTML`/`outerHTML`/`insertAdjacentHTML`；加载、短码核对、设备详情、授权预览、试读和确认各有代次令牌，晚到响应按代次与节点存活性丢弃。预览/试读失败、409 撤销、服务不可用、关闭弹窗、外部撤销后重新核验都会先清空正文，再显示固定错误；窄屏不用 `<article>` 以免命中既有 `article{display:none}` 移动样式。
  - 新端边界：本批未伪造新端连接、文件配置写入或角色切换入口；面板明确展示 HTTPS 直连/应用申请约束，以及批准对所应用、条目、期限、本地库/后端/采集无影响的配置影响说明。实际新端连接器、受保护凭据、配置预览/冲突保护与客户端首轮手动验证待 T08 接通；正式启动仍不自动注入 `connect_owner`。
- **浏览器实测与脱敏证据**
  - 环境：macOS arm64，Python 3.9.6 的系统 Playwright 驱动本机无头 Chromium；`tests/test_console_connect.py` 的 Python 3.12 测试不依赖 Playwright，浏览器验收脚本仅使用 `/private/tmp` 内的临时状态。绿色主题使用真实临时 SQLite（4 条合成偏好/习惯），蓝色主题使用 `FakeWeKnoraTransport` 内存替身（同一组合成条目，无 socket），控制台为真实 `Console/ConsoleServer/Handler` 与真实 `OwnerService/StateStore`，测试未使用个人数据、真实密钥或现实服务。

    | 主题 | 1280×900 | 768×844 | 390×844 | 360×844 |
    | --- | --- | --- | --- | --- |
    | SQLite 绿 | [截图](../assets/console-connect-sqlite-1280.png) | [截图](../assets/console-connect-sqlite-768.png) | [截图](../assets/console-connect-sqlite-390.png) | [截图](../assets/console-connect-sqlite-360.png) |
    | WeKnora 蓝 | [截图](../assets/console-connect-weknora-1280.png) | [截图](../assets/console-connect-weknora-768.png) | [截图](../assets/console-connect-weknora-390.png) | [截图](../assets/console-connect-weknora-360.png) |

    全部 8 组主页面浏览器断言 `pageerror=0`、页面/面板/`#maintenance` 横向溢出均 0，计算主题主色分别为 `#146858`/`#205abd`，两种申请卡片均 `display!=none`；初始 DOM 与所有非显式预览接口无候选正文。补充弹窗/试读证据：[SQLite 审批 1280×920](../assets/console-connect-sqlite-approval.png)、[WeKnora 审批 1280×920](../assets/console-connect-weknora-approval.png)、[SQLite 审批 390×844](../assets/console-connect-sqlite-approval-390.png)、[WeKnora 审批 390×844](../assets/console-connect-weknora-approval-390.png)、[SQLite 试读 1280×920](../assets/console-connect-sqlite-trial.png)、[WeKnora 试读 1280×920](../assets/console-connect-weknora-trial.png)、[SQLite 只读核对 390×844](../assets/console-connect-sqlite-readonly-390.png)。截图均为合成数据；新端连接器/配置按钮尚未实现，因此没有把 T08 后续按钮放进生产页面冒充可用。
  - 两套主题交互路径均通过：手动输入短码、键盘 Space 勾选与 Enter 批准、批准后才由夹具兑换设备并刷新显示“0 个有效授权”；打开申请预览默认全不选，勾选 P1/P2 且 24→1 小时重预览，强制让旧响应晚到，界面仍保持最新 2 条选择和可批准状态；批准后旧候选正文从弹窗清空并显示“已批准·等待领取”。展开离线设备验证过期应用与失败入口分开、最近应用读取为预置 `bootstrap.call` 时间；可信端试读只显示已授权 P1、不显示 P2/P3/P4、标注不计入应用请求，事件区与真实应用请求分栏；关闭仍在延迟的试读响应后 DOM 不含晚到正文；外部撤销后点击“重新执行试读”先清空正文，再显示“旧内容已清空”的 409 固定错误；离线整机撤销保留设备登记并显示“已移除/0 个有效授权”；在线设备单应用撤销使该应用令牌失效而设备仍在；只读 390 宽度显示只读提示、无撤销/移除按钮且批准/拒绝均禁用。页面内容无设备令牌、应用令牌、claim code 或短码私钥。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_console_connect.py' -v`：发现 8，通过 8，失败 0（Python 3.12.13，macOS arm64）。`python3 -B -m unittest discover -s tests -p 'test_console_connect.py' -q`：Python 3.9.6 发现 8、通过 8。
  - `python3.12 -B -m unittest discover -s tests -p 'test_console*.py' -q`：发现 43（既有 35 + T07 8），通过 43，失败 0。`python3.12 -B -m unittest discover -s tests -p 'test_desktop.py' -q`：发现 11，通过 11，失败 0；新增打包测试验证 `package_files('onemem_console')` 与 `stage()` 实际复制 `memory-connect.js`、`index.html`、`style.css`。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 329，通过 329，失败 0（上一批 321 + T07 8）。`python3 -B -m unittest discover -s tests -q`：Python 3.9.6 下发现 329，输出 `OK (skipped=1)`（1 项既有 `tomllib` 版本相关跳过，不计为通过或失败）。
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_auth_owner.py' -q`：9/9；`test_connect_weknora.py`：26/26；相关旧路径回归通过。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条临时 SQLite 回放完成；首屏偏好标题 2/0/0、个人标题 0/30/30、`verified_ids=3/3/3`、`examined=4/34/3` 且 `complete=true`，与 T01–T06 一致。
  - `git diff --check` 通过；触及的 8 个源/测试文件另核对 CRLF=0、尾随空白=0、末尾换行存在；`node --check` 覆盖 `app.js`、`capture.js`、`memory-connect.js`，`py_compile` 覆盖 `owner.py`、`__init__.py`、`test_console_connect.py`，均通过。无 `docker`、无离线 `setuptools` wheel 缓存；实际 wheel、Docker 镜像、桌面安装包、真实 TLS/HTTPS 与真实客户端未构建/未执行。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**
  - SQLite：浏览器绿色验收用真实临时 SQLite 文件（合成条目）驱动 `SQLiteMemorySource`；T05 的 25 项临时库来源测试、T07 后端审批/撤销/试读/503 测试通过。未访问任何用户数据库。
  - 模拟 WeKnora：蓝色验收用 `FakeWeKnoraTransport`（仅内存、无 socket）驱动 `WeKnoraMemorySource` 与真实 Console HTTP；验证蓝色变量/标题、逐句回源预览、试读 P1、主库超时返回固定 503 并清空旧预览/保留授权、恢复后同一授权重新试读 ready、公开 `/host` 不含后端。未发真实 TLS 或 WeKnora 请求。
  - 真实隔离 WeKnora：**未验证**，仍无授权测试实例；真实响应形状、`created_at`、排序/分页/超时/性能与同 ID 重建边界沿用 T06/T09 待办。
  - 客户端/新端：**未验证/未接通**。本轮没有真实桌面/CLI 客户端、连接器、模型采用或配置写入；只验证了可信端对真实本机管理 API 的浏览器行为。T08 才接入新端 HTTPS 直连、应用申请、受保护凭据与配置预览/确认；本批不宣称新端可用或模型已采用偏好。
- **授权、只读、撤销、打包与回退的实际观察**
  - 认证与最小暴露：无会话令牌的 `POST /api/connect_*` 返回 401；跨 Origin/Host 403；写动作无/错 CSRF 403；未知角色/scope 字段 400；公开 `/host` 与认证 `connect_host` 均只有三个公开发现字段。`session`、待核对/待审列表、设备摘要、事件记录不含候选正文、API Key、路径、短码或任何令牌。
  - 只读/锁定：只读可直接调用读取与试读但决定/撤销抛 `PermissionError` 且状态不变，页面显示只读横幅、只允许查看/试读、无批准/拒绝/撤销按钮；项目锁定或未注入 owner 时只读/管理动作均服务端拒绝，页面不挂载连接功能。短码错误不落入新权限，429 含固定 `code/message` 与 `Retry-After: 60`。
  - 撤销与失效：离线设备整机撤销同事务失效 1 个有效授权和 1 个待审申请，保留设备登记为 `revoked`、`presence=offline`；另一设备保持有效；单应用撤销不影响同机其他应用。外部撤销后的试读和再核验返回固定 409/旧内容清空；主库/清单 503 不清除有效授权，恢复后同一授权可再次 ready。T01 整份状态+独立锚点同时回滚的本地不可检测风险未在本批消除。
  - 打包与回退：`onemem_console.ASSETS`、`index.html`、Dockerfile `*.js` 规则、`pyproject.toml` package-data 与桌面 `package_files/stage()` 均包含 `memory-connect.js`。`connect_owner` 仍为显式参数，`server.py` 启动不注入；不注入时旧本地客户端接入、采集、项目、旧 21 工具、旧 HTTP/stdio 与真实配置保持旧行为，回退无需迁移旧权限。
- **阻断项、待复核决定、下一批入口**　T07 可交独立审查；未确认无阻断前不把新协议标为上线，也不把未接入的新端/真实 WeKnora 当成已验证。请重点复核：(1) 待新端领取的已批准请求继续出现在主机列表并明确显示“已批准·等待领取”（客户端可取消/失败前由服务端终态收回），是否符合期望管理语义；(2) `last_agent_read_at` 是否应把完整但零条目的 `bootstrap.call(empty)` 计为成功读取，还是只计 `ready/partial`；(3) 503 统一固定文案区分目标/清单暂不可用而不回传内部异常，前端只在显式重试探读/预览后更新；(4) 新端文件级配置预览、受保护凭据和 HTTPS 连接器明确留给 T08，本批没有在生产页面加入伪按钮。审查通过后的下一批为 T08：实现新电脑连接器（仅 HTTPS 直连/应用申请，配置预览沿用冲突保护），再接通 T07 受保护凭据/正式启动与手动首轮验证。
- **未解决问题**　(1) 新端连接器、真实配置预览/写入、受保护密钥持久化和轮换尚未实现；(2) 真实 TLS/HTTPS、真实隔离 WeKnora、真实 SQLite 用户库（仅临时库验证）及桌面/CLI 客户端未执行；(3) 实际 wheel、Docker 镜像、桌面制品跨平台构建未执行；(4) 旧授权/长保留事件与 T01 整份锚点回滚、SQLite WAL 旁路文件/跨平台锁等前批风险继续存在；(5) 设计文档中离线原型及 B2/B3 预览未复制进正式页面，T07 只实现 B1 可信端可验证部分。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务 token/计费计数器，按总计划「拿不到计量就写未知」记录，不作估算；无外部模型 API 或真实服务调用，无供应商重试。

## T02 短码配对与单次兑换

- **批次 / 日期 / 基线 / 当前状态**　T02 / 2026-12-15 / `29fcd72` + 工作区 v0.5 设计 + T01 未提交实现 / 待独立审查。
- **改动文件与已有用户改动的边界**　保留 T01 及用户原有 v0.5 文档不动；新增 `src/onemem_connect/pairing.py`、`src/onemem_connect/control.py`、`tests/test_connect_pairing.py`；更新 `src/onemem_connect/__init__.py` 导出。为满足 T02 卡片的锁内目标/期限复核，在 `src/onemem_connect/state.py` 仅补充公开 `StateStore.now()` 与只在 `mutate()` 回调内使用的 `verify_target_state(state)`（不自行加锁），原 T01 接口与测试保持兼容。桌面 `package_files()` 与 Docker `*.py` 规则自动收录两个新模块，未修改旧入口、SQLite/WeKnora 后端、控制台、模型配置或真实数据；未访问真实 `.env`、用户记忆、密钥或网络服务。
- **落地接口与 T03 可复用契约**
  - `PairingService(store, *, pairing_key, owner_authorizer=None, clock=None)`；`pairing_key` 至少 32 字节且由调用方从受保护存储注入，不写入状态。`ConnectControl(service, *, enabled=False)` 默认关闭；`InMemoryTransport` 仅做本机 JSON 适配，不监听端口，也未接入 `server.py`。
  - 公共路由仅四组：`GET /memory-connect/v1/host` 返回 `{installation_id, protocol_version:"v1", connection_methods:["https-direct"]}`；`POST /pairings` 提交 `device_label` 与 `installation_id`（兼容 `target_installation_id` 别名），201 返回 `request_id`、格式化 `XXXX-XXXX` 短码、47 字符 `pdc_` 私有兑换码、600 秒 UTC 截止和 `interval:5`；`POST /pairings/exchange` 提交 JSON `{request_id}`，在 `Authorization: Bearer <device_code>` 传递私有兑换码；`POST /requests/cancel` 同样用 Bearer，204 空响应。兑换等待中 202，批准后一次 200 返回 `{device_id, device_token}`，不写任何应用权限。
  - 所有控制响应含 `Cache-Control: no-store`、`Pragma: no-cache`、`X-Content-Type-Options: nosniff`；JSON POST 要求 `application/json`，限制 8 KiB，拒绝重复键、非有限数、未知字段、查询串内凭据和客户端自报时间/角色/来源。错误体严格只有 `{code, request_id}`；429 另带 `Retry-After`。
  - 状态机为 `pending → approved → consumed`；pending 可 `denied`；pending/approved 可 `cancelled` 或 `expired`；终态不复活。同一 source 重发先取消旧 pending/approved，且 600 秒内不复用已展示短码。短码为 32 字符无歧义字母表的 8 位分组码；短码与私有兑换码分别用派生 HMAC-SHA-256 子密钥保存摘要，来源保存 HMAC 摘要；设备令牌用 `mmcp_` + 32 随机字节，只由 T01 存摘要并单次返回。
  - 限流持久化在 `state["requests"]["_pairing_rate_limits"]`：创建 6 次/60 秒/来源，兑换轮询 20 次/60 秒/来源，单请求两次尝试间隔 5 秒，所有者短码查找 10 次/60 秒/所有者来源；超限 429 并返回按服务端 UTC 向上取整的 `Retry-After`。重试不追加被拒绝的槽位；重启后限流、状态和单次领取均保持。
  - `requests` 中配对记录统一带 `kind="pairing"`、`request_id`、`installation_id`、`target_id`、`binding_version`、`device_label`、`source_digest`、两类凭据摘要、状态、创建/到期/决定/消耗时间、`approval_epoch`、`approved_binding_version`、`decision_epoch`、`created_epoch`、`updated_epoch`、`last_polled_at`。T03 必须只处理自己的记录并跳过 `_pairing_rate_limits`；`grants` 在本批保持不动。
  - 可信所有者接口：`owner_pending(context)` 返回安全视图（不暴露摘要/来源/原始码）；`owner_lookup(context, user_code, source=...)` 按短码查找未过期 pending/approved，未找到 404、格式错 400；`owner_decide(context, request_id, user_code, decision, expected_epoch=..., source=...)` 支持 `approve`/`deny`，`OwnerPairingView.epoch` 是该请求记录修订号（不是全局状态 epoch），过时修订返回 409；`owner_revoke_device(context, device_id, invalidator=...)` 为孤立设备撤销桥接，T03 应传入同事务子授权/申请失效回调并统计受影响项数。
  - 所有者授权器签名为 `authorizer(owner_context, action)`，当前动作 `pairing.pending`、`pairing.lookup`、`pairing.decide`、`device.revoke`；未注入、返回非 `True` 或抛错均拒绝为 `OwnerAuthorizationError`。公共控制面没有所有者路由，默认不能自批。
  - 安全错误码断言：401 `invalid_device_code`（含错误来源/短码冒充兑换码）；403 `pairing_denied` 或所有者 `invalid_user_code`；410 `pairing_expired`/`pairing_cancelled`/`pairing_consumed`；409 `target_mismatch`/`state_conflict`；429 `rate_limited`；503 `target_unavailable`/`service_unavailable`；400 `invalid_request`/`invalid_device_label`/`invalid_installation_id`/`invalid_user_code`；404 `pairing_not_found`/`not_found`；405 `method_not_allowed`；415 `unsupported_media_type`；异常统一 500 `internal_error`，不输出异常正文或路径。
- **并发、恢复与同路径处理**
  - 每次兑换/取消/审批都在 `StateStore.mutate` 的跨进程排他锁内重读，按锁内服务端时钟检查身份摘要、来源、状态、600 秒边界、当前目标物理绑定与记录中的 `target_id/binding_version`，再以同一次原子提交写终态和设备；只有 `approved` 首次成功提交返回令牌。锁外无业务库调用，目标提供者仅做本机绑定检查。
  - `StateConflict` 在服务内最多重试 8 次后重新判断终态：双进程同码并发兑换只有 200/410 各一；兑换与取消竞态只出现「200 + 消费后取消 410」或「204 + 已取消兑换 410」，不会两者都成功，也不会生成多余设备。响应丢失或重启后重放不会重发明文；已领取孤立设备由认证所有者撤销。
  - 主机发现不读取目标提供者；目标提供者不可用时主机标识仍可发现，但新配对/批准/兑换会 503 或 409 失败关闭。目标已换绑时旧请求因记录绑定不符或请求已被 T01 `rebind_target` 清空而不可兑换。
  - T01 的锚点恢复限制继续存在：整份旧状态与锚点同时恢复的本地不可检测风险未在本批消除。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_pairing.py' -v`：发现 24，通过 24，失败 0（Python 3.12.13，macOS）。
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_state.py' -q`：发现 31，通过 31（T01 回归）。
  - `python3.12 -B -m unittest discover -s tests -p 'test_desktop.py' -q`：发现 11，通过 11；桌面打包阶段会按新规则复制 `pairing.py` 与 `control.py`。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 207，通过 207，失败 0（基线 150 + T01 状态 31 + T02 配对 24 + 桌面新增 2）。
  - `python3 -B -m unittest discover -s tests -p 'test_connect_pairing.py' -q`：Python 3.9.6 下 24/24 通过；T01 状态测试在同版本 31/31 通过。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条临时 SQLite 回放完成，完整性与首屏结果与 T01 记录一致。
  - `git diff --check` 通过；未跟踪新增文件另以换行/尾随空白检查核对。实际 wheel/Docker/跨平台桌面制品仍未构建（环境约束同 T01），本批只验证清单与 `stage()` 收录逻辑。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**　本批未访问任何真实后端、客户端、模型或远程服务。独立 `-S` 子进程在审计钩子中禁止导入 `sqlite3`/`_sqlite3` 与 `socket.connect`，以合成 `weknora` 目标完成初始化、创建、所有者批准、一次兑换并确认零权限；只证明控制/状态路径不依赖后端。真实 SQLite/WeKnora 配对验收、HTTPS 证书和客户端地址变化按计划由 T05/T06/T08/T09 负责。
- **授权、只读、撤销、打包与回退的实际观察**　未注入授权器默认拒绝所有者操作；公共面没有 MCP/工具路由，设备兑换后 `grants` 为空且工具路径 404。短码、私有兑换码与设备凭据不能互相兑换；错误和持久化状态不含原始短码、兑换码、设备令牌、来源或配对密钥。拒绝、取消、过期、重发、错误发起方和重复消费均不新增设备。`ConnectControl` 默认关闭且未修改旧入口/后端，回退只需不启用新适配器，不触碰旧配置。
- **阻断项、待复核决定、下一批入口**　T02 可交独立审查；确认后方进入 T03。T03 需要替换/扩展现有 `owner_revoke_device` 回调以在同事务作废 grants 和待审授权请求：按应用或设备统计失效数、原子修订/替换授权、旧预览 409、受限 MCP 路由默认关闭并显式隔离旧入口。T03 身份鉴权不能读取请求体自报身份，`source` 必须由可信传输层注入；`_pairing_rate_limits` 与 `kind` 过滤必须保留。
- **未解决问题**　(1) `pairing_key` 的安全持久化、设备间一致性和轮换流程尚未实现，T03/T07/T08 必须从未随状态备份外泄的受保护存储注入；若丢失，现有申请将无法兑换/查找而安全失败，不能自动换钥重开。(2) 真实 HTTPS 接入、客户端证书、地址变化和外部来源识别留 T08；目前仅内存传输。(3) 终态配对记录暂不自动清理，只保留摘要/时间且受来源限流，长期保留策略待 T07/T09 决定。(4) T01 的整份锚点回滚、真实物理目标提供者以及实际发行包构建仍未验证，均不能以本批测试宣称已解决。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务 token/计费计数器，按总计划「拿不到计量就写未知」记录，不作估算；无外部模型 API 或真实服务调用，无供应商重试。

## T03 应用授权、所有者管理与受限入口

- **批次 / 日期 / 基线 / 当前状态**　T03 / 2026-12-15 / `29fcd72` + 工作区 v0.5 设计 + T01/T02 未提交实现 / 待独立审查。
- **改动文件与已有用户改动的边界**　保留用户原有 v0.5 文档、T01 状态包和 T02 配对实现；新增 `src/onemem_connect/grants.py`、`owner.py`、`policy.py`，新增 `tests/connect_auth_helpers.py`、`tests/test_connect_auth_grants.py`、`test_connect_auth_owner.py`、`test_connect_auth_policy.py`。修改 `src/onemem_connect/control.py`（授权路由、取消变体、发送前 guard/finalize）和 `__init__.py` 导出；修改 `src/server.py`（受限 RPC 分流、`MCPHTTPHandler` 新路由与旧入口隔离、可选 `connect_runtime` 注入）；修改 `src/onemem_console/__init__.py`（可信本机管理 API、CSRF/只读/项目锁定边界）。未修改 `state.py`、`pairing.py`、旧 `TOOL_HANDLERS`/旧分发语义、SQLite/WeKnora 后端、模型配置、原控制台资源或真实数据；未读取真实 `.env`、个人记忆、密钥或服务。桌面/Docker 的 `*.py` 规则与 Python 包清单自动收录三个新模块，已由打包测试核对。
- **落地接口与 T04 可复用契约**
  - `GrantsService(store, *, grants_key, owner_authorizer=None, clock=None, manifest_provider=None)`；`grants_key` 至少 32 字节，由调用方从受保护存储注入，不写状态。`claim_code` 为 `pgc_` + 32 随机字节；应用令牌为 `mmcp_app_` + 32 随机字节；两者均用 `grants_key` 的独立 HMAC-SHA-256 子密钥存摘要并恒定时间核对；与设备令牌 `mmcp_` 及配对码互不通用。
  - 公共设备控制路由：`POST /memory-connect/v1/grants` 需设备 Bearer，仅接受 `app_instance_id`、`app_label`、`requested_capability="bootstrap.read"`，201 返回 `{request_id, claim_code, expires_at}`；`POST /grants/exchange` 需同一设备 Bearer 与 JSON `{request_id, claim_code}`，等待中 202、批准后一次 200 返回 `{grant_id, app_token, expires_at}`；`POST /requests/cancel` 对授权使用 Bearer 设备令牌 + JSON `{request_id, claim_code}` 返回 204（重复取消幂等；已消费 410）。未知字段、重复键、非有限数、查询串凭据、应用令牌冒用设备令牌均被拒；错误体保持 `{code, request_id}` 且无缓存头。
  - 状态：`requests[request_id]` 的授权记录带 `kind="grant"`、`record_version=1`、绑定 `installation_id/target_id/binding_version`、`device_id/app_instance_id/app_label`、能力、claim 摘要、状态时间、`created_epoch/updated_epoch`；批准后增补 `manifest_id/manifest_version/preview_version/allowed_item_ids/duration_hours/grant_expires_at/approval_epoch/decision_epoch`。`grants[grant_id]` 存设备/应用/目标绑定、冻结条目 ID、清单与预览版本、`expires_at`、`approved_at/issued_at`、`revoked_at/revoked_reason/revocation_version`、`epoch`、`token_digest`。预留键 `requests["_owner_operations"]` 存撤销幂等结果，`requests["_connect_events"]` 存最小事件；T04 迭代时必须继续跳过 `_` 前缀键和非自身 `kind`。
  - 注入清单契约：`manifest_provider` 可以是 `provide(owner_context, target_id) -> ManifestSnapshot` 的对象或同签名 callable；`ManifestSnapshot(manifest_id, version, target_id, binding_version, entries=tuple(ManifestEntry(item_id, key, text, revision)))`。空/异常/未注入统一为 503 `manifest_unavailable`；目标不符为 409 `target_mismatch`。预览版本 `pv1_` 以 SHA-256 覆盖目标绑定、请求/设备/应用、清单 ID/版本、1/24 小时期限及所选条目的 ID/key/text/revision；批准重新取清单并核对 `manifest_version`、`preview_version`、`expected_epoch`、设备有效期与锁内目标绑定，任何变化 409 `preview_stale`/`state_conflict`。T04 用真实来源清单替换该替身。
  - 期限与续期：授权自批准时刻起算 1 或 24 小时，并截断到父设备 `expires_at`（授权永不超过设备）；请求截止等于设备截止。拒绝只终止请求并保留既有有效授权；批准在同一排他事务撤销同设备同 `app_instance_id` 的旧有效授权（`revoked_reason="replaced"`）后发新授权，因此旧应用令牌在新兑换完成前即失效。审批前过时/终态请求返回 409/410；重复兑换/重启/响应丢失不重发明文。
  - 撤销与事件：`GrantsService.owner_revoke(context, object_type, object_id, epoch=..., request_id=...)` 支持 `object_type="grant"`（按应用，撤销该设备/应用所有有效授权并取消未完成请求）与 `"device"`（整机，更新设备 `revoked_at/revocation_version`，在同一事务撤销全部子授权并作废 pending/approved 请求），结果含新 epoch、`invalidated_grant_count`、`invalidated_request_count`、`revoked_at`。同一 `request_id` 返回缓存原结果且不写状态；同 ID 换对象 409；新 ID 对已撤销对象计数为 0。撤销不访问业务目标提供者。`owner_events(context, cursor=None, limit=50)` 仅返回 `event_id/grant_id/event/time/result/latency_bucket`，不存正文、令牌、清单文本或路径。
  - `OwnerService(store, pairing, grants, authorizer=LocalOwnerAuthorizer(), presence_provider=None, clock=None)`：`OwnerSession(local=True, writable=..., project_locked=...)`；未注入作者器、非本机、项目锁定或只读会话的变更动作均拒绝（`OwnerAuthorizationError`）。方法：`list_devices(cursor=None)`（固定每页 30、保留离线/已撤销登记、仅摘要）、`device_detail`（应用状态/期限/条目数，无正文/摘要）、`pending_pairings/lookup_pairing/decide_pairing`、`pending_grants/preview_grant/decide_grant/preview_grant_state`、`revoke`、`events`。`preview_grant_state` 只返回当前仍有效且清单版本一致的所选语句；撤销/过期/清单变更不给正文。
  - 无图形入口：`python3.12 -m onemem_connect.owner` 接受显式 `--private-dir --anchor-dir --backend --physical-id --scope --pairing-key-file --grants-key-file [--manifest-file]` 及 `devices/device/pending-pairings/lookup-pairing/approve-pairing/deny-pairing/pending-grants/preview-grant/approve-grant/deny-grant/preview-grant-state/revoke-grant/revoke-device/events` 子命令；密钥文件须显式提供且不支持宽松 POSIX 权限；密钥安全存储与轮换仍留后续批次。
  - 受限 MCP：`RestrictedMCPPolicy(grants, *, enabled=False, tool_handlers=None, server_version=...)`，默认关闭；白名单只有 `memory_bootstrap`（只读、`max_chars` 整数 256–1200，默认 1200）。`RestrictedSession` 由应用令牌在每个请求上建立，`tools/list` 与 `tools/call` 调用同一个 `allowed_tool_names`；旧工具名/未知工具返回 JSON-RPC `-32601 Tool not available`，无 handler 时返回 `-32603 Tool unavailable`，绝不回落 `server.TOOL_HANDLERS` 或旧画像。拒绝批量消息、未知方法/字段及自报身份（含嵌套角色/目标字段）；`initialize`/`notifications/initialized`/`ping`/`tools/list`/`tools/call` 均走该分流。T04 通过 `ConnectRuntime.from_services(..., mcp_handlers={"memory_bootstrap": handler})` 接入，handler 签名 `(GrantAccessContext, args_dict) -> result_dict`，返回的 dict 会作为 `structuredContent` 并序列化到 `content[0].text`。
  - `ConnectRuntime.from_services(pairing, grants, *, enabled=False, mcp_handlers=None, legacy_token="", ...)` 是唯一显式注入点；`MCPHTTPHandler` 读取 `server.connect_runtime`，`run_http(..., connect_runtime=None)` 默认不注入。受限路径 `/memory-connect/mcp` 只接受 `mmcp_app_` 令牌；设备令牌、旧令牌、匿名均 401；启用受限运行时后旧 `/mcp`、`/memory-mcp`、`/` 只接受已注入的旧令牌，不再暴露匿名旧服务；不注入运行时则旧 21 工具和旧 HTTP/stdio 行为保持原样。`handle_rpc`/`_handle_rpc` 新增仅限关键字参数 `restricted`，传入时只走受限白名单，不与 legacy project 混用。
  - 本机 API：`onemem_console.Console(..., connect_owner=None)` 新增 `connect_devices/connect_device/connect_pending_pairings/connect_lookup_pairing/connect_decide_pairing/connect_pending_grants/connect_preview_grant/connect_decide_grant/connect_preview_grant_state/connect_revoke/connect_events`；`connect_decide_*`/`connect_revoke` 纳入 `WRITE` 并强制 CSRF。未注入 `connect_owner`、只读、项目锁定或客户端自报身份字段均拒绝；所有者上下文仅由本机已认证 Console 构造。本批未做页面 UI，留 T07。
  - 发送前复核：`GrantsService.exchange_grant` 在提交后经 `_before_delivery` 复核并认证新令牌；`ConnectControl` 为授权兑换响应附加 `on_send` 防护并由 `finalize()`/HTTP 在写出前调用，撤销后替换为 401 `delivery_rejected`（无令牌）；受限 MCP 在工具返回后再次 `revalidate()`，`MCPHTTPHandler` 在 JSON 响应写出前再调用 `runtime.revalidate_mcp(session)`，期间撤销则 401 且丢弃计算出的正文。测试覆盖三条暂停/撤销路径。
  - 安全错误码摘要：401 `invalid_device_token`/`invalid_claim_code`/`delivery_rejected`；403 `grant_device_mismatch`/`grant_denied`；409 `preview_stale`/`state_conflict`/`target_mismatch`；410 `grant_expired`/`grant_cancelled`/`grant_consumed`；400 `invalid_selection`/`invalid_duration`/`invalid_capability`/`invalid_app_instance_id`/`invalid_app_label`；503 `manifest_unavailable`/`target_unavailable`/`service_unavailable`；其他固定安全码，不输出异常正文、路径或原始凭据。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_auth*.py' -v`：发现 42，通过 42，失败 0（Python 3.12.13，macOS）。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 249，通过 249，失败 0（基线 150 + T01 状态 31 + T02 配对 24 + 桌面新增 2 + T03 42）。
  - `python3 -B -m unittest discover -s tests -p 'test_connect_auth*.py' -q`：Python 3.9.6 下 42/42；同版本 T01 31/31、T02 24/24 通过，用于核对 ≥3.9 语法兼容。
  - `python3.12 -B -m unittest discover -s tests -p 'test_desktop.py' -q`：11/11 通过；T03 新增打包断言确认 `grants.py`、`owner.py`、`policy.py` 会被桌面规则收录。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条临时 SQLite 回放完成，首屏偏好 2/0/0、个人 0/30/30、内部核验 4/34/3 且 `complete=true`，与 T01/T02 记录一致。
  - `git diff --check` 通过；13 个相关源码/测试文件另核对换行与尾随空白，0 问题；未跟踪目录中的 `._*` AppleDouble 元数据/缓存会被桌面规则排除，未作为源码改动。
  - 实际 wheel/Docker 镜像/跨平台桌面制品未构建（环境约束同 T01/T02：无 `setuptools` 缓存、无 `docker`、未下载独立运行时），本批只核对清单、规则与 `stage()` 复制逻辑。真实端口监听绑定未执行（本次沙箱拒绝本地 socket bind）；`MCPHTTPHandler` 使用注入 runtime 的请求/响应夹具验证，含真实 HTTP 方法/头部/正文解析，但未做真实 TLS 或跨主机网络测试。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**　本批未访问任何真实后端、客户端、模型或远程服务。独立 `-S` 子进程在审计钩子中禁止导入 `sqlite3`/`_sqlite3` 与 `socket.connect`，以合成 `weknora` 目标完成初始化、设备登记、授权申请、预览批准、一次兑换、受限 MCP `tools/list` 与撤销；只证明控制/授权/策略路径不依赖后端。旧入口兼容性用例在合成 SQLite 配置下验证旧 `/mcp` 与 `handle_rpc` 仍返回 21 个旧工具（未打开真实数据库）。真实 SQLite/WeKnora 来源逐条复核、真实 HTTPS 证书、真实客户端与模型读取均为 T04–T09 事项。
- **授权、只读、撤销、打包与回退的实际观察**　设备、应用、所有者与旧令牌四类权限空间分离；设备不能访问受限 MCP，应用令牌不能批准自己或调用控制面，旧令牌不能换新权限；同标签不同应用实例/设备不能互领。审批失败（空选、非法期限、清单不可用、预览过时、过期、错 epoch）不留下应用令牌。只读、项目锁定、无作者器、非本机会话均拒绝变更；`devices.list` 每页最多 30 且离线登记仍在，返回摘要无令牌/摘要/正文。撤销在目标提供者离线时仍可用，D1 撤销不影响 D2，A 撤销不影响同机 B；重复 `request_id` 精确返回原结果，撤销计数不重复。状态、事件、异常和本机响应未出现原始 claim code、应用/设备令牌、清单正文或物理路径；半份旧状态恢复被 `StateRollbackDetected` 拒绝且应用认证失败。受限运行时启用时匿名旧 HTTP 入口被拒绝；不注入运行时时旧 21 工具、旧 HTTP/stdio 行为和旧配置保持原样，回退只需不启用新 runtime/owner 注入，不自动把旧权限升级为新授权。
- **阻断项、待复核决定、下一批入口**　T03 可交独立审查，确认后方进入 T04。待复核点：(1) 批准续期时是否应在兑换前就原子撤销旧授权（当前按卡片“批准原子替换”执行）；(2) 授权申请截止是否只需跟随设备截止，还是需要更短 pending TTL；(3) T03 未单列授权创建/轮询限流（T02 配对与所有者短码查找限流保留），需确认是否在 T04/T09 前补充；(4) 新 `request_id` 对已撤销对象仍会记录新操作并使状态 epoch 递增而计数为 0，幂等语义以同 `request_id` 为准。T04 直接实现真实 `ManifestProvider`（从精确来源取候选、版本与条目复核）与 `memory_bootstrap` handler，通过 `ConnectRuntime.from_services(..., mcp_handlers=...)` 注入；保持受限白名单与发送前复核，不得调用旧画像/旧写入工具。T07 接入页面与所有者命令；T08/T09 完成受保护密钥存储、轮换、真实 HTTPS 与部署启动配置。
- **未解决问题**　(1) 真实清单来源与 `memory_bootstrap` 输出/核验尚未实现，缺失 handler 时受限工具安全返回不可用；(2) `pairing_key` 与 `grants_key` 的受保护持久化、注入启动和轮换尚未接入任何正式启动路径，当前仅显式参数/测试替身；(3) 无真实 TLS/HTTPS、真实监听器、真实隔离 SQLite/WeKnora、真实客户端和模型证据；(4) T01 的整份状态与独立锚点同时回滚仍无法由单机本地文件识别，T03 只验证半份旧状态恢复会被拒；(5) 本机 Console 仅完成受保护的 API 动作，未实现页面 UI、真实审批可视化或长期事件保留整理。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务 token/计费计数器，按总计划「拿不到计量就写未知」记录，不作估算；无外部模型 API 或真实服务调用，无供应商重试。

## T04 首次读取、清单核验与 `memory_bootstrap`

- **批次 / 日期 / 基线 / 当前状态**　T04 / 2026-12-15 / `29fcd72` + 工作区 v0.5 设计 + T01/T02/T03 未提交实现 / 待独立审查。
- **改动文件与已有用户改动的边界**　保留用户原有 v0.5 文档与 T01–T03 实现。新增 `src/onemem_connect/bootstrap.py`、`tests/test_connect_bootstrap.py`；修改 `src/onemem_connect/grants.py`（扩展 `ManifestEntry` 的来源核验字段，新增无正文的 `ApprovedItem` 冻结元数据与 `GrantAccessContext.approved_items`，审批/兑换时保存该元数据，增加 `owner_trial_context` 与受限白名单事件写入）、`src/onemem_connect/owner.py`（`OwnerService` 可选注入 `bootstrap` 及 `trial_grant`）、`src/onemem_connect/__init__.py`（导出 T04 接口并更新说明）和本交接。未修改 `server.py`、`policy.py`、`control.py`、控制台、旧 RPC/工具、SQLite/WeKnora 后端、模型配置或真实数据；未读取真实 `.env`、个人记忆、密钥或服务。桌面 `*.py` 规则、Docker `src/onemem_connect/*.py` 与包清单自动收录 `bootstrap.py`，已用打包规则测试核对。
- **两后端共用来源契约与测试夹具**
  - `MemorySource.scan(scope, *, deadline=None) -> SourceScan(scope, documents, complete=True, reason="")` 是 T05/T06 要实现的唯一来源入口。`scope` 来自已绑定目标（共享安装精确 `global`，项目隔离安装精确绑定项目），`deadline` 为 `time.monotonic()` 绝对期限。`complete=False`、超时、异常或扫描范围不符统一返回 `unavailable`，`reason` 不输出。
  - `SourceDocument(doc_id, memory_type, scope, body, revision, status="active"|"unverifiable"|其他, spans=(), key=None, priority=0, expires_at=None)`。`body` 为解析后的 Markdown 正文；`revision` 必须覆盖完整原始文档（标题、头、全部正文），未选段变化也要改变；`doc_id`/`revision`/标题绝不进入输出。适配器负责在自身快照内证明精确范围覆盖、现行生命周期（归档、替代、分支、环等）与原文可用性；`active` 才进入候选，`unverifiable` 表示该文档已知存在但原文/生命周期无法证明（单项暂停，其他独立项仍可读），其余状态忽略。
  - `SourceSpan(start, end, key, priority=0, expires_at=None, item_id=None)`：`start` 左闭、`end` 右开，按 `body` 的 Python Unicode 码点计数；构造器只去除边界外层空白并同步修正偏移，内部原文不做 NFC/NFD 等归一化。`key` 为受控小写键（`reply.language` 等，正则 `^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*$`）。`spans` 为空时：`preference`/`habit` 以整段去外层空白的 `body` 生成一个候选；`profile` 按句末标点和换行拆成完整句子候选，保留否定与条件原句。测试可用 `SourceSpan.for_text(body, text, key, ...)` 精确构造偏移；`item_id` 不指定时由 `itm_` + SHA-256(`[doc_id, key, excerpt_hash]`) 前 16 位生成，不暴露源 ID。
  - `SourceScan` 中的文档即使来自其他范围也会被构建器丢弃，绝不回退到其他范围；构建器只接纳 `profile`/`preference`/`habit`、`status="active"`、未过期且 `contains_secret(text)` 为假的完整候选。`contains_secret` 与 `server.has_secret` 的正则和标志完全一致，并有逐模式断言；不导入 `server` 或 `sqlite3`。`excerpt_hash = SHA-256(UTF-8 精确摘录原文)`。`ManifestEntry` 保存 `item_id/key/text/revision/doc_id/memory_type/scope/start/end/excerpt_hash/priority/expires_at`；正文只在内存清单中出现，私有状态只保存键、引用、偏移、版本、摘要与时间。
  - `SourceManifestProvider(store, source, *, clock=None, deadline_seconds=1.5, policy_version="bootstrap-v1")` 实现 T03 的 `manifest_provider.provide(owner_context, target_id)`，并提供 `current_for(context)` 供运行期读取。`owner_preview` 与 `owner_decide` 每次各触发一次新的来源扫描；`GrantsService` 批准时把所选条目冻结为无正文 `ApprovedItem`，兑换时复制到授权记录，后续运行期只与冻结核验元数据比较。
  - 测试数据生成器为 `SyntheticMemorySource(documents=(), complete=True, error=None, on_scan=None)`：`put_document(doc_id, memory_type, scope, body, *, title="", spans=(), key=None, priority=0, expires_at=None, status="active", revision=None)`、`set_status`、`remove_document`；`scope_calls` 记录每次扫描（用于断言零读取与精确范围），`on_scan` 可用于在读中触发撤销。`SyntheticMemorySource` 与 `SourceManifestProvider` 只读内存数据，不访问文件、数据库、socket 或网络。
- **预览版本、清单版本与运行时摘要算法**
  - 清单标识：`manifest_id = "bms_" + SHA-256(canonical({v:1, policy, target_id, binding_version, scope}))[:24]`；目标绑定或范围变化必然换 ID。
  - 清单版本：`entry_fingerprint = SHA-256(canonical(ManifestEntry 的全部字段))`；按 `item_id` 排序后 `manifest_version = "mv1_" + SHA-256(canonical({v:1, manifest_id, policy, entries:[entry_fingerprint...]}))`。因此任意现行候选（包括未选 L0 段落所在文档的 `revision`）变化都会改变清单版本；非现行/非目标范围/非合格类型不进入摘要。
  - 预览版本仍为 `pv1_`，计算式为 `SHA-256(canonical({v:1, request_id, device_id, app_instance_id, target_id, binding_version, manifest_id, manifest_version, duration_hours, items:[{fingerprint: entry_fingerprint(entry)} ...按 item_id 排序]}))`；T04 将 T03 的四个条目字段扩展为完整条目指纹，继续覆盖原目标绑定、请求/设备/应用、清单 ID/版本、1/24 小时期限及所选 ID/key/text/revision，并加入偏移、摘录摘要、类型、范围、优先级、到期与文档版本。批准重新取清单并逐项核对 `manifest_version`、`preview_version`、`expected_epoch`、设备/授权期限和锁内目标绑定。
  - 运行时有效集合 = 本次 `allowed_item_ids` ∩ 冻结 `ApprovedItem` ∩ 当前清单中同 `item_id` 且全部核验字段（`key/revision/doc_id/memory_type/scope/start/end/excerpt_hash/priority/expires_at`）一致的现行条目 ∩ 非同键冲突 ∩ 未到期 ∩ 未命中敏感扫描。新增或替换条目不会进入旧授权。
  - 排序为 `priority` 数值大者优先，同优先级按 `item_id` 升序。精确同文去重（首个保留，仍视为完整覆盖）；任一现行合格候选的 `key` 存在两个以上不同精确正文时，该键下全部条目暂停（`review_required`）。逐条检查：每条 Unicode 码点数 ≤200、总数 ≤8、`sum(len(text)) <= max_chars`（默认 1200，允许 256–1200 的整数）。超限时跳过整条并继续尝试后续较短条目，绝不截断否定句或原文。
  - 组装完整结果后同时检查紧凑 JSON 与 `indent=2` JSON 的 UTF-8 字节数，二者均须 ≤8192；超出时从末尾移除整条、加入 `budget` 原因，并重算 `status/coverage/context_revision`。
  - `context_revision = SHA-256(canonical({v:1, policy, grant_id, grant_epoch, budget, status, items, coverage}))`，只覆盖本次可见结果、预算、授权实例/epoch、策略版本与覆盖状态；未授权隐藏记录或无关文档的变化不改变它。`unavailable` 时版本为 `null`。`coverage.reasons` 仅含并固定排序于 `review_required`、`budget`、`verification_incomplete`。
  - 状态判定：`ready` = 完整且非空；`empty` = 合法空选择且完整（纯渲染路径已实现；T03 仍拒绝空选批准，所以正常签发不会产生零条目授权）；`partial` = 存在原因且 `complete=false`，可为零条（缺/改/归档/冲突/敏感/到期为 `review_required`；未验证文档为 `verification_incomplete`；单项长度、条数、字符预算、序列化预算为 `budget`）；`unavailable` = 范围扫描不完整、超时、异常或范围不符，零条且版本 `null`。认证/过期/撤销错误仍在结果外以 401 独立拒绝。
- **入口、试读与事件**
  - `BootstrapService(grants, provider, *, clock=None, policy_version="bootstrap-v1")`。正式接入：`ConnectRuntime.from_services(pairing, grants, enabled=True, mcp_handlers={"memory_bootstrap": bootstrap.handle_tool}, legacy_token=...)`，未改动 `ConnectRuntime`/`RestrictedMCPPolicy` 白名单或默认关闭行为。工具参数由策略层先校验，服务层再次校验 `max_chars`；非法参数/布尔/未知字段/scope/目标或旧工具名不会调用来源（读取计数为零），篡改参数返回 `-32602`。
  - `OwnerService(..., bootstrap=bootstrap)` 的 `trial_grant(context, grant_id, max_chars=...)` 调用 `grants.owner_trial_context`（所有者动作 `bootstrap.trial`，本机只读会话可用，项目锁定、非本机或无作者器拒绝）并经同一 `BootstrapService._execute` 输出；试读由独立方法名与事件 `bootstrap.trial` 明确区分，正式 MCP 调用记 `bootstrap.call`，二者均只记录 `grant_id/event/time/result/latency_bucket`，无正文、键外文本、路径或令牌。事件写入复用 T03 的 `_connect_events` 与 500 条上限。
  - 读前和读后均 `GrantsService.revalidate_grant`，受限 MCP 在写出前还会再次 `runtime.revalidate_mcp`。来源读取无业务库锁；若读中撤销/到期/换绑，丢弃已算出的正文并 401，不记录成功读事件。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_bootstrap.py' -v`：发现 21，通过 21，失败 0（Python 3.12.13，macOS）。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 270，通过 270，失败 0（基线 150 + T01 31 + T02 24 + T03 42 + T04 21 + T03 桌面新增 2；含 T04 新增打包断言后桌面 11/11）。
  - `python3 -B -m unittest discover -s tests -p 'test_connect_bootstrap.py' -q`：Python 3.9.6 下 21/21 通过；同版本 `test_connect_auth*.py` 42/42 通过，核对 ≥3.9 语法兼容。另在同版本跑全量得到 270 项发现、输出 `OK (skipped=1)`（1 项按平台跳过，不记为通过或失败）。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条临时 SQLite 回放完成，首屏偏好 2/0/0、个人 0/30/30、内部核验 4/34/3 且 `complete=true`，与 T01–T03 记录一致。
  - `git diff --check` 通过；`bootstrap.py`、`grants.py`、`owner.py`、`__init__.py`、`test_connect_bootstrap.py` 的换行、CRLF 与尾随空白检查 0 问题；`py_compile` 通过。实际 wheel、Docker 镜像、跨平台桌面安装包与真实 TLS 仍未构建/未执行（环境约束同 T01–T03：无 `docker`、无离线 `setuptools` 缓存、未下载独立运行时、未做真实监听/TLS 证书）；HTTP 证据来自 `MCPHTTPHandler` 的真实方法/头/正文解析夹具。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**　本批未访问任何真实 SQLite、WeKnora、客户端、模型或远程服务。仅在 `SyntheticMemorySource` 上验证。独立 `-S -B` 子进程在审计钩子中禁止导入 `sqlite3`/`_sqlite3` 与 `socket.connect`，以合成 `weknora` 目标完成设备登记、授权申请、预览批准、一次兑换、`memory_bootstrap` 的 `ready` 输出、所有者试读、两类事件与撤销，全程未触发所禁事件。真实 SQLite/WeKnora 来源适配、原文版本与生命周期证明、临时库只读与跨进程验收分别是 T05/T06；真实客户端、TLS、模型与隔离库为 T08/T09 事项。
- **授权、只读、撤销、打包与回退的实际观察**　P1/P2 仅出现在 A 的 MCP 正文；P3 仅出现在 B；P4、未选私人段、私人标题、其他范围/类型内容不出现在 A/B 响应、错误、`tools/list` 元数据、事件或私有状态中；状态只保存冻结摘要与元数据，不保存摘录正文。无效参数、布尔、越界、未知字段、旧工具、设备/旧/匿名令牌或所有者无权限试读均未增加来源扫描计数。预览后修改来源（含未选段落变化、状态变 `unverifiable`、加入敏感候选）会使批准 `preview_stale` 或不产生凭据；敏感项被拒绝且错误不含原文。未选 L0 段落改变只暂停该文档已选项，独立 L1/偏好仍可读；同键矛盾暂停该键全部项，恢复一致后可读；同文去重且覆盖完整；改/删/归档/到期项一律不输出新旧正文；长度/总数/字符/序列化预算均整条跳过并重算覆盖与版本。读中撤销返回 401 且无正文、无 `bootstrap.call` 事件，随后重放仍被拒。可信端只读本地试读可用、项目锁定/远程/非会话拒绝、撤销后 `grant_inactive` 且不扫描；试读前后合成业务来源文档完全不变。打包规则包含 `bootstrap.py`。新入口与真实来源仍未注入任何正式启动路径；回退只需不注入新 runtime/`mcp_handlers` 与 `bootstrap`，旧 21 工具、旧 HTTP/stdio、旧配置和真实数据均未被本批修改。
- **阻断项、待复核决定、下一批入口**　T04 可交独立审查，确认后方进入 T05。待复核决定：(1) 试读目前通过专用 `OwnerService.trial_grant`、`bootstrap.trial` 事件与 `Trial` 语义标注，未给返回载荷增加额外字段；T07 展示时需显式标注为试读；(2) 约定 `priority` 数值大者优先，同优先级 `item_id` 升序；(3) 现有 Markdown 尚无统一的受控 key/priority/expiry 元数据约定，T04 由来源适配器显式提供 `spans`（或默认整段/分句与哈希键）；T05/T06 需定义不改写原文的候选映射并保持本契约；(4) T03 的 `preview_grant_state` 仍按整份清单版本变化返回 `review_required`，T04 的逐项交集与 `partial` 只用于试读/受限工具读取。T05 直接实现 `sqlite_source.py`（只读快照、精确 scope、生命周期/替代链、原文版本复核、覆盖不足 `complete=False`），通过 `SourceManifestProvider` 接入既有预览/批准/读取；复用 `SyntheticMemorySource` 测试生成器与 `test_connect_bootstrap.py` 样例。T06 实现 `weknora_source.py` 同契约；T07 将 `trial_grant` 接入管理界面/CLI 并展示试读标签。
- **未解决问题**　(1) 真实两后端的来源枚举、原文回源、Markdown body 偏移、key/priority/expiry 映射、分支/环与扫描上限证明尚未实现，T04 只证明共享契约、合成来源和输出逻辑；(2) `pairing_key`/`grants_key` 受保护持久化、轮换与正式启动注入仍未接入；(3) 无真实 HTTPS/TLS、真实监听、真实客户端/模型或真实隔离库证据；(4) T01 的整份状态与独立锚点同时回滚风险仍在；(5) 读事件会递增全局状态 epoch 并占用 500 条事件上限，长期保留与并发限流策略留 T07/T09；(6) `empty` 状态目前只能经纯渲染/未来允许空选的签发路径出现，T03 仍拒绝空选批准。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务 token/计费计数器，按总计划「拿不到计量就写未知」记录，不作估算；无外部模型 API 或真实服务调用，无供应商重试。

## T05 SQLite 只读快照来源与生命周期复核

- **批次 / 日期 / 基线 / 当前状态**　T05 / 2026-12-15 / `29fcd72` + 工作区 v0.5 设计 + T01–T04 未提交实现 / 待独立审查。
- **改动文件与已有用户改动的边界**　保留用户原有 v0.5 文档、原型及 T01–T04 实现。新增 `src/onemem_connect/sqlite_source.py`、`tests/test_connect_sqlite.py`；修改 `src/onemem_connect/__init__.py`（导出 T05 接口与更新包说明）、`src/onemem_connect/grants.py`（仅补充目标不可用/不匹配的映射与受限读取可用性语义）、`src/onemem_connect/bootstrap.py`（保留目标绑定错误并映射读取时目标不可用）及本交接。未修改 `server.py`、`policy.py`、`control.py`、控制台、旧 RPC/工具、SQLite/WeKnora 后端的写路径、模型配置或真实数据；未读取真实 `.env`、个人记忆、密钥或服务。桌面/Docker 打包清单在 T01–T04 已改为自动收录 `src/onemem_connect/*.py`，本批用既有构建函数核对 `sqlite_source.py` 被收录，未改打包脚本。
- **落地接口与 T06 可复用夹具**
  - `sqlite_target_identity(path, scope="global") -> TargetIdentity`：仅以只读打开已存在的常规文件并取 `fstat`，物理身份为规范化路径 + `st_dev` + `st_ino`（平台提供且大于 0 时附 `st_birthtime_ns`）；不创建、不修复、不迁移。缺失、不可读、目录或非普通文件均抛 `TargetIdentityUnavailable`。`SQLiteTargetProvider(path, *, scope="global")` 是可注入 `StateStore(target_provider=...)` 的受信本机提供者。
  - `SQLiteMemorySource(store, path, *, scope=None, max_scope_rows=10000, deadline_seconds=1.5)` 实现 T04 `MemorySource.scan(scope, *, deadline=None) -> SourceScan`。每次扫描先 `store.read_verified()` 核对后端、绑定 scope 与物理目标摘要，再确认 `self.path` 当前身份等于已持久化摘要；任何一项不符即抛 `TargetBackendMismatch`/`TargetReplaced`/`TargetIdentityUnavailable`，不打开数据库。
  - 只读快照：仅通过 `sqlite3.connect(uri, uri=True, timeout=..., isolation_level=None)`（URI 带 `mode=ro`）打开一次，执行连接级 `PRAGMA query_only = ON` 与 `BEGIN` 后读取；不调用 `SQLiteBackend`、不初始化/迁移/写回、不切到 WeKnora；连接与事务在 `finally` 中按请求关闭。读取后再次核对路径物理身份与总期限，变化或超时则整组返回未完成。
  - 精确范围与覆盖证明：使用绑定目标 scope（共享安装 `global`，独立项目安装精确项目名）；SQL 使用 `server.SQLITE_PROJECT_SCOPE = ?` 精确过滤并按 `id` 排序，实测查询计划走 `docs_project_scope` 索引。其他 scope、未知归属（无有效 Markdown 头/标题/类型）、非目标范围文档一律排除；项目安装不存在的 scope 返回完整空集，绝不回退 global 或其他项目。扫描上限为同范围 10,000 条（查询 `LIMIT 10001` 判定越限），边界可达 10,000 完整、10,001 整组 `complete=False`（`scan_limit`）；`SourceManifestProvider` 对 `complete=False`、缺表/非 SQLite/损坏/不可读/超时统一抛 `SourceUnavailable`，不输出 reason。
  - 生命周期与正文复核：惰性导入 `server` 的纯 Markdown/生命周期辅助函数（不在包导入时导入 `server` 或 `sqlite3`），在同一个只读事务的快照内以 `_project_record`/`_current_project_records` 解析全部现行记录。仅 `profile`/`preference`/`habit` 且现行活跃文档进入候选；closed/archived-tag 与已被替代文档不进入候选；分支、环（含自环）、超过 1,000,000 字符的正文、`Key`/`Priority`/`Expires` 非法或重复、以及某画像的派生键超长/非法，标记为单文档 `status="unverifiable"`，只暂停该项，其他独立文档仍可核验。归档移动到 `memory_archive` 或永久删除后旧项缺失，按 T04 规则暂停并标 `review_required`；保留项不受影响。空库（有 `docs` 表、零行）返回 `complete=True` 零文档，批准端得到 `empty_manifest` 409，与缺库/坏 schema 的 `unavailable` 严格区分。
  - 候选映射契约（T06/T07 复用）：`body` 为旧解析器剥离外层空白后的 Markdown 正文；`revision` 为旧 `_digest(title, raw_content)`，覆盖标题、全部头与正文，任一未选段变化都换版本。`profile` 用 `split_profile_sentences(body)` 按句末标点和换行生成完整句子 `SourceSpan`（偏移为正文 Unicode 码点，不做 NFC/NFD）；`preference`/`habit` 以整段去外层空白的正文生成一个 `SourceSpan`。默认受控键：画像 `profile.<doc_id 的 SHA-256 前 10 位>`（后续句追加 `.2`、`.3`…）；偏好/习惯 `pref` 或 `habit` + `.` + 标题去掉类型前缀后精确文本的 SHA-256 前 16 位（同标题偏好映射到同键以触发同键冲突）。原文头可选增加 `Key: <受控键，≤128>`、`Priority: <-1000..1000>`、`Expires: <UTC ISO-8601>`，不重写原 Markdown 且全文受 `revision` 覆盖；已有 OneMem 写入器尚未生成这些字段。若同时含 `Supersedes`，保持 `Supersedes: <id>` 紧邻 `Updated:` 之前（可选字段放在其前），以兼容旧生命周期解析。画像显式 `Key` 时首句使用该键、后续句追加 `.2`…。
  - T03/T04 接入的最小边界调整：`GrantsService._load_manifest` 将提供者的 `TargetIdentityUnavailable` 映射为 `503 target_unavailable`、其他 `TargetBindingError` 映射为 `409 target_mismatch`（通用异常仍为 `503 manifest_unavailable`）；`SourceManifestProvider` 不再把 `TargetBindingError` 吞成一般来源不可用。受限读取中，`authenticate_app_token`/`revalidate_grant` 不再把 `TargetIdentityUnavailable` 折叠为 401，使 `BootstrapService._execute` 能在目标文件暂时不可读/移走时返回 MCP 结果 `status="unavailable"`、零条目、`context_revision=null`；`TargetReplaced`/`TargetBackendMismatch`/`TargetScopeMismatch` 仍分别保持拒绝（401/409），同路径替换不会复活旧授权。
  - 可复用测试夹具：`tests/test_connect_sqlite.py` 的 `SQLiteTestBase` 用临时目录、旧 `SQLiteBackend` 初始化 schema 后以真实 `SQLiteTargetProvider` 绑定；提供 `seed_doc`（支持 `Supersedes`、可选头字段、标签和原始 Markdown）、`update_doc`、`archive_doc`、`delete_doc`、`bulk_seed_private`、`logical_db_digest`，以及真实 `MCPHTTPHandler` 的 `mcp_call`/`mcp_list`。`SQLiteMemorySource._load_rows` 是测试用的确定性暂停点（用于快照隔离与读中撤销），生产上仍是单次查询。T06 可直接复用 T04 的 P1–P4、长画像、1000 私人标题、分支/环/同键冲突及 T05 的生命周期样例。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_sqlite.py' -v`：发现 25，通过 25，失败 0，多次运行约 0.9–1.1 秒（Python 3.12.13，macOS arm64）。
  - `python3 -B -m unittest discover -s tests -p 'test_connect_sqlite.py' -q`：Python 3.9.6 下发现 25、通过 25，核对 ≥3.9 语法兼容。
  - `python3.12 -B -m unittest discover -s tests -p 'test_backend_isolation.py' -q`：发现 10，通过 10，失败 0。`python3.12 -B -m unittest discover -s tests -q`：发现 295，通过 295，失败 0（前批 270 + 本批 25），耗时约 3.7–3.9 秒。`python3 -B -m unittest discover -s tests -q`：Python 3.9.6 下发现 295，输出 `OK (skipped=1)`（1 项按平台跳过，不记为通过或失败）。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`（及 Python 3.9 复跑）：4/34/1004 条临时 SQLite 回放完成，首屏偏好标题 2/0/0、个人标题 0/30/30、内部核验 4/34/3 且 `complete=true`，与 T01–T04 记录一致。
  - `git diff --check` 通过；`sqlite_source.py`、`__init__.py`、`grants.py`、`bootstrap.py`、`test_connect_sqlite.py`、本交接的换行/CRLF/尾随空白检查 0 问题；`py_compile` 通过。未跟踪目录中的工作由新增测试与脚本核对。实际 wheel、Docker 镜像、跨平台桌面安装包、真实 TLS/HTTPS 与正式启动注入仍未构建/未执行（环境约束同前批：无 `docker`、无离线 `setuptools` 缓存、未下载独立运行时、未做真实监听或证书验证）；打包断言只核对 `package_files('onemem_connect')`、Docker `*.py` 规则与 `pyproject.toml` 包声明。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**　本批 SQLite 证据全部来自临时目录中的真实 SQLite 文件（内容为合成数据），未访问任何真实用户数据库、WeKnora、客户端、模型或远程服务。端到端测试在预览、批准、兑换、受限 `memory_bootstrap`、试读与事件期间同时替换 `server.WeKnoraBackend`、`server.SQLiteBackend` 与 `socket.socket.connect` 为抛错替身，确认不实例化 WeKnora、不走旧迁移后端、不联网；独立 `-S -B` 子进程确认 `import onemem_connect` 不导入 `sqlite3`，使用 SQLite 来源时也不导入 `weknora_receipts`/`weknora_source` 且无 `socket.connect`。真实隔离 WeKnora、客户端、TLS 与正式启动接线仍属于 T06–T09，未宣称可用。
  - 临时库规模与单次 `scan` 实测（Python 3.12.13，同一临时盘、5 次循环的中位/最小–最大毫秒，非完整 P50/P95/P99 或模型基准）：

    | 样本 | DB 字节 | 结果 | 耗时 ms |
    | --- | ---: | --- | --- |
    | 0 条 global | 20,480 | complete，0 文档 | 中位 0.3（冷启首轮 10.1，含首次导入） |
    | 4 global + 30 跨范围私人 | 28,672 | complete，4 文档 | 中位 0.4（0.4–0.6） |
    | 4 global + 1,000 跨范围私人标题 | 278,528 | complete，4 文档 | 中位 1.0（1.0–1.0） |
    | 4 global + 1,000 私人文档（每篇约 300 句，约 8.5 MB） | 8,499,200 | complete，4 文档 | 中位 3.4（3.2–3.6） |
    | 10,000 条同范围 | 2,478,080 | complete，10,000 文档 | 中位 116.2（114.9–161.2） |
    | 10,001 条同范围 | 2,478,080 | incomplete `scan_limit`，0 文档 | 中位 11.6（11.3–13.5） |

- **授权、只读、撤销、打包与回退的实际观察**
  - 只读证据：每次 `scan` 只创建 1 个连接（测试用 `sqlite3.connect` 记录确认 URI `mode=ro`、`isolation_level=None`），扫描返回后该连接已关闭（再执行抛 `ProgrammingError`）。预览、批准、兑换、受限读取、所有者试读与事件的整个读取阶段前后，`docs`、`memory_archive`、`sqlite_master` 逻辑摘要、主库 SHA-256、文件大小与 `mtime` 均未改变；`history.db`、`jobs/job.json`、`receipts/receipt.json` 合成文件字节不变。SQLite WAL 模式下的只读快照会在同目录留下 0 字节 `-wal` 与 `-shm` 旁路文件（主库字节不变，机制与现有 `_sqlite_memory_snapshot` 相同）；目录不可写时 WAL 只读打开会失败并返回 unavailable，只读挂载/Windows 文件锁与 WAL 行为未在本机验证。
  - 数据隔离：共享安装 A（`bootstrap.read`）仅收到 P1、P2 与选中的长画像句子，B 仅收到 P3；P4、1,000 条私人标题标记、其他范围、归档/关闭项、未选长段及私人尾段不出现在响应、错误、`tools/list` 元数据、事件或私有状态摘要中（只在可信端 `available_items` 中可见合法的全局候选）。修改 P4 后 A 的可见条目与 `context_revision` 不变。项目安装只读取精确 `Demo`，忽略 `Demo-old`、global 与坏文档；scope 无数据时不回退并得到 `empty_manifest`。
  - 生命周期与时间边界：未选 L0 段修改使该项暂停、独立偏好仍为 `partial review_required`，恢复原文件后重新 `ready`；只含索引片段的原文与归档/删除项均不返回新旧正文；替代链只返回现行新版本；分支或环使受影响文档 `verification_incomplete`、独立项保留，消除分支/环后原授权可恢复；同键矛盾暂停全部同键项，统一正文后新授权去重并 `ready`；201 字符长句整条按 `budget` 跳过，短项回退成功，否定与条件原句、中文/emoji/组合字符/引号/反斜杠均按原文与精确码点偏移输出；`max_chars=256` 按 `priority` 先取高优先长项、跳过中间超预算项、保留较短低优先项（240 字符），非法 `max_chars` 返回 `-32602`。
  - 并发与过时预览：预览后修改真实库正文，旧 `manifest_version`/`preview_version` 批准返回 `409 preview_stale`，不创建任何授权，请求保持 pending；重新预览后可批准新版本，旧正文不输出。读取线程在快照查询后暂停、另一连接提交更新，该次扫描仍返回旧快照与旧 `revision`，下一次扫描看到新版本；连接不持锁。SQLite 读取进行中撤销授权，受限调用返回 401 `unauthorized`，无正文、无 `structuredContent`，重放仍被拒。
  - 目标丢失与替换：移走 SQLite 文件后不创建新库/目录；已有应用令牌的受限调用返回 `status=unavailable`、零条目、`context_revision=null` 且无旧正文，新建/预览/批准返回 `503 target_unavailable` 并保持 pending 不签发；同一物理文件放回后原令牌与待审请求在同一期限内恢复可用。同路径换成新库文件后，旧令牌 401，新建/预览/批准返回 `409 target_mismatch`；所有者仍可撤销授权；显式 `rebind_target` 轮换 `target_id`/`binding_version` 并清空 grants/requests，重新批准只读新库内容，旧内容不泄露。T01 的整份状态+独立锚点同时回滚风险不因本批改变。
  - 打包与回退：`package_files('onemem_connect')` 包含 `sqlite_source.py`；Dockerfile 的 `COPY src/onemem_connect/*.py` 与 `pyproject.toml` 包配置自动收录。新来源与授权未接入任何正式启动入口，默认不启用；回退保持不注入 `SQLiteMemorySource`/新 runtime 与 `mcp_handlers`，旧 21 工具、旧 HTTP/stdio、旧配置和真实数据均未由本批改动。
- **阻断项、待复核决定、下一批入口**　T05 可交独立审查，确认无阻断后进入 T06。待复核决定：(1) 受限读取在 `TargetIdentityUnavailable` 时由 401 改为返回 `unavailable`（允许同令牌在存储恢复后重试），而替换/后端/scope 错误仍严格拒绝；请复核此 T03/T05 语义边界；(2) SQLite WAL 只读快照依赖可写目录生成 `-shm`，是否需要支持只读介质由部署批次决定；(3) 候选映射契约（画像按 doc_id 哈希键、偏好/习惯按标题哈希键、可选 `Key`/`Priority`/`Expires` 头字段及 `Supersedes` 位置）需 T06/T07 对齐，现有写入器不会自动写这些可选字段；(4) 物理身份使用路径+设备+inode（+出生时间），不声称对 inode 复用或整库快照具有密码学抗替换性，发布前仍需 T09 复核部署面保护；(5) 可信端在目标缺失时 `owner_trial_context` 仍按 T03 返回 `503 target_unavailable`，而应用受限读取返回结构化 `unavailable`，如需统一语义由后续批次决定。T06 直接实现 `weknora_source.py` 的同一 `MemorySource.scan` 契约，复用本批 P1–P4、长画像、1,000 私人标题、分支/环/同键冲突与时间边界样例，不导入 `sqlite3`；T07 将试读/审批接入界面，T08 接入新端与正式启动，T09 做真实隔离库、跨平台/只读介质、打包与回退验收。
- **未解决问题**　(1) 真实 WeKnora 来源适配（原始 Markdown、所属库、生命周期、远端超时/覆盖不足）与真实隔离库证据仍待 T06；(2) `pairing_key`/`grants_key` 受保护持久化、轮换和正式启动配置注入仍未接入；(3) 新来源与 T04 `mcp_handlers` 尚未在正式启动路径接线，真实 HTTPS/TLS、真实监听、真实客户端/模型与完整性能分层样本未执行；(4) SQLite WAL 旁路文件、只读挂载、Windows/macOS/Linux 跨平台 inode 语义与并发锁尚未在目标平台正式验收；(5) T01 整份状态与独立锚点同时回滚、读事件保留上限与长期限流策略仍沿用前批待办。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务 token/计费计数器，按总计划「拿不到计量就写未知」记录，不作估算；无外部模型 API 或真实服务调用，无供应商重试。

## T06 WeKnora 主知识库原文核验

- **批次 / 日期 / 基线 / 当前状态**　T06 / 2026-12-15 / `29fcd72` + 工作区 v0.5 设计 + T01–T05 未提交实现 / 待独立审查；模拟传输通过，真实隔离 WeKnora 未验证。
- **改动文件与已有用户改动的边界**　保留 T01–T05、用户原有 v0.5 设计及全部未提交改动。本批新增 `src/onemem_connect/source_mapping.py`、`src/onemem_connect/weknora_source.py`、`tests/test_connect_weknora.py`；修改 `src/onemem_connect/__init__.py` 导出新适配器，给 `bootstrap.py` 的不可变 `SourceScan` 仅追加默认空值 `verified_at`，并将原 T05 的纯 Markdown 候选映射提取到 `source_mapping.py` 供 SQLite 与 WeKnora 共用（SQLite 外部行为和限制不变）；更新本交接。未修改 `server.py`、控制台、旧 RPC/工具、真实后端、模型设置或正式启动路径；未读取真实 `.env`、私人记忆、密钥或连接真实服务。
- **落地接口与下一批可复用契约**
  - `weknora_target_identity(cfg, scope="global", *, transport=None, timeout=1.5)` 与 `WeKnoraTargetProvider(cfg, *, transport=None, timeout_seconds=1.5, scope="global")`：只保留并规范化已配置的 `WEKNORA_BASE_URL`、`WEKNORA_API_KEY`、`WEKNORA_KB_ID` 与 SSL 校验开关，主动丢弃归档/历史库 ID、SQLite 路径及无关配置。先只读查询 `/api/v1/knowledge-bases/<主库 ID>` 并核对返回 `data.id`，再以“规范化主端点 + 主库 ID + 权威 `created_at` 标记”的规范 JSON 作为 `physical_id`；状态/锚点只持久化其域分离摘要，不保存 API Key 或原始物理身份。换端点、主库 ID 或权威创建时间会改变目标摘要并触发 `TargetReplaced`；主库缺失、503 或超时统一为 `TargetIdentityUnavailable`，不泄露原始异常或响应。
  - `WeKnoraMemorySource(store, cfg, *, scope=None, transport=None, max_scan_rows=1000, max_detail_reads=30, page_size=100, deadline_seconds=1.5, final_reserve_seconds=0.35, clock=None)` 实现与 T05 相同的 `MemorySource.scan(scope, *, deadline=None) -> SourceScan`。每次扫描先 `store.read_verified()`，核对后端为 `weknora`、安装绑定精确 scope、再独立解析当前配置主库身份摘要；任何安装/目标不符都在目录请求前失败关闭。`transport` 是与 `server.api_request` 同签名的可调用替身；缺省时才惰性导入 `server.api_request`，始终 `retry=False` 并把剩余预算作为每层 `timeout`。
  - 只读端点仅为：GET 主库元信息、GET `/api/v1/knowledge-bases/<主库 ID>/knowledge?page=…&page_size=…&sort_by=created_at&sort_order=desc`、GET `/api/v1/knowledge/<doc_id>`。不调用分块 `/chunks`、语义/关键词搜索 `/hybrid-search` 或 `/knowledge-search`，不访问归档/历史库，不写回、不创建 SQLite 副本或缓存。目录每页拒绝越界长度、缺 ID、非法 `total`、页内重复、跨页重复和不完整末页；`max_scan_rows=1000` 从权威主库全量行计数（远端无精确 scope 过滤），满 1000 且无更多行可完成，1001 或无法证明结束返回整组 `incomplete(scan_limit)`。`max_detail_reads=30` 同时计入“缺内联原文时的发现回源”和“最终逐项回源”，超限返回整组 `incomplete(detail_limit)`，不返回已读部分。
  - 扫描顺序：① 在 `deadline_seconds - final_reserve` 的发现阶段预算内完整枚举目录；仅当列表行明确属于已配置主库且带字符串 `metadata.content` 时才复用该原始 Markdown，否则读详情原文。② 详情明确属于其他知识库时排除该文档；只有索引块/缺 `metadata.content` 时记录为已知不可核验项；请求超时、非 200/404 契约错误、字段缺失或身份不符整组失败，不把标题、分块或索引命中当原文。③ 复用 T05 的纯映射（画像句界/码点、受控键、可选 `Key`/`Priority`/`Expires`、`Supersedes` 生命周期、分支/环/同键冲突）解析精确绑定 scope。④ 在保留的最终预算内，对初始解析到的**所有同范围可核验类型记录**再次按 ID 回源详情，比较完整 `revision` 并用最终解析结果重算生命周期；任一初始可读原件失去原文/归属/存在性则整组 `catalog_changed`。最终版本变化的现行项不进入本次候选并转为 `unverifiable`；因该并发变化消失或变得需复核的依赖项同样停发，未受影响的独立项仍可核验。⑤ 完整重枚举主库目录，ID 序列与 `total` 必须与首轮一致，否则整组 `catalog_changed`；成功时在 `SourceScan.verified_at` 记录 UTC 核验完成时刻。
  - 时间预算：整体 1.5 秒；发现阶段最多使用 `1.5 - 0.35 = 1.15` 秒，最终逐项回源最多使用至总期限前 0.1 秒，最后 0.1 秒留给全目录复核（短期限时按窗口比例缩减预留，不突破总期限）。所有 HTTP 超时、传输超时或越过总期限都丢弃整组并返回 `incomplete(deadline)`；其余固定内部原因只用于诊断测试，不发送给受限客户端。空主库（目录完整且零行）返回 `complete=True` 零文档，批准端仍得到 `empty_manifest` 409；整个主库不可用、越限、超时或目录不稳定不会误报 `ready`/`empty`。
  - 与 T03/T04 的错误分层：目标元信息不可用时，受限读为结构化 `status="unavailable"`、零条目、`context_revision=null`，新建/预览/批准为 `503 target_unavailable`；主库目录/详情超时、非 200、扫描或详情越限为 `503 manifest_unavailable`（受限读仍为 `unavailable`）；替换为旧令牌 401、预览/批准 `409 target_mismatch`，所有者仍可撤销并显式 `rebind_target()` 后重新授权。正常故障恢复不重配对，同一未撤销授权重新核验后恢复；恢复前或传输中撤销均拒绝且不返回正文。
  - 可复用夹具：`tests/test_connect_weknora.py` 的 `FakeWeKnoraTransport` 是零网络内存传输，支持内联原文与仅摘要目录切换、指定内联 ID、分页/伪造 `total`、页内/跨页重复注入、目录移动、主库/列表/单项详情 HTTP 状态与即时超时、按调用次数/文档 ID 的钩子（用于读中更新、目录移动、线程暂停和读中撤销），并记录每次路径、`retry`、`timeout` 和传入配置键；测试同时禁止 chunks/搜索路径。`WeKnoraTestBase` 提供双安装、P1–P4/长画像/可信端预览/兑换/受限 HTTP 端到端夹具。T07 可直接使用该替身渲染蓝色主题与试读；T08/T09 复用它验证正式启动接线、真实隔离库响应形状、跨安装隔离、恢复和替换。
- **命令、环境、发现数、通过与失败数、未测原因**
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_weknora.py' -v`：发现 26，通过 26，失败 0（Python 3.12.13，macOS arm64，耗时约 0.61 秒）；`python3 -B -m unittest discover -s tests -p 'test_connect_weknora.py' -q`：Python 3.9.6 下发现 26、通过 26（约 1.00 秒），核对 ≥3.9 语法兼容。
  - `python3.12 -B -m unittest discover -s tests -p 'test_connect_sqlite.py' -q`：发现 25、通过 25（共享映射提取后的 T05 回归）。`python3.12 -B -m unittest discover -s tests -p 'test_backend_isolation.py' -q`：发现 10、通过 10。`python3.12 -B -m unittest discover -s tests -p 'test_desktop.py' -q`：发现 11、通过 11。
  - `python3.12 -B -m unittest discover -s tests -q`：发现 321，通过 321，失败 0（上一批 295 + 本批 26，约 4.45 秒）。`python3 -B -m unittest discover -s tests -q`：Python 3.9.6 下发现 321，输出 `OK (skipped=1)`（1 项既有平台相关跳过，不计为通过或失败，约 6.76 秒）。
  - `python3.12 -B tests/project_brief_replay.py`：正例 20/20、越界 0/20、边界 10/10。`python3.12 -B tests/bootstrap_baseline.py`：4/34/1004 条临时 SQLite 回放完成；首屏偏好标题数 2/0/0、个人标题 0/30/30、内部核验 4/34/3 且 `complete=true`，与 T01–T05 记录一致。
  - `git diff --check` 通过；新增/触及的六个源与测试文件另核对 CRLF、尾随空白及末尾换行均为 0 问题；`py_compile` 通过。实际 wheel、Docker 镜像、桌面安装包、真实 TLS/HTTPS 和真实 WeKnora 请求未构建/未执行（环境约束同前批：无 `docker`、无离线 `setuptools` 缓存、无授权的隔离 WeKnora 测试实例与版本信息）；只验证了源文件清单、`package_files('onemem_connect')` 收录和模拟传输。
- **SQLite / 模拟 WeKnora / 真实隔离 WeKnora / 客户端证据**
  - SQLite：T05 的真实临时库 25 项回归通过并复用同一映射；共享映射只重构代码位置，SQLite 仍不导入 `weknora_receipts`，真实 `mode=ro` 快照、生命周期、替换与恢复证据沿用上批记录。
  - 模拟 WeKnora（全部为内存中的合成数据与标准库替身，无 socket）：验证主库端点/凭据最小化传递、内联与摘要目录、分页至 1000 与 1001 越限、页内/跨页重复、缺页/伪造 total、15 条摘要项恰好用满 30 次总详情、16 条摘要项在 30 次详情内整组失败、读中版本变化只停该记录、读中生命周期变化重算并保留独立项、完整重枚举发现目录移动即整组失败、单项片段与整项超时分层、同键冲突/分支/环/归档排除、两套安装精确 scope、P1–P4 与长画像/隐藏私人内容零泄露、目标替换/rebind、目录与目标故障恢复、故障后撤销及读中撤销、全部无 chunks/搜索/归档/历史请求。受限响应、错误、状态/锚点与请求记录均未含合成 API Key、隐藏标题或正文。
  - 单次 `scan` 的模拟调用数与耗时（Python 3.12.13，内存替身，每组预热后 5 次循环的中位/最小–最大毫秒；`kb` 为每次扫描的状态目标与来源身份两次元信息 GET，`list` 同时计入首轮枚举和末轮完整复核，`detail` 同时计入发现与最终回源；不是网络 P50/P95/P99，也不是真实 WeKnora 性能）：

    | 模拟主库样本 | 结果 / 输出文档 | kb | list | detail | 耗时 ms |
    | --- | --- | ---: | ---: | ---: | --- |
    | 空主库 | complete，0 | 2 | 2 | 0 | 中位 0.153（0.144–0.191） |
    | 4 条内联可核验项 | complete，4 | 2 | 2 | 4 | 中位 0.289（0.287–0.300） |
    | 30 条内联可核验项 | complete，30 | 2 | 2 | 30 | 中位 1.089（1.087–1.111） |
    | 15 条仅摘要可核验项 | complete，15 | 2 | 2 | 30 | 中位 0.697（0.656–0.869） |
    | 16 条仅摘要可核验项 | incomplete `detail_limit`，0 | 2 | 1 | 30 | 中位 0.547（0.534–0.555） |
    | 1,000 条不可分享项目行 | complete，0 候选 | 2 | 20 | 0 | 中位 53.018（51.157–53.253） |
    | 1,001 条不可分享项目行 | incomplete `scan_limit`，0 | 2 | 1 | 0 | 中位 2.631（2.624–2.686） |

  - 真实隔离 WeKnora：**未验证**。未连接或读取任何真实实例，也未确认目标部署的列表是否内联原始 Markdown、单库元信息是否返回 `created_at`、`page_size` 上限/排序稳定性、详情响应形状及真实网络时延。需在获准的隔离 WeKnora 中补测两套同 ID 不同内容目标、目录移动、分块无原文、详情超时、恢复与撤销，之后才可宣称真实 WeKnora 后端可用；这部分沿用 T09 发布验收。
  - 客户端证据：仅使用显式注入的 `ConnectRuntime`、真实 `MCPHTTPHandler` 和内存控制传输验证受限 HTTP；无真实桌面/CLI 客户端、模型、自动钩子或真实 TLS。
- **授权、只读、撤销、打包与回退的实际观察**
  - 只读与最小凭据：虚构传输记录确认只做 GET，所有请求 `retry=False`、`timeout>0`；传入请求的配置只含主库/凭据/SSL 校验键，不把 `WEKNORA_ARCHIVE_KB_ID`、`WEKNORA_HISTORY_KB_ID` 或 SQLite 路径交给新来源。新模块未记录日志；合成 API Key 不在状态、锚点、错误、`repr(scan)`、受限响应或隐藏正文中。无原文仅标记 `unverifiable`，永不调用 `/chunks` 取索引片段；`parse_status` 不代替原文存在性。
  - 精确范围与隐藏数据：共享安装只返回已批准的 global 项，独立 `Demo` 安装只返回精确 `Demo` 项；`Demo-old`、Personal、坏 Markdown 归属、归档/历史库及外部库详情均不入清单。真实 `source_mapping.py` 仍按原文全量版本号控制未选段变化；P1 片段化只停 P1，P2 独立仍可读；同键分歧、分支/环停受影响项；审批前片段不可选择，只有片段时 `empty_manifest`；旧授权遇到外部版本变化为 `partial review_required`，读中不稳定为 `verification_incomplete`，恢复原版本可重新 `ready`。
  - 撤销、故障与恢复：主库目录超时返回一条 `unavailable`（零条目、版本为空），恢复后同一有效授权重新 `ready`；主库元信息不可用时预览/新建为 `503 target_unavailable`，目录超时为 `503 manifest_unavailable`，待审请求保持 pending 且不签发；目标故障时所有者仍可撤销，恢复后旧令牌 401；读取线程暂停在最终详情回源期间撤销授权，释放后仅返回 401 `unauthorized`，无正文或 `structuredContent`。
  - 目标替换与回退：同 URL/主库 ID 但权威创建时间改变即触发 `TargetReplaced`，旧令牌 401、预览/批准 `409 target_mismatch`；所有者撤销后显式 `rebind_target()` 轮换目标 ID/绑定版本并清空 grants/requests，新申请只读新目标内容，旧内容零命中。`package_files('onemem_connect')` 自动包含 `weknora_source.py` 与 `source_mapping.py`，Dockerfile 的 `*.py` 规则与 `pyproject.toml` 包声明自动收录；新运行时仍未注入正式启动或任何旧入口，默认关闭，回退不需改旧工具/配置。
- **阻断项、待复核决定、下一批入口**　T06 可交独立审查；在真实隔离 WeKnora 验证前不得把 WeKnora 后端标为可用或上线。请重点复核：(1) WeKnora 物理身份使用“规范化主端点 + 主库 ID + 权威 `created_at`”；若部署在同一端点以同 ID 重建且不改变/不返回稳定创建时间，仅靠远端响应无法像 SQLite inode 一样检测替换，需要部署面保护或外部稳定实例标识并在 T09 演练；(2) 远端无跨请求事务，当前通过完整重枚举 ID/`total` + 对所有当时可解析的同范围 eligible 原文逐一最终回源重算生命周期来收敛窗口；若在两次目录读取之间，一个原先未知归属/非 eligible 的中段文档原地变成 eligible 且目录 ID/`total` 不变，首版仍承认这一并发窗口，T09 需在真实隔离环境复验并评估是否增加稳定目录版本/生命周期索引；(3) 主库目录上限 1000 按整库行计数，因远端不能精确按 scope 过滤，共享大库超过上限会不可用；详情总预算 30 同时覆盖发现与最终回源，15 条只有摘要的候选已用满；这是首版明确取舍；(4) `SourceScan.verified_at` 与 0.35 秒最终预留为适配器新增契约，T07 不应把核验时间当授权有效期，T09 应核对真实 API 的响应形状、延迟和超时语义。确认无阻断后的下一批为 T07，可将试读/审批接入蓝色主题与本机管理面；真实 WeKnora 联调、正式启动接线和跨平台制品仍由 T08/T09 或获准的真实隔离环境补验。
- **未解决问题**　(1) 真实隔离 WeKnora 的目录/详情响应形状、`created_at`、排序、分页、超时与性能未验证；(2) 同端点同 ID 重建的物理目标不可检测边界仍需部署面稳定标识；(3) 目录 1000 与详情 30 的首版预算可能拒绝大型共享库或摘要型目录，尚未做真实大库压测；(4) `pairing_key`/`grants_key`、新来源正式启动注入、真实 HTTPS/TLS、客户端/模型和打包制品沿用前批待办；(5) T01 整份状态与锚点同时回滚、SQLite WAL 旁路文件/跨平台锁、读事件保留上限仍存在。
- **用量（供应商计量）**　缓存输入：未知；非缓存输入：未知；输出：未知；实际费用：未知。本运行未暴露可读取的逐任务 token/计费计数器，按总计划「拿不到计量就写未知」记录，不作估算；无外部模型 API 或真实服务调用，无供应商重试。

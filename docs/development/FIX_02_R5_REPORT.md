# FIX-02-R5 单项收尾整改报告

2026-12-17 · OneMem 1.1.0 · 分支 `codex/fix-01-auth-security`

> **最终验收更新（2026-12-18）**：高级架构师已完成 FIX-02-R5 最终独立复审，确认最后一项 P1 关闭、未发现新的阻塞性问题，**FIX-02 正式通过并可结项**。三项已登记技术债维持后续维护裁决；FIX-03 获准进入，B1 正式发布仍需 FIX-03 完成真实环境与发行验收。

**结论：FIX-02-R4 独立复审唯一剩余的阻塞问题已修复；新增 7 项独立脚本双版本均 7/7，R3 原阻塞项 3/3，项目全量回归通过。等待高级架构师最终复审，B1 在复审通过前不得发布。**

本轮只处理目标身份解析阶段的换库信号传递，不修改三项已放行技术债：异常 204 HTTP 传输解析、未确认取消后的错配轮询终态、FIX-01 fork 继承实例锁。

## 1. 唯一阻塞问题：身份解析窗口换库被误判为不可用

- `sqlite_target_identity()` 在首次 `stat`、SQLite 读取代次、第二次 `stat` 之后明确区分：
  - 缺失、不可读或非普通文件：继续抛出 `TargetIdentityUnavailable`，保留暂时缺库正常恢复；
  - 前后均为普通文件但物理身份不同：抛出 `TargetReplaced`，不再降级为暂时不可用。
- `StateStore._resolve_target_identity()` 显式保留提供器抛出的 `TargetReplaced`，只有其他未知异常才转换为 `TargetIdentityUnavailable`。
- `capture_target_identity(snapshot=...)` 在解析前收到原绑定快照；若解析期间确认换库，按原绑定版本条件调用持久失效，只作废匹配的旧绑定，不误伤并发完成的新重绑。
- `GrantsService` 与 `PairingService` 在事务前捕获目标身份时传入原快照；已确认换库分别映射为 `target_mismatch` 并保持旧令牌 401，不再按 `target_unavailable` 继续后续核验。

## 2. 验证结果

| 检查 | 结果 |
| --- | --- |
| `review_fix02_r4.py` | Python 3.12 / 3.9.6 均 7/7 |
| `review_fix02_r3.py` 原阻塞项 | 两版本均 3/3 |
| `review_fix02_r3.py` 完整 14 项 | 两版本均 12/14；剩余两项为既有放行技术债 |
| `review_fix02_r2.py` | 两版本均 14/14 |
| `review_fix02_r1.py` | 两版本均 13/13 |
| 项目 Python 3.12 | 发现 451，通过 451，失败 0，错误 0，跳过 0（44.146 秒） |
| 项目 Python 3.9.6 | 发现 451，通过 449，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，51.280 秒） |
| 双版本 `py_compile`、`git diff --check` | 通过 |

新增三条项目回归分别覆盖应用令牌认证、创建应用授权、创建配对申请期间的身份解析换库，均验证当次零正文、持久失效和后续旧令牌 401。

## 3. 改动文件

- 生产代码：`src/onemem_connect/sqlite_source.py`、`state.py`、`grants.py`、`pairing.py`
- 测试：`tests/test_connect_sqlite.py`
- 文档：本报告、`FIX_02_R4_REPORT.md` 指针、`FIX_02_REPORT.md` 指针、`HANDOFF.md`

## 4. 提交时停止点（已由最终验收取代）

等待高级架构师最终复审 FIX-02；通过前不进入 FIX-03，不推送、不合并、不发布。

## 5. 最终验收结论

- 最终独立复审：应用认证、授权创建、配对创建三条身份解析换库路径均通过；7 项额外边界对照在 Python 3.12 与 3.9.6 各连续三轮 7/7。
- 最终回归：全量 unittest Python 3.12 451 通过；Python 3.9.6 449 通过、2 项既有 `tomllib` 跳过；既有 FIX-02/FIX-01 脚本结果保持不变。
- 允许保留的技术债：
  - FIX-02 P2-01：异常 204 HTTP 响应正文解析；
  - FIX-02 P2-02：未确认取消后的错配轮询终态；
  - FIX-01 P2-01：特定 fork 时序下继承实例锁等待。
- 阶段状态：FIX-01 已通过，FIX-02 本日正式通过，FIX-03 已批准进入但尚未实施；B1 发布等待 FIX-03，B2 暂不进入。

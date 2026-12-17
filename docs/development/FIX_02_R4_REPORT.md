# FIX-02-R4 最小整改报告

2026-12-17 · OneMem 1.1.0 · 分支 `codex/fix-01-auth-security`

**结论：FIX-02-R3 独立复审的两项阻塞问题已修复，上一轮 14 项脚本保持全通过，R3 三项阻塞用例双版本均 3/3。当前等待高级架构师最终复审；B1 在复审通过前仍不得发布。**

> **FIX-02-R5 更新**：R4 独立复审确认三项修复均通过，但发现目标身份解析阶段换库被误判为暂时不可用。唯一阻塞项已在 [FIX-02-R5 单项收尾整改报告](FIX_02_R5_REPORT.md) 修复；当前实现与验收以 R5 报告为准。

本轮严格限定为最小整改：只修复跨安装发送原配对凭据、首次 stat/打开之间换库未落失效、同 ID 中间版本抹掉删除历史。两个异常 HTTP 模拟问题和 FIX-01 既有 fork 锁问题按架构师裁决登记为技术债，不扩大修复范围。

## 1. P1-01：配对取消三方身份一致性

- `_cancel_pairing_request()` 在发送任何取消请求前同时核对：
  - 原待处理申请保存的 `host.origin` 与 `host.installation_id`；
  - 当前 profile 配置的 `origin` 与 `installation_id`；
  - `_verify_pinned()` 从实际主机取得并核验的 `origin` 与 `installation_id`。
- 任一项不一致立即抛出 `identity_changed`，不发送携带原 `request_id`/`device_code` 的取消请求，不创建新申请，并保留原 `_pairing` 与原主机绑定。
- 同地址同安装的正常取消仍发送一次并成功；同 profile 的其他 pending 请求不互相干扰；仅远端主机变化时仍在发送前拦截。

## 2. P1-02：所有已确认文件变化持久失效

- `SQLiteMemorySource._scan_snapshot()` 在首次 `stat` 与 SQLite 打开后再次比较物理文件身份；若两者不同，先调用按旧绑定版本条件写入的 `invalidate_target_binding()`，再抛出 `TargetReplaced`。
- 该条件写入只在当前状态仍绑定到该扫描快照时落标记；并发完成的新重绑不会被晚到旧观察误伤。暂时缺库/不可读仍不写失效标记。
- 现有三条确认路径统一进入持久失效：代次/摘要核验不符、打开前后物理文件变化、扫描结束前路径物理变化。

## 3. P1-02：删除身份与版本组合保留

- 私有 `deleted_rows` 从“身份→单一内容摘要”映射改为有界 `[row_identity, content_digest]` 组合列表，上限仍为 512。
- 同 ID 的中间内容版本出现时只作为新观察记录，不再删除先前已确认删除的身份/版本组合；原版本随后恢复会被重新命中并持久失效。
- 删除条目只由容量窗口淘汰，不由同 ID 当前内容覆盖；正常未删除行的内容编辑与回退仍不产生墓碑。

## 4. 允许带债的技术项

按本轮架构裁决，以下不阻断 FIX-02 放行：

1. **P2-01 异常 204 的传输解析**：标准库 `http.client` 可在进入 Connector 前按 204 丢弃声明长度的异常正文，导致 `_http()` 看不到 `b"null"`。真实 TLS/网关未复现，仅模拟字节流可见。
2. **P2-02 未确认取消后的错配轮询终态**：模拟取消 503 后，轮询可能收到另一 `request_id` 的 `410 pairing_expired` 并清理本地引用。未观察到旧凭据跨安装或旧令牌恢复读取。
3. **FIX-01 P2-01**：fork 继承实例锁的既有维护技术债保持原裁决。

## 5. 实际验证结果

| 检查 | 结果 |
| --- | --- |
| `review_fix02_r3.py` 仅阻塞项 | Python 3.12 / 3.9.6 均 3/3 |
| `review_fix02_r3.py` 完整 14 项 | 两版本均 12/14；仅余上述两项允许带债的模拟异常响应 |
| `review_fix02_r2.py` | 两版本均 14/14 |
| `review_fix02_r1.py` | 两版本均 13/13 |
| `review_fix02.py` | 两版本均 10/10 |
| `review_b1.py` | 两版本均 7/7 |
| FIX-01 R4 / R5 / R6 | 两版本均 5/5、8/8、5/6（R6 唯一失败为既有 P2-01） |
| 项目 Python 3.12 | 发现 448，通过 448，失败 0，错误 0，跳过 0（44.264 秒） |
| 项目 Python 3.9.6 | 发现 448，通过 446，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，51.009 秒） |
| 双版本 `py_compile`、`git diff --check` | 通过 |

## 6. 改动文件

- 生产代码：`src/onemem_connect/connector.py`、`sqlite_source.py`、`state.py`
- 测试：`tests/test_connect_client.py`、`test_connect_sqlite.py`
- 文档：本报告、`FIX_02_R3_REPORT.md` 指针、`FIX_02_REPORT.md` 指针、`HANDOFF.md`

## 7. 停止点

等待高级架构师最终复审 FIX-02；通过前不进入 FIX-03，不推送、不合并、不发布。

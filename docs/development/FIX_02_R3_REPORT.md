# FIX-02-R3 有限整改报告

2026-12-17 · OneMem 1.1.0 · 分支 `codex/fix-01-auth-security`

**结论：FIX-02-R2 独立复审退回的两项 P1 与两项 P2 已有限整改；新增 14 项独立脚本双版本全部通过，项目全量回归通过。等待高级架构师再次独立复审，B1 仍不得发布。**

> **FIX-02-R4 更新**：R3 独立复审确认上轮 14 项与并发重试等能力通过，但发现跨安装发送原配对凭据、两条旧正文恢复路径。阻塞项已在 [FIX-02-R4 最小整改报告](FIX_02_R4_REPORT.md) 修复；当前实现与验收以 R4 报告为准。

本轮只修复并发扫描核验、同库删除判断、取消状态机、跨范围误判与失败事务部分提交；保留私有代次表校验、随机代次、只读事务、配对归属隔离、审批版本、试读事件、8 KiB 预算和 FIX-01 权威机制。未进入 FIX-03，未推送、未合并、未发布。

## 1. P1-A：并发扫描与扫描末期替换

- `StateStore.observe_target_rows()` 在发现 `observation_revision` 已变化时返回 `False`，不再把冲突当作核验通过。
- `SQLiteMemorySource` 将冲突转换为内部重新核验信号，丢弃当前 SQLite 快照与已映射文档；在原请求剩余期限内重新读取私有状态，并从新的 `BEGIN` 只读事务重新读取代次、行与观察版本，最多重试 64 次。
- 重试后仍无法完成或期限耗尽时返回不完整扫描；上层转为 `unavailable`、零条、空版本，不交付旧快照正文。
- 扫描开始前后继续核对 dev/inode/出生时间与已提交代次；扫描结束时若 `stat` 确认路径已指向另一物理文件，调用按原绑定版本条件写入的 `invalidate_target_binding()` 持久化失效，再返回 `target_changed` 且无正文。
- 文件暂时缺失或无法读取仍按暂时不可用处理，不写失效标记；旧观察只作废与之匹配的旧绑定，不误伤并发完成的新重绑。

## 2. P1-A / P2-A：同库删除的精确行身份核验

- 私有 `_target_lifecycle` 不再用全库 `COUNT(*)` 推断删除，而是保存最多 1024 个已观察文档引用 `observed_doc_ids` 与不透明身份/内容摘要。
- 每次扫描在同一个只读 SQLite 事务内，仅对先前已观察的文档 ID 执行分块 `SELECT id FROM docs WHERE id IN (...)`，不读取范围外标题或正文。
- 只有“本轮 scope 行集合中消失”且“同一事务按精确 ID 确认该行已不存在”两侧同时成立时，才把对应身份/内容摘要写入墓碑。随后相同身份与内容复活会持久化失效并返回零正文。
- 另一 scope 的无关删除、某行暂时改成无 scope 文本但物理 ID 仍存在、以及随后的正常改回，不再触发误判。
- 超过 1024 条观察引用或 512 条墓碑后的更早历史、未观察到物理删除的内容型历史回退、删除与插入在两次扫描间等量抵消，仍属于受控 `rebind_target()` 恢复边界。

## 3. P1-B：取消状态机与原始响应处理

- 取消流程显式区分三种调用结果：
  - 返回 `None`：收到空响应 `204`，取消成功；
  - 返回一个 `ConnectorFailure`：收到状态码、协议 `code` 和原 `request_id` 均匹配的已核实终态；
  - 抛出异常：身份变化或未知结果，原请求与原主机绑定保留。
- `start_pairing()` 仅在前两种结果下继续创建新申请；主机再次核验发现 `identity_changed`/`identity_mismatch`、`401`、`503`、`202`、空体 `403` 等均中止并保留 `_pairing`、原 `device_code` 与原 profile/host。
- `_http()` 在 JSON 解码前检查 `204` 的原始字节；仅 `b""` 接受，`b"null"`、`b"{}"` 等带正文 `204` 一律为 `invalid_response`。配对与授权取消因此都不会删除原请求凭据。
- 错误响应只读取协议字段 `code`，不再把 `error` 当作等价协议码；`grant_not_found` 已加入已知错误映射。
- 只有 HTTP 状态、`code` 与原 `request_id` 三者全部匹配时，才清理本地记录并返回已核实终态。真实拒绝终态仍允许重发，取消已提交但 `204` 丢失仍可幂等重试。

## 4. P2-B：失败事务只提交失效标记

- `StateStore._run_transaction()` 捕获 `TargetReplaced` 后，从原始已验证 `state` 重新复制失效候选，不再复用回调中已部分修改的 `candidate`。
- 只写入失效标记、递增 epoch 并更新时间；回调内合成请求、设备、授权或绑定修改全部丢弃。
- 当前绑定已有失效标记时直接重抛，不重复提交或推进 epoch。

## 5. 改动文件

- 生产代码：`src/onemem_connect/state.py`、`sqlite_source.py`、`connector.py`
- 测试：`tests/test_connect_sqlite.py`、`test_connect_client.py`、`test_connect_state.py`
- 文档：本报告、`FIX_02_R2_REPORT.md` 统计口径、`FIX_02_REPORT.md` 指针、`HANDOFF.md`

## 6. 实际验证结果

| 检查 | 结果 |
| --- | --- |
| `python3.12 -B -m unittest discover -s tests -q` | 发现 445，通过 445，失败 0，错误 0，跳过 0（46.010 秒） |
| `/usr/bin/python3 -B -m unittest discover -s tests -q` | Python 3.9.6：发现 445，通过 443，失败 0，错误 0，跳过 2（既有 `tomllib` 条件跳过，49.755 秒） |
| `review_fix02_r2.py` Python 3.12 / 3.9.6 | 均 14/14 通过 |
| `review_fix02_r1.py` Python 3.12 / 3.9.6 | 均 13/13 通过 |
| `review_fix02.py` Python 3.12 / 3.9.6 | 均 10/10 通过 |
| `review_b1.py` Python 3.12 / 3.9.6 | 均 7/7 通过 |
| `review_fix01_r4.py` / `r5.py` | 两版本均 5/5、8/8 |
| `review_fix01_r6.py` | 两版本保持 5/6；唯一失败仍为已记录放行的 P2-01 |
| 双版本 `py_compile`、`git diff --check` | 通过 |

新增项目回归覆盖：并发恢复与并发删除双向交错、扫描结束时物理换库、scope 暂改与无关私人删除、失败事务回调回滚、主机身份变化前的第二次核验、空体 `204` 与非空 `204`、仅 `error` 字段的伪终态、授权取消 `204 null`。

## 7. 停止点

等待高级架构师独立复审；通过前不进入 FIX-03，不推送、不合并、不发布。

# OneMem（一忆 · 跨端 AI 长期记忆中枢） — 技术规格说明书（SPEC v2.3）

更新于 2026 年 12 月 18 日。以 `main` 的 `2f67220` 为准。常规入口提供 21 个工具，受限接入 B1 默认关闭。首版试点与扩展版的验证记录见[项目验收矩阵](PROJECT_BRIEF_SPEC.md#54-扩展能力验收)。

## 1. 系统架构

### 单后端运行约束

单个安装只运行一种后端。SQLite 使用本地文件、事务及本地文本检索，按需加载 Python 的 `sqlite3`。WeKnora 通过 API 读写知识库，运行时无需导入 `sqlite3`。两种安装共用 MCP 协议、记忆规则和项目授权代码。项目清单在顶层选择后端，所有项目使用同一种实现。worker 拒绝混合配置。后端故障不触发跨方案回退。

SQLite 的操作记录与活跃记忆同库。WeKnora 用 `weknora_receipts.py` 将回执按服务地址、知识库及归档目标分开保存，沿用原有操作标识。文件锁保护写入，按键原子替换 JSON，多条合并占用在一次替换中生效。只保留预览元数据、版本摘要、占用和操作结果。回执目录需持久化。旧文件由独立的 [离线转换工具](USER_MANUAL.md#升级旧版-weknora-操作回执) 读取，服务发现未转换的旧文件会阻止依赖这些回执的操作。

`tests/test_backend_isolation.py` 验证独立进程、错误配置、运行中配置变化、跨后端参数、并发占用和旧版回执转换。WeKnora 测试使用模拟接口。[管理页 P0、P1、P2](CONSOLE_PLAN.md) 已通过独立回环服务提供，原有 MCP HTTP 路由不变。

**本地验收记录（2026 年 12 月 13 日）**。132 项单测和 30 个 MCP 证据回放用例通过。两种本地安装均在临时目录验证了配置生成和冲突拒绝。禁用 `sqlite3` 后，通过本机 HTTP 模拟 WeKnora，两个独立进程先后导入同一份合成对话，只产生一次写请求，未创建 SQLite 文件。Docker 集成通过托管 CI。真实 WeKnora 已验证连接、目录和关键词检索，混合检索返回 HTTP 500。管理页写入验证使用临时 SQLite 和模拟 WeKnora。

下图为 WeKnora 部署示例。SQLite 部署中，MCP 服务直接读写所选本地文件。

```mermaid
flowchart TB
    subgraph Local["本地客户端（stdio / Remote HTTP）"]
        L1["Antigravity / OpenCode / WorkBuddy / Paseo"]
        L2["Gemini App / Muse AI / dsh"]
    end

    subgraph Remote["远程 / 移动端"]
        R1["ChatGPT Web / Desktop / iOS"]
    end

    subgraph Cloud["云主机（Linux · 7×24h）"]
        F["HTTPS 入口<br/>Tailscale Funnel (443) / Caddy"]
        M["personal-memory-mcp (v1.1.0)<br/>systemd · 127.0.0.1:3789"]
        W["WeKnora-app<br/>127.0.0.1:8080 · KB: mem"]
    end

    Local -->|"stdio 调用 OneMem<br/>或 HTTPS Remote MCP"| M
    Remote -->|"HTTPS POST + Bearer"| F --> M
    M -->|"内网 HTTP"| W
```

### 1.1 存储后端抽象

常规服务公开 21 个 MCP 工具，通过统一后端接口访问存储，`get_backend(cfg)` 依据 `MEMORY_BACKEND` 选择实现（**未设置或为空时一律为 `weknora`**，兼容既有后端选择）：

| 接口方法 | 语义 | `WeKnoraBackend` | `SQLiteBackend` |
| :--- | :--- | :--- | :--- |
| `list_docs()` | 列出全部文档 `[{id,title,parse_status,updated_at}]` | 按 `total` 或空页结束；接口失败或分页无进展时报错 | `SELECT ... FROM docs ORDER BY updated_at DESC` |
| `read_doc(id)` | 读取正文 | `GET /api/v1/chunks/{id}` 去重拼接 | `SELECT content FROM docs` |
| `create_doc(title, body)` | 写入，返回 `(new_id, error)` | `POST .../knowledge/manual` | `INSERT`（并同步 FTS 索引） |
| `delete_doc(id)` | 删除，返回 HTTP 风格状态码 | `DELETE /api/v1/knowledge/{id}` | `DELETE`（不存在返回 `404`） |
| `search(query, top_k)` | 检索，返回 `[{doc_id,title,score,content}]` | `hybrid-search`（Vector + BM25） | FTS5 `MATCH`（`bm25` 排序），无命中 / 词长 < 3 / 无 FTS5 时回退 `LIKE` |

**SQLite 后端细节**：
- 数据库文件：`MEMORY_DB_PATH`（缺省 `~/.config/memory-mcp/memory.db`；Docker 为 `/app/data/memory.db`，挂载命名卷 `memory_data`）。
- 表结构：`docs(id TEXT PRIMARY KEY, title, content, created_at, updated_at)` + 虚拟表 `docs_fts(title, content)`（`tokenize='trigram'`，使中文无需分词即可子串检索；SQLite < 3.34 或无 FTS5 时自动降级为 `LIKE`）。
- 并发：每次操作独立连接并启用 `PRAGMA journal_mode=WAL`，支持多个本地客户端进程与 `ThreadingHTTPServer` 同时读写。

---

## 2. 数据模型与命名规范

### 2.1 标题前缀路由表
服务端通过 `format_title(type, raw_title)` 自动规范化标题，在单知识库中实现严格分层：

| `type` 枚举值 | 自动前缀 | 命名规则 | 覆盖/演进策略 |
| :--- | :--- | :--- | :--- |
| `profile` | `[L0-Profile]` | 固定单文档 `[L0-Profile] 个人核心画像` | 同名内容变更时先预览，再经确认归档旧版本并发布新版 |
| `preference` / `habit` | `[L1-Pref]` | `[L1-Pref] <领域主题>` | 同类型同范围的同名变更需要确认 |
| `decision` | `[L2-ADR]` | `[L2-ADR] YYYY-MM-DD <决策主题>` | 推翻时调用 `memory_supersede` |
| `project` | `[L3-Project]` | `[L3-Project] <项目名>` | 按项目聚合持续更新 |
| `playbook` | `[L4-SOP]` | `[L4-SOP] <排障/方法论主题>` | 同范围的同名变更需要确认 |

### 2.2 文档正文格式
```markdown
# [L4-SOP] 标题

> Type: playbook | Scope: global | Status: active | Updated: YYYY-MM-DD
> Tags: [tag1, tag2] | Source-Agent: antigravity

<Markdown 正文内容>
```

### 2.3 记忆文档判定与三道门控路由管道

![AI 记忆文档判定与路由动态架构图](./assets/memory-decision-flow.svg)

> 交互式动态演示：[docs/memory-decision-flow.html](./memory-decision-flow.html)

| 门控阶段 | 判定逻辑 | 放行动作 | 拦截 / 分流动作 |
| :--- | :--- | :--- | :--- |
| **Gate 1：写前安全门控** | `has_secret()` 正则扫描标题与正文（`sk-*`/`ghp_*`/`AIza*`/`AKIA*`/私钥/明文密码） | 进入 Gate 2 | 立即阻断，返回 `Refused` 错误 |
| **Gate 2：长期价值与信噪比判断** | 评估是否具备跨会话复用价值且粒度精炼（排除整份大文档与一次性流水账） | 进入 Gate 3 | 分流至 GitHub / 项目文档库；仅按需提炼 `[L3-Project]` 摘要 |
| **Gate 3：分层前缀与冲突路由** | 规范化 `L0–L4` 前缀并按类型和范围查重 | 同名变更或疑似重复返回差异供确认 | 明确替换同范围内不同标题的旧结论时调用 `memory_supersede` |

---

## 3. MCP 协议规范（JSON-RPC 2.0）

第 3.1–3.3 节适用于常规客户端。仅在显式启用的受限服务中，应用才可通过独立路由调用 [`memory_bootstrap`](#34-新设备受限接入)。两套入口不互认凭据。

- **协议版本**：`2024-11-05`
- **Server Info**：`{"name": "personal-memory-mcp", "version": "1.1.0"}`。版本号与 Python 包一致。升级后通过 `tools/list` 和只读工具调用验证功能。
- **支持方法**：
  - `initialize`
  - `notifications/initialized`（HTTP 返回 `202`）
  - `ping`
  - `tools/list`
  - `tools/call`

### 3.1 HTTP 传输层规格（`--http` 模式）
| 路径 | 方法 | 鉴权 | 响应 |
| :--- | :--- | :--- | :--- |
| `/health` | `GET` | 无需鉴权 | `200 {"status":"ok","service":"personal-memory-mcp","version":"1.1.0"}` |
| `/mcp` 或 `/memory-mcp` 或 `/` | `POST` | 共享模式使用配置的 `MEMORY_MCP_TOKEN`；启用 `--project-config` 后使用项目清单中的令牌 | `200 application/json`（JSON-RPC 2.0 响应）；缺失所需令牌或令牌错误返回 `401` |

### 3.2 MCP 工具输入与返回

带项目范围的搜索、开工简报和活跃原文读取见 [项目开工简报技术 SPEC](PROJECT_BRIEF_SPEC.md)。以下保留无范围请求和既有工具的契约。

1. **`memory_get_core_profile`**
   - Input: `{}`
   - 独立定位核心画像，兼容旧版画像标题。画像最多返回 1,500 个 Unicode 字符，目录最多返回 30 条最近更新的记录。`total_memories` 为活跃记忆总数，后端未提供时为 `null`。
   - 保留 `core_profile_doc_id`、`core_profile`、`total_memories`、`memory_catalog`。用 `profile_has_more`、`profile_next_offset` 和 `profile_revision` 继续读画像，用 `catalog_has_more` 和 `catalog_next_cursor` 继续翻目录。`profile_lookup_complete: false` 表示本次有界查询未能确认画像状态。

2. **`memory_search`**
   - Input: `{query: string (required), type?: enum, top_k?: int (default 5)}`
   - Behavior: 调用后端 `search()`（WeKnora：`POST /api/v1/knowledge-bases/{kb_id}/hybrid-search`；SQLite：FTS5 / `LIKE`），按 `type` 对应前缀过滤后截取 Top-K。
   - Output: `{query, type_filter, results: [{doc_id, title, score, content}]}`

3. **`memory_upsert`**
   - 输入 `{type, title, content, scope?, tags?, source_agent?, allow_similar?}`。同名记录作用域和类型一致、正文和标签也一致时，可返回 `unchanged` 和已有 ID。
   - 同名变更返回 `needs_review` 和待确认的差异。不同标题的相似记录返回候选。仅在用户明确保留不同标题时使用 `allow_similar`。
   - 候选范围以原始 Markdown 中的类型与范围为准。无法核对归属的旧记录需要单独检查。

4. **`memory_supersede`**
   - Input: `{old_doc_id: string (required), type: enum (required), title: string (required), content: string (required), reason?: string, scope?: string, tags?: string[], source_agent?: string}`
   - 旧记录须处于活跃状态，且类型和范围可核验并一致。不同标题先保存带 `Supersedes` 的新版再移出旧记录，响应中的 `delete_status` 表示移出结果。SQLite 或配置归档库的 WeKnora 可返回 `archive_id`。同名变更返回待确认预览。
   - Output: `{action: "superseded", deleted_old_doc_id, delete_status, new_doc_id, title}`

5. **`memory_list`**
   - 输入 `{prefix?: string, limit?: int, cursor?: int}`。页大小支持 1–100。继续翻页时保留 `prefix`，沿用返回的 `next_cursor`。
   - 分页返回 `{total, memories, has_more, next_cursor}`。WeKnora 按前缀浏览时可能需要跳过仅在标题中间命中的文档，因此页面可以少于 `limit`，以 `has_more` 判断是否结束。`total` 此时为 `null`。
   - 省略 `limit` 和 `cursor` 时兼容完整列表，返回 `{total, memories}`。

6. **`memory_read_core_profile`**
   - 输入 `{doc_id: string, offset?: int, revision?: string}`。启动响应的 `profile_next_offset` 和 `profile_revision` 可直接传入。偏移从 0 开始，按 Unicode 字符计算。
   - 每次最多返回 1,500 字符，带 `profile_next_offset`、`profile_has_more`、`profile_revision`、`profile_source`。同一画像的内容变更时，旧版本校验值会触发重新读取提示。

7. **`memory_stats`**
   - 输入 `{}`。按需返回 `{total_memories, counts_by_level}`，未分类条目计入 `other`。仅统计活跃记忆。

8. **`memory_archive_preview` 与 `memory_archive_commit`**
   - 预览输入 `{doc_ids: string[]}`，1–30 个不同的活跃 ID。返回 `preview_id`，以及带编号、ID、标题和状态的所选条目。准备就绪的条目绑定原文版本。
   - 确认输入 `{preview_id: string, confirm: true}`。逐条核验后返回 `archived`、`changed`、`missing`、`unavailable`、`pending`、`failed` 或 `blocked`。归档库不可用时停止未处理条目。已确认的执行结果随同一预览 ID 返回。
   - SQLite 在单事务中验证快照、移出活跃表并清理全文索引。WeKnora 验证独立库的原始 Markdown 后再移除活跃条目。创建回包不可确认时，按持久化的操作标识对账。

9. **`memory_archive_list` 与 `memory_restore`**
   - 无参数时返回历史目录 `{total, memories}`，传入 `archive_id` 返回对应原文。恢复输入 `{archive_id: string, current_doc_id?: string, request_id?: string}`，成功返回原记录 ID、归档 ID 和恢复后的活跃 ID。
   - 恢复时，同类型、同范围内的同名活跃记录或核心画像会触发 `needs_review`。缺少归属信息的同名记录也需要核对。明确选择匹配的 `current_doc_id` 后可归档并替换。重试使用同一组参数，只有用户明确要求重新恢复时才使用新的 `request_id`。

10. **`memory_merge_preview` 与 `memory_merge_commit`**
   - 预览接受 1–10 个具有相同已知类型和范围的 `doc_ids`。只传 ID 时返回原文。提供 `title`、`content` 时返回差异、`preview_id` 和拟定 `draft`。未指定标签时保留可读取的源标签。
   - 确认输入 `{preview_id, draft, confirm: true}`。已确认的草稿、源 ID 和全文版本绑定在一起。变更原文或草稿时需要重新预览。
   - SQLite 在同一个事务内归档、写新稿并清理旧索引。WeKnora 使用已配置的独立归档库；写回并检索到新稿后才逐条移出旧记录。返回 `pending` 时按相同参数重试，成功后返回新 ID 和每条源的 `archive_id`。

11. **`memory_review`**
   - 输入 `{scope: string, scan_limit?: int, cursor?: string}`，由用户在对话中指定一个精确范围。每页扫描 1–50 条活跃目录记录，默认 30 条。游标沿用首屏的范围、后端、页大小和 UTC 日期。SQLite 按 ID 读取，WeKnora 按创建时间读取。SQLite 使用只读连接；WeKnora 先读目录中的原始 Markdown，必要时取单条原文。
   - `records` 提供本页项目内的 ID、标题、类型、范围和更新时间。归档依据是明确的生命周期标签 `closed`、`completed`、`obsolete`、`superseded`、`已结项`、`已废弃`、`已替换`，或本页同类型记录的明确 `Supersedes` 链接。合并候选比较同项目同类型记录的相同正文、共同标签或标题词组，排除已扫描范围内有明确结项、废弃或替换证据的记录。两种建议都需要用户选择后再走现有预览和确认。
   - `comparison_scope` 为 `current_and_previous_pages`。每组包含至少一条本页记录和至多一条前页记录。用 `comparison_records` 解析被引用的前页 ID，该字段的记录形状与 `records` 一致。同一份报告的不同页可能引用相同的前页来源。每次最多回读前 1,000 条目录记录，以距离本页最近的记录为起点。WeKnora 回读最多耗时约 5 秒，最多补取 30 条单篇原文。
   - `comparison.examined_prior` 为本次回读到的前页记录数。受回读范围、目录变动或原文不可用影响时，`comparison.complete` 为 `false`，原因见 `comparison.issue`。目录变动时丢弃该次的前页比较结果。需要重新核对前页时，可重试请求本页所用的游标。顶层 `complete` 表示目录分页完成，比较覆盖情况由 `comparison` 单独报告。
   - `stale_for_review` 列出 90 天及以上未更新的记录。更新时间缺失、无效或在未来时单独标示。缺少可信范围或原文的记录仅计入 `scan.skipped`。报告不返回正文，也不创建预览或修改活跃库、归档库、操作收据。
   - `scan` 返回本页与累计扫描条数、目录总数及跳过原因。`catalog_read_failed` 或 `document_read_failed` 会保留已核验结果，标记 `complete: false` 并返回可续读游标。把响应的 `next_cursor` 作为下一次请求的 `cursor`，保留相同范围和页大小。若上一条记录的位置已改变，返回 `catalog_changed` 和 `restart_required: true`。

### 定期整理提醒

- `personal-memory-mcp --review-reminder SCOPE` 执行一次只读整理。复用同一后端与 `memory_review` 分页规则，默认最多 20 页，每页 50 条，可用 `--reminder-max-pages` 调整至 1–100 页。扫描使用 60 秒预算。目录读取失败、目录位置变化、页数上限或比较覆盖不完整会记录在报告的 `issues`，保留已经取得的结果并返回非零退出码。
- `--reminder-dir` 指定最新 JSON 报告的目录，默认 `~/.config/memory-mcp/reviews`。同一目录按后端目标和项目范围保留一个 `review-<目标及范围摘要>.json`，以原子替换发布，文件仅当前用户可读写。旧版按范围命名的文件会保留，固定文件名的外部脚本需改用新路径。报告包含候选、引用元数据及扫描情况。扫描只读取记忆，归档和合并沿用手动确认。
- 有候选、待核对项或扫描不完整时才输出提醒。共享模式可用 `MEMORY_REVIEW_WEBHOOK_URL` 发送 HTTPS POST，正文只携带摘要 `{"text":"项目、统计和覆盖提示"}`。`Idempotency-Key` 随报告内容确定，连接采用 10 秒超时，拒绝重定向。发送失败时保留报告并返回非零退出码。当前项目清单模式支持本地报告与标准输出提醒。

### 3.3 图关系、历史对话与生成任务

| 工具 | 请求 | 返回和限制 |
| --- | --- | --- |
| `memory_graph_retrieve` | `{scope, root_ids, depth?}`，1–5 个源 ID，1–3 跳，默认 2 | `{scope, status, nodes, edges, complete}`。仅遍历 Markdown 正文中声明的 `Related-Memory: 关系 ID` 出边，最多返回 12 个同范围节点，边包含 `source_id`、`relation`、`target_id`。返回的是已核验节点，预算或读取受限时通过 `partial` 或 `unavailable` 报告。 |
| `memory_history_search` | `{scope, query, top_k?}`，`top_k` 1–20，默认 5 | 在独立历史库返回匹配的原文片段及其 `doc_id`、`revision`。SQLite 在本地历史库执行 FTS 或子串检索，WeKnora 使用项目定向检索并核对原文。 |
| `memory_read_history` | `{scope, doc_id, offset?, revision?}` | 读取经过范围校验的历史原文片段，续读使用 `next_offset` 和返回版本。 |
| `memory_queue_generation` | `{scope, task?, request_id?}`，WeKnora 可选 `semantic`、`rerank` | 以项目和请求 ID 保存任务。复用相同 ID 和参数可查询已提交任务，用相同 ID 提交不同参数会返回错误。 |
| `memory_generation_status` | `{scope, job_id}` | 返回 `queued`、`running`、`complete`、`failed` 或 `not_found`。完成结果为带原文出处的项目简报。 |

历史导入接受 ChatGPT `conversations.json` 或带消息数组的通用 JSON。SQLite 在独立库内以确定性片段 ID 写入，WeKnora 在指定历史知识库内按操作回执核对写入。发现潜在凭据的消息计为阻断；导入保留 JSON 内的附件引用。 [历史导入用法](PROJECT_FEATURES.md#导入整份历史对话)

生成任务目录按后端目标和项目配置区分。worker 对任务文件加锁并原子写回，恢复时继续处理未完成任务。项目简报不可用时最多尝试 3 次，结果保留原简报的覆盖状态。 [后台任务用法](PROJECT_FEATURES.md#运行后台生成任务)

### 3.4 新设备受限接入

**启用条件。** B1 代码已合入，FIX-02 已通过复审。常规 `--http` 未注入 `ConnectRuntime` 时，`GET /memory-connect/v1/host` 和 `POST /memory-connect/mcp` 均返回 404。主机管理页还需显式注入 `connect_owner`。只读会话不能审批或撤销，锁定项目的会话不能管理整机。`--desktop`、`--console` 和 `--console-write` 均不会自行启用 B1。

**控制接口。** 在 `/memory-connect/v1` 下，`GET /host` 仅返回安装标识、协议版本和连接方式。设备经 `POST /pairings` 申请，由所有者核对 8 位短码并批准，再通过 `POST /pairings/exchange` 单次领取设备凭据。短码有效 10 分钟，设备登记有效 30 天，初始读取权限为零。每个应用实例经 `POST /grants` 单独申请、预览和确认，经 `POST /grants/exchange` 领取凭据。授权从批准起默认 24 小时，可选 1 小时，最晚随设备到期。

**受限读取。** `POST /memory-connect/mcp` 只接受应用凭据，`tools/list` 仅列出 `memory_bootstrap`。唯一可选参数 `max_chars` 为 256–1200 的整数，默认 1200。服务端按绑定范围重新核验已批准的 L0 画像摘录和 L1 偏好。超预算时跳过整条，含 `content` 和 `structuredContent` 的工具结果最多 8 KiB。返回前复核授权，撤销后丢弃在途正文。禁止回退到常规工具、其他范围或另一后端。

| 结果 | 含义与处理 |
| --- | --- |
| `ready` | 返回全部已核验的获批条目，至少一条。 |
| `partial` | 仅返回能核验且放得下的条目，可以为零条。变更、归档、冲突等可使相关条目暂停。 |
| `empty` | 有效清单没有选中项，不能据此推断原库为空。 |
| `unavailable` | 核验暂时无法完成，`items` 为空，可以稍后重试。 |
| HTTP 401 | 凭据无效、过期、已撤销或绑定已失效。停止读取，不返回记忆内容。 |

**恢复与重试。** 取消、并发核验、SQLite 换库和所有者换绑的处理见[首次接入规格](MEMORY_BOOTSTRAP_SPEC.md#已合入的故障处理规则)。[本机复测](MEMORY_BOOTSTRAP_GUIDE.md#本机手动复测)使用临时 SQLite 和真实回环 HTTP。WeKnora 仅有模拟服务结果，正式发布仍需 FIX-03 真实环境与发行验收。

---

## 4. 底层存储依赖

### 4.1 WeKnora REST API（`MEMORY_BACKEND=weknora`）

| 操作 | Endpoint | 说明 |
| :--- | :--- | :--- |
| 列举文档 | `GET /api/v1/knowledge-bases/{kb_id}/knowledge?page=1&page_size=100` | Header: `X-API-Key` |
| 读取切片 | `GET /api/v1/chunks/{doc_id}?page=1&page_size=50` | 用于重建 `[L0-Profile]` 全文与灾备导出 |
| 混合检索 | `POST /api/v1/knowledge-bases/{kb_id}/hybrid-search` | Vector + BM25 混合召回，兼容旧版 GET |
| 手动写入 | `POST /api/v1/knowledge-bases/{kb_id}/knowledge/manual` | Body: `{title, content, status: "publish"}` |
| 删除文档 | `DELETE /api/v1/knowledge/{doc_id}` | 同步清除关联切片与向量 |

### 4.2 SQLite（`MEMORY_BACKEND=sqlite`）

仅依赖 Python 标准库 `sqlite3`，无网络依赖；表结构与检索策略见 1.1。

---

## 5. 安全与可靠性规格

### 5.1 写前敏感凭据拦截（`SECRET_PATTERNS`）
`memory_upsert` 与 `memory_supersede` 在写入前强制扫描标题和正文，命中以下任一模式即拒绝并返回错误：
- `sk-[A-Za-z0-9_-]{16,}` / `(sk|rk)_(live|test)_[A-Za-z0-9]{16,}`（API Keys / Stripe）
- `ghp_[A-Za-z0-9]{20,}` / `gho_[A-Za-z0-9]{20,}` / `github_pat_[A-Za-z0-9_]{20,}`（GitHub PAT / OAuth Token）
- `AIza[0-9A-Za-z-_]{25,}`（Google API Keys）
- `AKIA[0-9A-Z]{16}`（AWS Access Key ID）
- `xox[baprs]-[A-Za-z0-9-]{10,}`（Slack Tokens）
- `mmcp_[A-Za-z0-9_-]{20,}`（本服务自身 Bearer Token 防误存）
- `eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}`（JWT）
- `(postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|amqp)://user:pass@...`（带凭据数据库连接串）
- `-----BEGIN [A-Z ]*PRIVATE KEY-----`（私钥块）
- `(password|passwd|secret_key|access_token|api_key|apikey|auth_token|client_secret)\s*[:=]\s*...`（明文密码/密钥赋值）

### 5.2 环境变量配置

每次启动只读取一个文件。优先使用 `--env-file` 或 `MEMORY_MCP_ENV_FILE` 指定的文件，找不到即报错。未指定时按工作目录、模块上级目录、模块目录、用户配置目录的顺序采用首个含 OneMem 设置的 `.env`。非空进程环境变量优先。所选文件与环境变量声明不同后端时拒绝启动。非空未知后端名会报错。过滤未选方案的专属参数，服务启动后固定配置，修改后重启相关进程。容器通过进程环境变量 `MEMORY_DATA_DIR=/app/data` 将默认数据、回执、报告和任务放在持久卷中。
| 变量名 | 必填 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `MEMORY_BACKEND` | 否 | `weknora` | 存储后端：`weknora` 或 `sqlite`；未设置 / 为空视为 `weknora` |
| `MEMORY_DB_PATH` | 否 | `~/.config/memory-mcp/memory.db` | 仅 `sqlite`：数据库文件路径（Docker 为 `/app/data/memory.db`） |
| `MEMORY_HISTORY_DB_PATH` | 否 | `<MEMORY_DB_PATH>.history` | SQLite 对话历史的专用数据库文件 |
| `WEKNORA_BASE_URL` | `weknora` 时必填 | - | 云端同机填 `http://127.0.0.1:8080`，Docker 同机填 `http://host.docker.internal:8080`，远程填 `https://<host>` |
| `WEKNORA_API_KEY` | `weknora` 时必填 | - | WeKnora 工作空间 API Key（`X-API-Key`） |
| `WEKNORA_KB_ID` | `weknora` 时必填 | - | 目标记忆知识库 UUID（如 `mem`） |
| `WEKNORA_ARCHIVE_KB_ID` | WeKnora 的确认合并、主动归档与恢复需要 | 空 | 独立于活跃库的归档知识库 UUID，保存历史 Markdown 草稿 |
| `WEKNORA_HISTORY_KB_ID` | WeKnora 历史对话导入需要 | 空 | 独立的对话历史知识库 UUID |
| `MEMORY_ARCHIVE_STATE_PATH` | 否 | `~/.config/memory-mcp/archive-operations.db` | 仅 WeKnora。兼容旧路径的前缀，JSON 回执目录为前缀加 `.d`。Docker 默认目录为 `/app/data/archive-operations.db.d/` |
| `WEKNORA_CONSOLE_URL` | 否 | 空 | 仅 WeKnora 管理页的原生控制台入口，禁止嵌入凭据、查询参数和片段 |
| `WEKNORA_VERIFY_SSL` | 否 | `true` | 是否校验 WeKnora 上游 TLS 证书（自签名证书可设 `false`） |
| `MEMORY_MCP_HOST` | 否 | `127.0.0.1` | HTTP 监听地址（Docker 内自动设为 `0.0.0.0`） |
| `MEMORY_MCP_PORT` | 否 | `3789` | HTTP 监听端口 |
| `MEMORY_MCP_TOKEN` | 建议 | 空 | Bearer 鉴权令牌（恒定时间校验）；公网暴露时必须配置 |
| `MCP_DOMAIN` | 否 | `localhost` | 启用 `docker compose --profile caddy` 时的公网 HTTPS 域名 |
| `BACKUP_DIR` | 否 | `./backups` | 只读灾备导出目录 |
| `MEMORY_JOB_DIR` | 否 | `~/.config/memory-mcp/generation-jobs` | 后台任务状态目录，Docker 默认 `/app/data/generation-jobs` |

上述环境变量优先级适用于共享安装。启用 `--project-config` 时，各项目的后端、令牌与存储设置由清单单独提供。 [隔离和后台功能配置](PROJECT_FEATURES.md)

### 5.3 项目访问边界

- `--project-config` 为整个服务选择一种后端，并为每个项目配置唯一令牌和独立存储。SQLite 使用各自的活跃与历史文件。WeKnora 使用各自的活跃知识库及选配的归档和历史知识库。清单内重复使用的数据目的地会被拒绝。存储内已有数据的归属由部署者核对。
- HTTP 首先由 Bearer 令牌选择项目配置，项目内工具使用绑定范围。传入其他范围的请求会被拒绝。共享模式中的 `scope` 只约束检索，使用独立权限需显式启用项目清单。
- stdio 使用 `--project` 预先选择项目。本地文件及进程访问权限由操作系统账号控制。对话导入使用本地维护命令，客户端通过 MCP 检索已导入的内容。 [项目权限配置](PROJECT_FEATURES.md#启用项目权限)

### 5.4 可靠性规格
- **提交确认后才移出旧记录**。合并流程先保护原文，新稿写入并验证可用后再处理旧条目。写入失败时旧文档保留。
- **优雅退出**：HTTP 模式 `SIGTERM` 处理函数在独立线程调用 `srv.shutdown()`（直接在主线程调用会与 `serve_forever()` 死锁），并设置 `daemon_threads`，`systemctl restart` 后按健康和工具探测确认新版已加载。

---

## 6. CLI 命令与一键部署规格

| 命令 / 清单 | 用途 |
| :--- | :--- |
| `python3 src/server.py` | 默认本地 `stdio` 模式 |
| `python3 src/server.py --http [--host ...] [--port ...]` | `Streamable HTTP` 服务端模式（支持 `SIGTERM` 优雅退出） |
| `python3 src/server.py --desktop [--no-open]` | 自动在本机空闲端口启动，默认打开浏览器选择模式。可用 `--no-open` 只输出完整启动链接。与固定权限的两个入口互斥。 |
| `python3 src/server.py --console-write [--scope SCOPE] [--reminder-dir DIR]` | 可写管理页，沿用只读页的本机监听和项目授权。两种启动参数互斥。 |
| `python3 src/server.py --console [--scope SCOPE] [--port PORT]` | 独立只读服务，仅监听 127.0.0.1，默认 3790。隔离模式要求 `--project-config FILE --project SCOPE` |
| `python3 src/server.py --check` | 校验配置并实测后端：WeKnora 检查 API 连通性；SQLite 检查数据库可打开并显示检索模式（FTS5 trigram / LIKE 回退）与记忆条数 |
| `python3 src/server.py --generate-token` | 生成高强度随机 `mmcp_` 前缀 Bearer Token |
| `python3 src/server.py --http --project-config projects.json` | 启动项目令牌绑定的 HTTP 服务，本地 stdio 则改用 `--project-config projects.json --project SCOPE` |
| `python3 src/server.py --import-history FILE --scope SCOPE` | 导入共享安装中的一个项目。隔离安装用 `--project-config projects.json --project SCOPE` 选择目标 |
| `python3 src/server.py --refresh-project SCOPE --refresh-interval SECONDS` | 独立进程更新项目简报快照 |
| `python3 src/server.py --worker` 或 `--worker-once` | 常驻处理生成队列，或执行当前可运行任务后退出 |
| `./install.sh [--backend sqlite\|weknora] [--mode docker\|systemd\|local] [--caddy]` | 交互式/参数化一键部署脚本；缺省 `--backend` 时先弹出后端选择菜单（默认 SQLite），选 SQLite 不再询问任何 `WEKNORA_*` |
| `docs/install-wizard.html` | 网页安装向导（五语言）：选后端与部署方式，生成 `bash <(curl ...) --backend ... --mode ...` 命令、`.env` 预览与客户端配置 |
| `docker-compose.yml` + `deploy/Dockerfile` | 非 root 容器、`/health` 检查、可选 Caddy 及 `worker` profile；命名卷 `memory_data` 持久化数据库及本地任务状态 |
| `render.yaml` / `railway.json` | 云平台一键托管部署清单 |

## 7. 本机管理页接口

`src/onemem_console/` 随 Python 包及容器镜像分发。服务只对 `/`、`/app.js`、`/manage.js`、`/explore.js`、`/capture.js`、`/projects.js`、`/style.css` 提供静态 GET。数据接口统一使用同源 POST 和 JSON，避免检索词进入 URL。每次启动生成独立的一小时 Bearer 凭据，以 URL 片段交付，校验精确 Host、Origin、有效期及参数白名单。请求体上限 16 KiB，普通变更预览上限 256 KiB，历史导入预览与确认上限均为 16 MiB。响应禁用缓存、嵌入和外部资源。前端以文本呈现所有记忆。

桌面模式额外开放同源 POST `/api/launcher` 和 `/api/mode`。启动凭据只用于选择模式，不可直接访问记忆。前者返回方案、项目锁定状态、归档可用性、剩余时间和选择模式用的 CSRF 值。后者要求该值及 `mode` 为 `read`、`write` 或 `exit`，只允许一个活动会话。选择模式时重新签发会话、签名密钥及 CSRF 值，清空预览票据。模式变更与写操作串行，沿用同一安装和项目限制。退出使当前会话失效，原始桌面启动链接在剩余有效期内仍可重新选择。切换不延长一小时有效期。固定权限服务不提供这两个接口。

| 只读路径 | 输入及边界 |
| --- | --- |
| `/api/session` | 空对象。返回本机方案标志、初始范围、锁定标志、剩余秒数和可选原生前端链接。 |
| `/api/memories` | 范围、类型、关键词和签名游标。每页最多 24 条。SQLite 使用只读快照，WeKnora 在服务端核对知识库和原文，稀疏结果需续页。 |
| `/api/source` | 范围、来源 ID、版本及可选偏移量。调用 `tool_read_active`，版本不一致时返回 `changed`。 |
| `/api/brief` | 精确项目范围，复用 `tool_get_project_brief`。 |
| `/api/review` | 精确范围和签名游标，复用 `tool_review`。记录和跨页引用带版本。分开展示目录完成状态和比较覆盖。 |
| `/api/search` | 精确范围、查询、类型、返回条数。使用 MCP 同一范围检索实现。仅 WeKnora 接受语义和重排参数。 |
| `/api/archives`、`/api/archived` | 同范围归档列表和版本绑定的原文。SQLite 使用只读快照，WeKnora 需要独立归档知识库。 |
| `/api/operations`、`/api/job` | 最近整理报告的数量与覆盖状态、分页任务及同范围简报结果、最近 20 个导出文件的元数据。待核实操作仅对可写会话返回。 |

项目清单在启动时只传入选定项目配置。服务端拒绝越权范围和未声明字段。游标绑定当前进程、操作、范围和筛选条件。临时链接过期返回 401，来源或范围不匹配返回 403，参数错误返回 400。页面没有通用 RPC 转发或后端切换接口。

### 7.1 可写管理页

仅桌面可写会话或 `--console-write` 会话从 `/api/session` 获得 `csrf`。下列接口还须携带同一会话的 `X-OneMem-CSRF`。权限不足返回 403，预览过大返回 413，版本冲突、过期预览等返回 409。浏览器不能提交存储配置或文件路径。

| 路径 | 行为 |
| --- | --- |
| `/api/editor` | 核对项目、活跃 ID 和版本，读取完整标题、标签和正文，避免将截断的摘要写回。 |
| `/api/prepare` | 按操作校验参数。新建查同名及相似候选。编辑、合并绑定 1–10 条同范围同类型的原文。归档和永久删除均限单条，核对来源版本。删除不创建归档。恢复时核对归档及当前同名版本。任务、报告、备份分别使用 `queue`、`report`、`backup`。 |
| `/api/commit` | 提交范围、10 分钟有效的随机预览票据和 `confirm=true`。相似另存需 `keep_separate=true`。服务端保存原草稿，拒绝替换参数。同一有效票据不重复执行已完成的操作。 |
| `/api/download` | 仅允许按本范围最近导出清单中的文件名下载，二进制附件流。 |

SQLite 在事务内核对来源与目标。备份使用只读快照，筛选范围后重建新库、索引和归档，完成完整性检查并关闭 WAL。WeKnora 复用文件回执，确认后在回执目录下按范围暂存待核实计划，可能含草稿正文。索引延迟时保留原记录，使用 `resume` 再次预览和确认，沿用原操作编号。完成后清除暂存计划。远端备份逐条核验当前活跃原文并生成 ZIP，无法提供跨文档事务快照。

两种备份按数据源、项目摘要分目录。报告复用定期整理的输出路径，页面更新不调用 webhook。任务使用现有生成队列，执行仍由独立 worker 负责。详见[使用手册](USER_MANUAL.md#在管理页修改记忆)。

### 7.2 关系、决策时间线与历史对话

| 同源 POST 路径 | 输入与边界 |
| --- | --- |
| `/api/graph` | 精确范围、1–5 个 `root_ids`、1–3 层深度。调用 `tool_graph_retrieve`，固定使用启动配置。页面一次选一个起点，最多 12 个节点、60 条关系。复核来源后只展示可从有效起点到达的节点。 |
| `/api/timeline` | 精确范围和签名游标。活跃与归档各自翻页，服务端过滤项目和决策类型。使用会话与项目绑定的标识匹配 `Supersedes` 与原记录，页面仅为已加载且唯一匹配的前序记录提供跳转。 |
| `/api/history` | 精确项目、可选关键词和签名游标。每页最多 24 个片段，匹配标题及原始消息文本。WeKnora 使用历史库目录逐页核对，可能出现稀疏页。首页附本项目最近一次页面导入计数。 |
| `/api/history_source` | 精确项目、片段 ID、版本和偏移量。绑定历史存储，按版本续读，不回退到活跃库。 |
| `/api/import_preview` | 可写会话及 CSRF。接收项目和对话导出 JSON，不接受磁盘路径。按与 CLI 一致的规则归一化、扫描疑似凭据并统计分片，预览票据只保存目标和内容摘要等元数据。 |
| `/api/import_commit` | 可写会话及 CSRF。重新提交原导出数据、票据和 `confirm=true`，验证 10 分钟有效期、目标与内容摘要。复用已有 CLI 导入函数及幂等机制。 |

页面仅允许具体项目导入，两个导入接口的 JSON 请求体各限 16 MiB，归一化后的消息合计限 64 MiB。CLI 不受这两个页面限额影响。临时预览不落盘。确认后在生成任务目录的独立 `history/` 子目录按历史数据源和范围保存最近一次页面导入的时间和统计，不含导入正文。SQLite 使用独立数据库，WeKnora 使用独立历史知识库和文件回执。历史库配置冲突时拒绝读写。

### 7.3 接入与采集

| 接口 | 约束与结果 |
| --- | --- |
| `/api/clients` | 未锁定项目的安装可检查四种固定客户端，仅返回状态、最近通信时间和固定提示。由页面配置的 stdio 进程按数据源和客户端记录请求时间，不记录请求正文。 |
| `/api/connect_preview`、`/api/connect_commit` | 可写模式下以客户端编号生成同一安装的 stdio 参数。10 分钟票据绑定范围、路径及变更前后摘要。确认时复核文件，备份原配置并原子替换。拒绝来源不明的同名服务、多个匹配项、链接文件和无法安全解析的配置。WeKnora 引用已有环境文件，不复制 API Key。 |
| `/api/local_sessions` | 仅可写、未锁定且已选具体项目时按固定目录列出 JSONL 会话元数据。会话标识绑定当前管理页、项目、客户端和文件身份。拒绝浏览器传入磁盘路径。 |
| `/api/extract` | 只接收指定项目下的会话标识或导出数据。仅从用户文本提取，跳过疑似凭据，去重后最多返回 60 个候选。无后台写入。新建沿用预览、相似检查和提交接口。 |
| `/api/sources` | 复用项目目录及签名游标，每页返回按 Source-Agent 汇总的数量和最近更新时间。跳过无法核验的记录并标注部分结果。 |

提取和导入请求均使用会话 CSRF 校验。所选文件和请求体分别限 16 MiB，归一化上限 64 MiB。两种导入接口也接受选中的会话标识，确认时重新读取并核对内容摘要。选择后新追加了消息需要重新预览。自动提取在页面内每 30 秒重新检查，离页停止。SQLite 直接指定数据库，WeKnora 仅连接已选知识库。项目清单模式禁用本机配置和会话目录接口。

### 7.4 项目目录与选择

- `POST /api/projects` 在打开下拉框时汇总有效的活跃记忆、归档及历史片段。SQLite 只读遍历记录头。WeKnora 分页检查当前配置的知识库，读取预算为 12 秒。只返回标识、显示名、数量、移除状态和版本校验值。未读完整时标记 `partial`，暂停创建、重命名、移除和恢复。
- `POST /api/project_change` 仅可写模式且校验 CSRF。支持 `select`、`create`、`rename`、`remove`、`restore`。名称去首尾空白，按 NFKC 及大小写折叠检查重名。重命名、移除、恢复核对会话签名版本。移除要求 `confirm=true` 且数量未变。空项目删除目录项，有数据的项目可以恢复。保留原始记忆、历史、归档和任务的 `scope`。
- 本机 `MEMORY_DATA_DIR/console-projects/` 按数据库绝对路径或 WeKnora 地址及活跃库 ID 摘要分文件，采用文件锁和原子替换。保留最近 100 次不同的选择。绑定项目时拒绝目录和变更接口。只读切换仅使用标签页会话存储。

## 8. 原生安装包

发布构建从白名单复制 Python 模块、静态页面和独立运行时。启动器使用隔离模式和指定配置文件，用户数据与程序分离。Windows 使用 msvcrt 锁定生成任务文件，MCP 管道强制 UTF-8。macOS、Linux 保持 fcntl 文件锁。发版前校验包内解释器架构、资源、SHA-256、首次初始化、中文读写、worker 与升级保留。见[构建与验收清单](DESKTOP_INSTALL.md#构建及验证状态)。


Windows 图形安装使用系统原生控件，API Key 在输入框中遮挡，安装过程与 CLI 共用校验逻辑。macOS 应用首次配置时通过 NSWorkspace 打开同目录的 OneMem.command，配置完成后直接管理本地进程并打开模式选择页。Windows 和 Linux 桌面入口调用 `--desktop`。正式发布校验版本标签、六组产物和八个文件摘要，详见[签名与发布](DESKTOP_INSTALL.md#维护者发布步骤)。

官网使用浏览器提供的系统与处理器信息做本地推荐。缺少可信架构信息时保留手选。下载地址限定在本仓库的稳定版及匹配文件名，缺少 SHA256SUMS 或相关包时隐藏直链。

无 scope 的 WeKnora 普通检索遇到 500、502、503、504 时允许同库关键词重试一次。成功时返回 `search_mode=keyword` 和 `warning`，仍失败则报告错误。鉴权错误不重试，合并前的可检索性校验不使用该降级路径。SQLite 不会调用 WeKnora。

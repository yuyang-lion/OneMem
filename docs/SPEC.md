# OneMem（一忆 · 跨端 AI 长期记忆中枢） — 技术规格说明书（SPEC v2.2）

更新于 2026 年 12 月 12 日。本文记录扩展工作树的接口。首版试点公开 16 个 MCP 工具，扩展工作树公开 21 个。真实环境覆盖和发布状态见 [项目验收矩阵](PROJECT_BRIEF_SPEC.md#54-扩展能力验收)。

## 1. 系统架构（可插拔存储后端：WeKnora 直连 / SQLite 本地）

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
        M["personal-memory-mcp (v2.0.0)<br/>systemd · 127.0.0.1:3789"]
        W["WeKnora-app<br/>127.0.0.1:8080 · KB: mem"]
    end

    Local -->|"stdio 直连 WeKnora<br/>或 HTTPS Remote MCP"| M
    Remote -->|"HTTPS POST + Bearer"| F --> M
    M -->|"内网 HTTP"| W
```

### 1.1 存储后端抽象

当前服务公开 21 个 MCP 工具，通过统一后端接口访问存储，`get_backend(cfg)` 依据 `MEMORY_BACKEND` 选择实现（**未设置或为空时一律为 `weknora`**，保证既有部署零改动）：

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

- **协议版本**：`2024-11-05`
- **Server Info**：`{"name": "personal-memory-mcp", "version": "2.0.0-weknora"}`。该运行时标识沿用旧版值，验收应以 `tools/list` 和只读工具调用为准。
- **支持方法**：
  - `initialize`
  - `notifications/initialized`（HTTP 返回 `202`）
  - `ping`
  - `tools/list`
  - `tools/call`

### 3.1 HTTP 传输层规格（`--http` 模式）
| 路径 | 方法 | 鉴权 | 响应 |
| :--- | :--- | :--- | :--- |
| `/health` | `GET` | 无需鉴权 | `200 {"status":"ok","service":"personal-memory-mcp","version":"2.0.0-weknora"}` |
| `/mcp` 或 `/memory-mcp` 或 `/` | `POST` | 共享模式使用配置的 `MEMORY_MCP_TOKEN`；启用 `--project-config` 后使用项目清单中的令牌 | `200 application/json`（JSON-RPC 2.0 响应）；缺失所需令牌或令牌错误返回 `401` |

### 3.2 MCP 工具输入与返回

带项目范围的搜索、开工简报和活跃原文读取见 [项目开工简报技术 SPEC](PROJECT_BRIEF_SPEC.md)。以下保留无范围请求和既有工具的契约。

1. **`memory_get_core_profile`**
   - Input: `{}`
   - 独立定位核心画像，兼容旧版画像标题。画像最多返回 1,500 个 Unicode 字符，目录最多返回 30 条最近更新的记录。`total_memories` 为活跃记忆总数，后端未提供时为 `null`。
   - 保留 `core_profile_doc_id`、`core_profile`、`total_memories`、`memory_catalog`。用 `profile_has_more`、`profile_next_offset` 和 `profile_revision` 继续读画像，用 `catalog_has_more` 和 `catalog_next_cursor` 继续翻目录。`profile_lookup_complete: false` 表示本次有界查询未能确认画像状态。

2. **`memory_search`**
   - Input: `{query: string (required), type?: enum, top_k?: int (default 5)}`
   - Behavior: 调用后端 `search()`（WeKnora：`GET /api/v1/knowledge-bases/{kb_id}/hybrid-search`；SQLite：FTS5 / `LIKE`），按 `type` 对应前缀过滤后截取 Top-K。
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
- `--reminder-dir` 指定最新 JSON 报告的目录，默认 `~/.config/memory-mcp/reviews`。同一目录按项目范围保留一个 `review-<范围摘要>.json`，以原子替换发布，文件仅当前用户可读写。不同安装若扫描同名范围，应各用独立的 `--reminder-dir`，否则后一轮会替换前一轮文件。报告包含候选、引用元数据及扫描情况。扫描只读取记忆，归档和合并沿用手动确认。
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

---

## 4. 底层存储依赖

### 4.1 WeKnora REST API（`MEMORY_BACKEND=weknora`）

| 操作 | Endpoint | 说明 |
| :--- | :--- | :--- |
| 列举文档 | `GET /api/v1/knowledge-bases/{kb_id}/knowledge?page=1&page_size=100` | Header: `X-API-Key` |
| 读取切片 | `GET /api/v1/chunks/{doc_id}?page=1&page_size=50` | 用于重建 `[L0-Profile]` 全文与灾备导出 |
| 混合检索 | `GET /api/v1/knowledge-bases/{kb_id}/hybrid-search?query_text=...&match_count=...` | Vector + BM25 混合召回 |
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

### 5.2 环境变量配置（优先级：OS Env > `--env-file` > `./.env` > `~/.config/memory-mcp/.env`）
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
| `MEMORY_ARCHIVE_STATE_PATH` | 否 | `~/.config/memory-mcp/archive-operations.db` | WeKnora 的预览与操作记录库，Docker 默认 `/app/data/archive-operations.db`。跨客户端确认和重试应进入同一个服务 |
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

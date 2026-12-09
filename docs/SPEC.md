# OneMem（一忆 · 跨端 AI 长期记忆中枢） — 技术规格说明书（SPEC v2.1）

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
    M -->|"内网 HTTP (<2ms)"| W
```

### 1.1 存储后端抽象

五个 MCP 工具均通过统一后端接口访问存储，`get_backend(cfg)` 依据 `MEMORY_BACKEND` 选择实现（**未设置或为空时一律为 `weknora`**，保证既有部署零改动）：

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
| `profile` | `[L0-Profile]` | 固定单文档 `[L0-Profile] 个人核心画像` | 写入时先建新文档，成功后删除旧 `[L0-Profile]`（先写后删） |
| `preference` / `habit` | `[L1-Pref]` | `[L1-Pref] <领域主题>` | 同名精确匹配覆盖 |
| `decision` | `[L2-ADR]` | `[L2-ADR] YYYY-MM-DD <决策主题>` | 推翻时调用 `memory_supersede` |
| `project` | `[L3-Project]` | `[L3-Project] <项目名>` | 按项目聚合持续更新 |
| `playbook` | `[L4-SOP]` | `[L4-SOP] <排障/方法论主题>` | 同名精确匹配迭代升级 |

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
| **Gate 3：分层前缀与冲突路由** | 规范化 `L0–L4` 前缀并检测同名或语义冲突 | 同名/新增走 `memory_upsert` 写入存储后端 | 推翻旧结论时先 `memory_list` 定位旧 `doc_id`，再走 `memory_supersede` 先写新、后删旧 |

---

## 3. MCP 协议规范（JSON-RPC 2.0）

- **协议版本**：`2024-11-05`
- **Server Info**：`{"name": "personal-memory-mcp", "version": "2.0.0-weknora"}`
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
| `/mcp` 或 `/memory-mcp` 或 `/` | `POST` | `Authorization: Bearer <MEMORY_MCP_TOKEN>`（若配置） | `200 application/json`（JSON-RPC 2.0 响应）；无/错 Token 返回 `401` |

### 3.2 MCP 工具输入与返回

1. **`memory_get_core_profile`**
   - Input: `{}`
   - 独立定位核心画像，兼容旧版画像标题。画像最多返回 1,500 个 Unicode 字符，目录最多返回 30 条最近更新的记录。`total_memories` 为活跃记忆总数，后端未提供时为 `null`。
   - 保留 `core_profile_doc_id`、`core_profile`、`total_memories`、`memory_catalog`。用 `profile_has_more`、`profile_next_offset` 和 `profile_revision` 继续读画像，用 `catalog_has_more` 和 `catalog_next_cursor` 继续翻目录。`profile_lookup_complete: false` 表示本次有界查询未能确认画像状态。

2. **`memory_search`**
   - Input: `{query: string (required), type?: enum, top_k?: int (default 5)}`
   - Behavior: 调用后端 `search()`（WeKnora：`GET /api/v1/knowledge-bases/{kb_id}/hybrid-search`；SQLite：FTS5 / `LIKE`），按 `type` 对应前缀过滤后截取 Top-K。
   - Output: `{query, type_filter, results: [{doc_id, title, score, content}]}`

3. **`memory_upsert`**
   - Input: `{type: enum (required), title: string (required), content: string (required), scope?: string, tags?: string[], source_agent?: string}`
   - Behavior: 敏感凭据正则校验 → 标题规范化 → 定位同名旧文档 → **`create_doc` 写入新文档** → 成功后才 `delete_doc` 旧文档（先写后删）。写入失败直接返回 `error` 且不删旧文档；写入成功但删旧失败时返回 `warning`。
   - Output: `{action: "created"|"updated", doc_id, replaced_doc_id, title, warning?}`

4. **`memory_supersede`**
   - Input: `{old_doc_id: string (required), type: enum (required), title: string (required), content: string (required), reason?: string, scope?: string, tags?: string[], source_agent?: string}`
   - Behavior: 凭据校验 → **先 `create_doc` 写入**带 `Supersedes: <old_doc_id>` 说明的新文档 → 成功后再 `delete_doc(old_doc_id)`。写入失败返回 `error`（附 `old doc kept`），旧文档保留。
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
   - 按 `archive_id` 读取原文。恢复输入 `{archive_id: string, current_doc_id?: string, request_id?: string}`，成功返回原记录 ID、归档 ID 和恢复后的活跃 ID。
   - 恢复时，同名活跃记录或同类核心画像触发 `needs_review`。明确选中匹配的 `current_doc_id` 后，可将其归档并替换。保留归档原文，复用原请求参数可读取或重试此前的恢复操作。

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
| `WEKNORA_BASE_URL` | `weknora` 时必填 | - | 云端同机填 `http://127.0.0.1:8080`，Docker 同机填 `http://host.docker.internal:8080`，远程填 `https://<host>` |
| `WEKNORA_API_KEY` | `weknora` 时必填 | - | WeKnora 工作空间 API Key（`X-API-Key`） |
| `WEKNORA_KB_ID` | `weknora` 时必填 | - | 目标记忆知识库 UUID（如 `mem`） |
| `WEKNORA_VERIFY_SSL` | 否 | `true` | 是否校验 WeKnora 上游 TLS 证书（自签名证书可设 `false`） |
| `MEMORY_MCP_HOST` | 否 | `127.0.0.1` | HTTP 监听地址（Docker 内自动设为 `0.0.0.0`） |
| `MEMORY_MCP_PORT` | 否 | `3789` | HTTP 监听端口 |
| `MEMORY_MCP_TOKEN` | 建议 | 空 | Bearer 鉴权令牌（恒定时间校验）；公网暴露时必须配置 |
| `MCP_DOMAIN` | 否 | `localhost` | 启用 `docker compose --profile caddy` 时的公网 HTTPS 域名 |
| `BACKUP_DIR` | 否 | `./backups` | 只读灾备导出目录 |

### 5.3 可靠性规格
- **先写后删**：`memory_upsert` / `memory_supersede` 先写入新文档，成功后才删除旧文档；写入失败不删旧文档，避免网络抖动、超时或上游 5xx 造成记忆丢失。
- **优雅退出**：HTTP 模式 `SIGTERM` 处理函数在独立线程调用 `srv.shutdown()`（直接在主线程调用会与 `serve_forever()` 死锁），并设置 `daemon_threads`，`systemctl restart` 约 0.2 秒完成。

---

## 6. CLI 命令与一键部署规格

| 命令 / 清单 | 用途 |
| :--- | :--- |
| `python3 src/server.py` | 默认本地 `stdio` 模式 |
| `python3 src/server.py --http [--host ...] [--port ...]` | `Streamable HTTP` 服务端模式（支持 `SIGTERM` 优雅退出） |
| `python3 src/server.py --check` | 校验配置并实测后端：WeKnora 检查 API 连通性；SQLite 检查数据库可打开并显示检索模式（FTS5 trigram / LIKE 回退）与记忆条数 |
| `python3 src/server.py --generate-token` | 生成高强度随机 `mmcp_` 前缀 Bearer Token |
| `./install.sh [--backend sqlite\|weknora] [--mode docker\|systemd\|local] [--caddy]` | 交互式/参数化一键部署脚本；缺省 `--backend` 时先弹出后端选择菜单（默认 SQLite），选 SQLite 不再询问任何 `WEKNORA_*` |
| `docs/install-wizard.html` | 网页安装向导（五语言）：选后端与部署方式，生成 `bash <(curl ...) --backend ... --mode ...` 命令、`.env` 预览与客户端配置 |
| `docker-compose.yml` + `deploy/Dockerfile` | 非 root 容器 + 内置 `/health` HEALTHCHECK + 可选 Caddy 自动 HTTPS；命名卷 `memory_data` 持久化 SQLite 数据库 |
| `render.yaml` / `railway.json` | 云平台一键托管部署清单 |

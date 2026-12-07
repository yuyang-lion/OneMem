# 跨多端 AI 长期记忆系统 — 技术规格说明书（SPEC v2.0）

## 1. 系统架构（方案 B：纯 WeKnora 直连）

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

---

## 2. 数据模型与命名规范

### 2.1 标题前缀路由表
服务端通过 `format_title(type, raw_title)` 自动规范化标题，在单知识库中实现严格分层：

| `type` 枚举值 | 自动前缀 | 命名规则 | 覆盖/演进策略 |
| :--- | :--- | :--- | :--- |
| `profile` | `[L0-Profile]` | 固定单文档 `[L0-Profile] 个人核心画像` | 写入时自动删除旧 `[L0-Profile]` 后重建 |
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
| **Gate 3：分层前缀与冲突路由** | 规范化 `L0–L4` 前缀并检测同名或语义冲突 | 同名/新增走 `memory_upsert` 写入 WeKnora `mem` | 推翻旧结论时先 `memory_list` 定位旧 `doc_id`，再走 `memory_supersede` 删旧建新 |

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

### 3.2 五大 Tool Input/Output Schema

1. **`memory_get_core_profile`**
   - Input: `{}`
   - Behavior: 分页拉取知识库文档列表 → 定位 `[L0-Profile]` → 调用 `/api/v1/chunks/{doc_id}` 去重拼接全文。
   - Output: `{core_profile_doc_id, core_profile, total_memories, memory_catalog[]}`

2. **`memory_search`**
   - Input: `{query: string (required), type?: enum, top_k?: int (default 5)}`
   - Behavior: 调用 WeKnora `GET /api/v1/knowledge-bases/{kb_id}/hybrid-search`，按 `type` 对应前缀过滤后截取 Top-K。
   - Output: `{query, type_filter, results: [{doc_id, title, score, content}]}`

3. **`memory_upsert`**
   - Input: `{type: enum (required), title: string (required), content: string (required), scope?: string, tags?: string[], source_agent?: string}`
   - Behavior: 敏感凭据正则校验 → 标题规范化 → 检查同名旧文档并 `DELETE` → `POST /api/v1/knowledge-bases/{kb_id}/knowledge/manual`。
   - Output: `{action: "created"|"updated", doc_id, replaced_doc_id, title}`

4. **`memory_supersede`**
   - Input: `{old_doc_id: string (required), type: enum (required), title: string (required), content: string (required), reason?: string, scope?: string, tags?: string[], source_agent?: string}`
   - Behavior: 凭据校验 → `DELETE /api/v1/knowledge/{old_doc_id}` → `POST` 写入带 `Supersedes: <old_doc_id>` 说明的新文档。
   - Output: `{action: "superseded", deleted_old_doc_id, delete_status, new_doc_id, title}`

5. **`memory_list`**
   - Input: `{prefix?: string}`
   - Behavior: 列出知识库全部文档，支持按前缀过滤（如 `[L2-ADR]`）。
   - Output: `{total, memories: [{doc_id, title, parse_status, updated_at}]}`

---

## 4. 底层 WeKnora REST API 依赖

| 操作 | Endpoint | 说明 |
| :--- | :--- | :--- |
| 列举文档 | `GET /api/v1/knowledge-bases/{kb_id}/knowledge?page=1&page_size=100` | Header: `X-API-Key` |
| 读取切片 | `GET /api/v1/chunks/{doc_id}?page=1&page_size=50` | 用于重建 `[L0-Profile]` 全文与灾备导出 |
| 混合检索 | `GET /api/v1/knowledge-bases/{kb_id}/hybrid-search?query_text=...&match_count=...` | Vector + BM25 混合召回 |
| 手动写入 | `POST /api/v1/knowledge-bases/{kb_id}/knowledge/manual` | Body: `{title, content, status: "publish"}` |
| 删除文档 | `DELETE /api/v1/knowledge/{doc_id}` | 同步清除关联切片与向量 |

---

## 5. 安全与可靠性规格

### 5.1 写前敏感凭据拦截（`SECRET_PATTERNS`）
`memory_upsert` 与 `memory_supersede` 在写入前强制扫描标题和正文，命中以下任一模式即拒绝并返回错误：
- `sk-[A-Za-z0-9_-]{16,}`（API Keys）
- `ghp_[A-Za-z0-9]{20,}` / `gho_[A-Za-z0-9]{20,}`（GitHub PAT / OAuth Token）
- `AIza[0-9A-Za-z-_]{25,}`（Google API Keys）
- `AKIA[0-9A-Z]{16}`（AWS Access Key ID）
- `-----BEGIN [A-Z ]*PRIVATE KEY-----`（私钥块）
- `(password|passwd|secret_key|access_token)\s*[:=]\s*...`（明文密码/令牌赋值）

### 5.2 环境变量配置（优先级：OS Env > `--env-file` > `./.env` > `~/.config/memory-mcp/.env`）
| 变量名 | 必填 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `WEKNORA_BASE_URL` | 是 | - | 云端同机填 `http://127.0.0.1:8080`，Docker 同机填 `http://host.docker.internal:8080`，远程填 `https://<host>` |
| `WEKNORA_API_KEY` | 是 | - | WeKnora 工作空间 API Key（`X-API-Key`） |
| `WEKNORA_KB_ID` | 是 | - | 目标记忆知识库 UUID（如 `mem`） |
| `WEKNORA_VERIFY_SSL` | 否 | `true` | 是否校验 WeKnora 上游 TLS 证书（自签名证书可设 `false`） |
| `MEMORY_MCP_HOST` | 否 | `127.0.0.1` | HTTP 监听地址（Docker 内自动设为 `0.0.0.0`） |
| `MEMORY_MCP_PORT` | 否 | `3789` | HTTP 监听端口 |
| `MEMORY_MCP_TOKEN` | 建议 | 空 | Bearer 鉴权令牌（恒定时间校验）；公网暴露时必须配置 |
| `MCP_DOMAIN` | 否 | `localhost` | 启用 `docker compose --profile caddy` 时的公网 HTTPS 域名 |
| `BACKUP_DIR` | 否 | `./backups` | 只读灾备导出目录 |

---

## 6. CLI 命令与一键部署规格

| 命令 / 清单 | 用途 |
| :--- | :--- |
| `python3 src/server.py` | 默认本地 `stdio` 模式 |
| `python3 src/server.py --http [--host ...] [--port ...]` | `Streamable HTTP` 服务端模式（支持 `SIGTERM` 优雅退出） |
| `python3 src/server.py --check` | 校验 `.env` 必填项并实测 WeKnora API 连通性 |
| `python3 src/server.py --generate-token` | 生成高强度随机 `mmcp_` 前缀 Bearer Token |
| `./install.sh [--mode docker\|systemd\|local] [--caddy]` | 交互式/参数化一键部署脚本 |
| `docker-compose.yml` + `deploy/Dockerfile` | 非 root 容器 + 内置 `/health` HEALTHCHECK + 可选 Caddy 自动 HTTPS |
| `render.yaml` / `railway.json` | 云平台一键托管部署清单 |

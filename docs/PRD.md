# OneMem（一忆 · 跨端 AI 长期记忆中枢） — 产品需求文档（PRD v1.1）

## 1. 背景与痛点

当前用户在日常工作与研发中同时使用 **8 个 AI 端**（`Antigravity`、`OpenCode`、`WorkBuddy`、`Paseo（Codex / Claude Code）`、`Gemini macOS App`、`Muse AI`、`DeepSeek Harness (dsh)`、`ChatGPT Web / iOS`），存在四大核心痛点：

1. **记忆孤岛**：各端对话记录和局部记忆互不相通，每次切工具或开新项目都要重新交代偏好、环境与历史决策。
2. **记忆腐烂与重复**：直接用通用知识库 CRUD 工具写入时，AI 容易反复写入重复碎片，或新旧矛盾偏好同时被召回。
3. **本机强依赖**：基于本地文件（如 Obsidian + Google Drive）的同步方案依赖 Mac 持续开机，手机端与远程主机无法 7×24 小时直连。
4. **隐私与凭据风险**：全自动归档场景下，若缺少写前安全门控，存在将 API Key、密码、Token 误写入云端知识库的风险。

---

## 2. 产品目标与核心原则

| 目标维度 | 核心指标 / 原则 |
| :--- | :--- |
| **单一真相源（SSOT）** | 单一存储后端同时承担存储源与检索引擎，零双端同步漂移。**进阶默认**：云端 **WeKnora (`mem`)**（Vector + BM25 混合语义检索）；**零部署选项**：本地 **SQLite** 单文件（FTS5 关键词 / 中文子串检索）。 |
| **全端无感共享** | 8 个 AI 端通过统一的 5 工具 MCP 协议共享同一份记忆，任意一端写入后其余 7 端秒级可查。 |
| **7×24 小时跨设备可用** | MCP 网关部署在云主机（`systemd` 常驻 + Tailscale Funnel HTTPS），Mac 彻底关机时手机端/ChatGPT 照常读写。 |
| **防写烂与安全门控** | 全自动归档内置**敏感凭据拦截 + 标准化分层前缀 + 同名查重删旧建新 + 冲突淘汰（Supersede）**。 |
| **数据主权兜底** | 提供单向只读 Markdown 导出脚本，随时可完整备份到本地或 Git，无供应商锁定。 |

---

## 3. 目标用户与核心场景

### 场景 1：新会话自动加载核心画像（读）
- **触发**：用户在任意端发起涉及个人偏好、本机环境或历史项目的对话。
- **行为**：AI 自动调用 `memory_get_core_profile` 读取 `[L0-Profile] 个人核心画像`，按需调用 `memory_search` 进行混合语义检索。
- **价值**：无需重复自我介绍，无需手动打 `/` 斜杠命令。

### 场景 2：高价值知识全自动沉淀（写）
- **触发**：对话中出现明确的新偏好/习惯、架构决策（ADR）、可复用排障 SOP、跨项目经验，或用户口头说“记住这个”。
- **行为**：AI 自动调用 `memory_upsert` → 经过安全脱敏与同名查重 → **先写入新文档、成功后再删除旧文档**（先写后删，写入失败不丢旧记忆）→ 在回复末尾用一句话提示归档标题。
- **价值**：零打断、持续积累、长期不产生重复垃圾切片。

### 场景 3：偏好变更与旧决策淘汰（改）
- **触发**：用户推翻旧技术选型或更改长期偏好（例如从双端同步切换为纯 WeKnora）。
- **行为**：AI 先通过 `memory_list` / `memory_search` 定位旧 `doc_id`，再调用 `memory_supersede` 删除旧文档并写入带演进说明的新文档。
- **价值**：彻底消除新旧矛盾记忆同时被召回的问题。

### 场景 4：脱离 Mac 的手机端 / 云端随时访问
- **触发**：Mac 关机或外出时，用户在 iPhone / Web 端使用 ChatGPT 或其他支持 Remote MCP 的客户端。
- **行为**：客户端通过公网 HTTPS（正式 Let's Encrypt 证书 + Bearer Token 鉴权）直连云端 Memory MCP，内网回环读写同机 WeKnora。

### 场景 5：AI 记忆文档判定与三道门控路由（防污染与防泄密）

![AI 记忆文档判定与路由动态架构图](./assets/memory-decision-flow.svg)

> 交互式动态演示：[docs/memory-decision-flow.html](./memory-decision-flow.html)

为保证 `mem` 长期保持高信噪比且零敏感信息泄露，AI 在归档前严格遵循三道判定门控：

| 判定场景 | 判定结果 | 执行路径 |
| :--- | :--- | :--- |
| **长期偏好 / 决策 / 排障 SOP / 口头“记住”** | 通过三道门控 | 自动分配 `L0–L4` 前缀，调用 `memory_upsert` 先写后删写入存储后端（WeKnora `mem` 或 SQLite） |
| **整份 PRD / SPEC / 手册 / 源码 / 一次性流水账** | 门控②分流（防记忆污染） | 留在 GitHub 仓库或独立项目文档库，仅按需提炼精炼 `[L3-Project]` 摘要写入 `mem` |
| **推翻旧偏好或旧技术选型** | 门控③冲突淘汰 | 先 `memory_list` 查出旧 `doc_id`，再调用 `memory_supersede` 删除旧切片并写入新版 |
| **包含 `sk-*` / `ghp_*` / 私钥 / 明文密码** | 门控①硬拦截 | 服务端正则直接返回 `Refused` 拒绝写入，要求脱敏后重试 |

---

## 4. 功能需求清单

| 模块 | 功能点 | 优先级 | 状态 |
| :--- | :--- | :--- | :--- |
| **F1 记忆分层模型** | 5 层标准前缀：`[L0-Profile]`、`[L1-Pref]`、`[L2-ADR]`、`[L3-Project]`、`[L4-SOP]` | P0 | 已实现 |
| **F2 核心 MCP 工具集** | `memory_get_core_profile`、`memory_search`、`memory_upsert`、`memory_supersede`、`memory_list` | P0 | 已实现 |
| **F3 写前安全门控** | 正则扫描拦截 `sk-*`、`sk_live_*`/`rk_live_*`、`ghp_*`/`github_pat_*`、`AIza*`、`AKIA*`、`xox*-`、`mmcp_`、JWT（`eyJ...`）、带凭据 DB URI（`postgres://` 等）、`PRIVATE KEY`、`password=`/`api_key=` 等明文凭据 | P0 | 已实现 |
| **F4 自动查重与演进** | 精确标题匹配；**先写后删**（先写入新文档成功再删旧，写入失败保留旧记忆）；`supersede` 同样先写后删，彻底移除旧文档防止冲突召回 | P0 | 已实现 |
| **F5 双协议传输** | 本地 `stdio`（供本地 CLI/IDE）+ `Streamable HTTP`（供云端与远程客户端） | P0 | 已实现 |
| **F6 云端 7×24 部署** | Linux `systemd` 常驻 + Tailscale Funnel / Caddy HTTPS + Bearer Token 鉴权 | P0 | 已实现 |
| **F7 单向只读灾备** | 一键导出 WeKnora `mem` 全部文档为本地 Markdown 文件 | P1 | 已实现 |
| **F8 一键部署与诊断** | 交互式 `install.sh`（先选存储后端，再选 Docker/systemd/local）、Docker + Caddy 自动 HTTPS、Render/Railway 清单、`--check` 连通性诊断（WeKnora 与 SQLite 均支持） | P0 | 已实现 |
| **F11 可插拔存储后端** | 统一 `StorageBackend` 接口，`MEMORY_BACKEND=weknora\|sqlite` 切换；缺省为 `weknora`（既有部署零改动）。`SQLiteBackend`：单文件、WAL、FTS5 trigram + `LIKE` 回退，零外部依赖 | P0 | 已实现 |
| **F12 安装选择向导** | `install.sh` 后端选择菜单（默认 SQLite）与网页向导 `docs/install-wizard.html`（五语言，生成安装命令 / `.env` 预览 / 客户端配置）；两套动态架构图均支持五语言切换 | P1 | 已实现 |
| **F9 语义查重增强** | `memory_upsert` 结合 `hybrid-search` 相似度阈值提示合并（而非仅标题精确匹配） | P2 | 规划中 |
| **F10 归档历史库** | `memory_supersede` 删除前可选将旧文档转存至只读 `mem-archive` 库留痕 | P2 | 规划中 |

---

## 5. 非功能性需求

- **零外部依赖**：核心服务端严格使用 Python 3.9+ 标准库，便于在 macOS、Linux、Docker 中零依赖一键运行。
- **高可用与容错**：对 WeKnora API 调用内置 3 次指数退避重试，容忍短暂网络/TLS 抖动；云端 `systemd` 配置 `Restart=always`。
- **安全边界**：公网 HTTP 端点强制恒定时间（`hmac.compare_digest`）Bearer Token 鉴权（未携带或错误返回 `HTTP 401`）；默认开启上游 TLS 证书校验（`WEKNORA_VERIFY_SSL=true`）；凭据严格隔离在 `.env`（权限 `600`），绝不提交 Git 仓库。
- **开箱即用与质量保障**：提供零外部依赖的 `unittest` 自动化测试套件与 GitHub Actions CI（覆盖 Python 3.9–3.12 与 Docker 构建），面向开源社区可直接一键部署。
- **低延迟**：云端同机部署时 MCP 与 WeKnora 走 `127.0.0.1:8080` 内网回环，单次检索延迟 < 200ms。
- **写入原子性**：写操作遵循“先写新、成功后再删旧”，网络抖动或上游 5xx 不会导致旧记忆丢失；新文档已写入但删旧失败时返回 `warning` 提示可能存在重复。
- **可扩展容量**：WeKnora 列表枚举支持动态翻页（上限 1000 页 / 10 万条），突破早期的 1000 条截断限制。
- **优雅退出**：HTTP 模式收到 `SIGTERM` 后在独立线程执行 `shutdown()`，避免主线程死锁，`systemctl restart` 可秒级完成。

---

## 6. 存储后端选型

| 维度 | SQLite（零部署） | WeKnora（进阶） |
| :--- | :--- | :--- |
| 目标用户 | 新用户、单机用户、想 1 分钟体验的开发者 | 已有或愿意部署 WeKnora 的进阶用户 |
| 上手成本 | `./install.sh` 回车即用，无需任何外部服务 | 需自备 WeKnora，并提供 `BASE_URL` / `API_KEY` / `KB_ID` |
| 检索能力 | FTS5 trigram 关键词 / 中文子串检索，不支持语义向量 | Vector + BM25 混合语义检索 |
| 多设备共享 | 默认单机；跨设备需把 HTTP 服务部署到一台服务器供各端远程连接 | 所有端连接同一 WeKnora 与同一 MCP 服务即共用一份记忆 |
| 注意事项 | 不要用 iCloud / Dropbox 同步 `memory.db`（易损坏或冲突） | 依赖上游 WeKnora 可用性 |

- **兼容性承诺**：`MEMORY_BACKEND` 未设置时一律按 `weknora` 处理，既有部署无需修改 `.env`。
- **规划**：`sqlite → weknora` 迁移命令（后续版本）。

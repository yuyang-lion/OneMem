# OneMem（一忆 · 跨端 AI 长期记忆中枢） — 产品使用手册（User Manual v2.3）

> 适用项目：**OneMem (Cross-Client AI Long-Term Memory MCP)**（`personal-memory-mcp` v1.1.0）
> 开源仓库：`https://github.com/yuyang-lion/OneMem`
> 在线安装向导：`https://yuyang-lion.github.io/OneMem/install-wizard.html`

更新于 2026 年 12 月 18 日。想验证新设备配对、只分享一条偏好和撤销效果，可直接看[第 6 节复测步骤](#复测新设备只读接入)。

图关系检索、项目专属权限、历史对话导入和后台生成的配置见 [项目功能指南](PROJECT_FEATURES.md)。扩展能力的实际验证状态见 [项目验收矩阵](PROJECT_BRIEF_SPEC.md#54-扩展能力验收)。

---

## 1. 产品简介

**OneMem (Cross-Client AI Long-Term Memory MCP)** 是一款**零外部依赖**（纯 Python 3.9+ 标准库）的跨多端 AI 长期记忆 MCP 网关服务。支持 **WeKnora**（混合语义检索，进阶）或本地 **SQLite**（零部署、1 分钟上手，新用户推荐）两种安装方案，每次安装只选一种。通过标准的 Model Context Protocol（JSON-RPC 2.0）为你的所有 AI 工具提供统一的长期记忆读写能力：

- **本地客户端（Windows / macOS / Linux）**：Antigravity、OpenCode、Cursor、WorkBuddy、Paseo（Codex / Claude Code）、Claude Desktop、Gemini App、Muse AI、DeepSeek Harness (dsh)
- **手机 / 远程端（7×24 在线）**：ChatGPT Web / Desktop / iOS 及任意支持 Remote Streamable HTTP MCP 的客户端

---

## 2. 系统架构与动态记忆流转全景

![Memory Flow Interactive 架构全景图](./assets/architecture-flow.svg)

> **交互式动态架构图**：在浏览器中直接打开本仓库的 [docs/memory-flow-interactive.html](./memory-flow-interactive.html)（或访问 GitHub Pages 链接），可点击 4 大场景标签及「下一步 / ▶ 演示」实时查看每一步的数据流向与工具调用。

### 2.1 核心组件拓扑

| 组件模块 | 部署位置 | 核心职责 |
| :--- | :--- | :--- |
| **本地客户端** | Windows、Mac、Linux | 通过 `stdio` 或远程 HTTPS API 调用 MCP 工具，在对话中无感读写记忆 |
| **手机 / ChatGPT 端** | iOS / Web / 任意远程设备 | 通过 `HTTPS + Bearer Token` 直连云端网关，Mac 彻底关机时照常读写 |
| **Tailscale Funnel / Caddy** | 云主机公网入口（443） | 自动签发正式 Let's Encrypt HTTPS 证书并将 `/memory-mcp` 或 `/mcp` 反代至本机 `:3789` |
| **Memory MCP v2.0** | 云主机 Docker / systemd（`:3789`）或本地 `stdio` | 写前敏感凭据拦截、按类型和范围查重、确认式合并、归档与恢复 |
| **存储后端（二选一）** | `MEMORY_BACKEND=weknora`（缺省）或 `sqlite` | **WeKnora**：`127.0.0.1:8080` 内网直连 + Vector/BM25 混合语义检索；**SQLite**：本地单文件 + WAL + FTS5 trigram / `LIKE` 回退 |

### 2.2 动态架构图四大核心场景详解

#### 场景 1：自动读取（新会话无缝加载背景）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 新会话触发自动读取 | 在 Antigravity / OpenCode / WorkBuddy / Cursor 提问涉及个人偏好或历史项目时，全局规则自动触发记忆读取，无需手动输入 `/` 命令。 | `memory_get_core_profile()` |
| **步骤 2/3** | 内网低延迟检索 WeKnora | Memory MCP v2.0 通过 `127.0.0.1:8080` 内网回环读取核心画像前 1,500 字和最多 30 条近期目录，并按需发起 Vector + BM25 混合语义检索。 | `memory_search(query, type?, top_k=5)` |
| **步骤 3/3** | 上下文注入完成 | WeKnora 按需继续返回画像片段与相关历史记录，AI 立即掌握你的技术栈、沟通习惯与历史决策。 | `{ core_profile, total_memories, results[] }` |

#### 场景 2：自动写入查重（防写烂与凭据拦截）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 识别高价值信息触发沉淀 | 对话中出现新的长期偏好、架构决策（ADR）、排障 SOP 或你口头说「记住这个」时，AI 自动调用写入工具。 | `memory_upsert(type, title, content)` |
| **步骤 2/3** | 写前校验与查重 | OneMem 拦截可识别的敏感凭据，在同类型、同范围内查找候选。 | `memory_upsert` |
| **步骤 3/3** | 审阅后合并或更新 | 若返回 `needs_review`，先核对差异。确认后保存原文，等新稿可用再移出旧记录。 | `memory_merge_preview` / `memory_merge_commit` |

#### 场景 3：冲突淘汰（偏好变更与旧决策下线）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 定位过时的旧文档 `doc_id` | 当你决定切换技术栈或推翻旧方案时，AI 先调用 `memory_list` 或 `memory_search` 精准找到需要淘汰的旧文档 ID。 | `memory_list(prefix="[L2-ADR]")` |
| **步骤 2/3** | 写入新版后移出旧记录 | 在相同已知类型和范围内，明确替换不同标题时写入带 `Supersedes` 的新记录，再移出旧记录。同名变更需要先预览与确认。 | `memory_supersede(old_doc_id, title, content, reason)` |
| **步骤 3/3** | 写入带演进说明的新版 | 新文档自动记录 `Supersedes: <old_doc_id>` 与替代原因。使用返回的 `delete_status` 核对旧记录是否已移出。 | `{ action: "superseded", deleted_old_doc_id, new_doc_id }` |

#### 场景 4：Mac 关机手机用（7×24 云端远程直连）

| 步骤 | 阶段名称 | 详细流转说明 | 核心调用 / 返回 |
| :--- | :--- | :--- | :--- |
| **步骤 1/3** | 手机 / ChatGPT 发起请求 | 外出或 Mac 彻底关机时，在 iPhone / ChatGPT Web / 任意支持 Remote MCP 的客户端携带 `Authorization: Bearer <token>` 请求公网端点。 | `POST https://<your-host>/memory-mcp` |
| **步骤 2/3** | HTTPS 证书终结 + Token 鉴权 | Tailscale Funnel（443）或 Caddy 自动签发 Let's Encrypt 正式证书并反代至本机 `:3789`；MCP 网关执行 `hmac.compare_digest` 恒定时间校验，非法请求直接返回 `HTTP 401`。 | `TLS 443 -> 127.0.0.1:3789 (401 on invalid)` |
| **步骤 3/3** | 云端同机内网读写 WeKnora | Docker / systemd 常驻的 Memory MCP 直接通过 `127.0.0.1:8080` 内网读写同机 WeKnora。手机端写入的记忆在索引可用后能从电脑端检索。 | `127.0.0.1:8080 -> 200 OK JSON-RPC 2.0` |

### 2.3 AI 记忆文档判定与路由动态架构图（什么存、什么不存）

![AI 记忆文档判定与路由动态架构图](./assets/memory-decision-flow.svg)

> **交互式动态判定演示**：在浏览器打开 [docs/memory-decision-flow.html](./memory-decision-flow.html)（支持中/英/韩/俄/日五语言切换），可点击「长期偏好」「整份 PRD/手册」「推翻旧决策」「含敏感凭据」4 个真实场景逐步演示 AI 的三道判定门控：

1. **① 敏感凭据门控（硬拦截）**：命中 `sk-*`、`sk_live_*`、`ghp_*`、`AIza*`、`AKIA*`、`xox*-`、`mmcp_`、JWT、带凭据 DB URI、私钥或明文密码/API Key 时，服务端直接返回 `Refused`，命中的内容不会写入存储后端。
2. **② 长期价值与信噪比判断（防记忆污染）**：整份 PRD / SPEC / 使用手册 / 源码 / 一次性流水账不整篇写入 `mem`（留在 GitHub 仓库或独立项目库），仅在需要跨端记忆时提炼 200 字左右 `[L3-Project]` 浓缩卡片。
3. **③ L0–L4 分层与冲突路由**。新增使用 `memory_upsert`，收到待审阅差异时等用户确认。明确推翻不同标题的历史决策时，先用 `memory_list` 找到同范围的旧记录，再用 `memory_supersede`。

---

## 3. 五层记忆模型说明

SQLite 和 WeKnora 都通过以下标题前缀区分记忆层级。

| 层级前缀 | 对应 `type` | 适用内容 | 更新策略 |
| :--- | :--- | :--- | :--- |
| `[L0-Profile]` | `profile` | 个人核心画像（身份、常用技术栈、本机环境、长期原则） | 固定单文档 `[L0-Profile] 个人核心画像`，同名变更须确认 |
| `[L1-Pref]` | `preference` / `habit` | 沟通偏好、代码风格、工作习惯、AI 协作规范 | 同类型同范围的同名变更需要确认 |
| `[L2-ADR]` | `decision` | 关键架构决策记录（自动附加 `YYYY-MM-DD` 日期） | 推翻旧决策时调用 `memory_supersede` 淘汰旧版 |
| `[L3-Project]` | `project` | 跨会话项目上下文、关键架构总结、里程碑复盘 | 按项目名聚合，持续迭代更新 |
| `[L4-SOP]` | `playbook` | 可复用的排障手册、部署踩坑记录、标准操作流程 | 同范围的同名变更需要确认 |

---

## 4. 准备工作（选择存储后端）

- **方案 1：SQLite 零部署（推荐新用户，1 分钟上手）**：**无需任何准备工作**，安装脚本会自动创建 `memory.db`（FTS5 trigram + `LIKE` 回退）。注意：**不要用 iCloud / Dropbox 同步 `memory.db`**；如需跨设备共享，请通过 Docker / systemd 部署到一台服务器上，各端远程连接。
- **方案 2：WeKnora 知识库（进阶，混合语义检索）**：需自备 WeKnora 服务并准备以下 3 项参数：
  1. **`WEKNORA_BASE_URL`**：WeKnora API 地址（同机裸机 `http://127.0.0.1:8080`，Docker 同机 `http://host.docker.internal:8080`，远程 `https://your-weknora-host`）。
  2. **`WEKNORA_API_KEY`**：WeKnora 控制台工作空间设置中获取的 API Key（用于 `X-API-Key` 请求头）。
  3. **`WEKNORA_KB_ID`**：在 WeKnora 中新建专用于记忆的知识库（推荐名称 `mem`），复制其 UUID。

---

## 5. 一键部署指南

Windows、macOS 和 Linux 用户可查阅[桌面预览包安装与升级指南](DESKTOP_INSTALL.md)。这些包随附运行时，首次配置时只启用一种方案。已有客户端设置或数据时，请先阅读升级说明。Windows 可双击安装向导，Mac 安装后打开 OneMem.app。

如果普通搜索返回 `search_mode=keyword`，表示本次 WeKnora 混合检索不可用，结果来自同库的关键词查询。可换用原文关键词，或让管理员检查远端向量索引和模型服务。

### 方式 A：交互式一键脚本（最推荐）

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
./install.sh
```

按屏幕提示先选择存储后端（`1) sqlite` 或 `2) weknora`），再选择部署方式（`1) docker`、`2) systemd` 或 `3) local`）。脚本将自动完成：
- 生成高强度随机 `MEMORY_MCP_TOKEN` 并以 `chmod 600` 权限写入 `.env`（选 SQLite 时自动设置 `MEMORY_DB_PATH`，无需填写任何 `WEKNORA_*`）；
- 校验后端可用性（WeKnora 连通性或 SQLite 数据库检查）与容器 `/health` 探活；
- 打印可直接粘贴的多端 MCP 配置。

> 也可直接打开 [在线安装向导](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=zh) 点选生成 `bash <(curl ...) --backend ... --mode ...` 命令。

每次安装选择一套方案。若保留的 `.env` 指向另一套方案，脚本会停止。确认重新配置后可切换方案，原有数据库或知识库中的记忆不会自动迁移。本地客户端配置使用所选安装目录的 `.env`。

**升级时检查配置**。每个进程只读一份配置文件，不再从多份 `.env` 拼接参数。请把所需设置（尤其是 HTTP 令牌）放在同一文件或进程环境中。所选文件与进程环境声明的方案有冲突时，先统一再启动。修改后重启 MCP 和相关后台进程。项目清单模式下所有项目遵循清单顶层的同一种方案。

如需直接查看保存的内容，请按[本机只读管理页面](#本机只读管理页面)的说明单独启动。

### 方式 B：Docker Compose（推荐云主机 7×24）

```bash
cp .env.example .env && chmod 600 .env
# 在 .env 设置 MEMORY_MCP_TOKEN 和所选方案。SQLite 使用 /app/data/memory.db，WeKnora 填写连接参数。

# 启动 HTTP MCP（默认绑定 127.0.0.1:3789）
docker compose up -d

# 如需自带域名自动签发 Let's Encrypt HTTPS 证书：
# 先在 .env 中设置 MCP_DOMAIN=memory.yourdomain.com 并解析 DNS 到本机
docker compose --profile caddy up -d
```

### 方式 C：Linux 裸机 `systemd` + Tailscale Funnel（零 Docker）

```bash
./install.sh --mode systemd
# 通过 Tailscale Funnel 一键开启公网 HTTPS（自动签发正式证书）：
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 方式 D：云平台一键托管（Render / Railway）

1. Fork 仓库 `https://github.com/yuyang-lion/OneMem`。
2. 在 **Render**（Blueprint 模式，自动读取 `render.yaml`）或 **Railway**（自动读取 `railway.json`）导入仓库。
3. 在平台环境变量面板填入 `WEKNORA_BASE_URL`、`WEKNORA_API_KEY`、`WEKNORA_KB_ID`，等待 `/health` 通过即可获得 HTTPS 公网端点。

### 方式 E：本地 `stdio` 模式（macOS / Linux）

```bash
cp .env.example .env && chmod 600 .env
python3 src/server.py --check   # 检查所选后端
```

---

## 6. 多端客户端接入配置

### 换了电脑，怎样找回已有记忆

1. **确认原库在哪里。** 如果唯一一份 SQLite 在家里，家中服务需要开机且新设备能访问它。已有常驻 OneMem 服务时，连接同一个服务即可。在公司新建 SQLite 库不会带回旧记录。不要用网盘并发同步正在使用的数据库文件。
2. **先确认愿意分享的范围。** 共享令牌可访问共享库，画像首读还会返回最近的目录标题。`scope` 仅用于筛选。使用[独立项目凭据](PROJECT_FEATURES.md#启用项目权限)时，客户端能读写对应项目，无法据此加载另一套个人库。管理页只读模式不限制 MCP 客户端。若只允许公司端读取几条偏好，默认安装下请在本次对话中手动提供这几条，保留原库凭据。
3. **连接并核对工具。** 对可信客户端，按下文选用与原安装对应的本地配置或远程 HTTPS 地址。远程客户端需支持当前服务的认证方式，在专用凭据入口配置令牌，避免把令牌粘贴进聊天。重连后确认工具列表。健康检查成功只能证明服务可达。
4. **在新会话做只读试验。** 如果授权包含个人画像，可以说「请调用 `memory_get_core_profile`，只总结有依据的沟通偏好。如果画像还有下一页，请继续读取。不要写入。」若偏好单独保存，可再按已知关键词搜索。若仅接入项目，可说「请用 `memory_get_project_brief` 读取 Demo 的开工简报，列出有来源的下一步，不要写入。」将 Demo 换成准确项目名。

若返回空白，依次检查是否连到了新空库、项目是否匹配、是否存在画像、`profile_lookup_complete` 是否为真，以及相关习惯是否只保存在历史对话中。首次自动触发取决于客户端规则。

### 复测新设备只读接入

`main` 已包含受限接入代码，默认安装尚未开放。直接启动桌面、管理页或 `--http` 时，看不到「新设备与访问」或访问受限路由得到 404 属于预期。不要把全库令牌交给新设备，也不要为了测试替换正在使用的数据库。

**想亲手批准和撤销？** 在有 Python 3.12 的电脑上按[本机手动复测](MEMORY_BOOTSTRAP_GUIDE.md#本机手动复测)启动临时服务。终端扮演新电脑，浏览器打开真实本机管理页。登记后应显示零个有效授权。只批准「先给结论，再列风险。」后，试读应只返回这一句。撤销后再次试读应被拒绝。全程使用合成数据，无需配置真实 Agent。

**只想看操作流程？** 可先查看[设备管理](assets/console-connect-sqlite-1280.png)、[逐项审批](assets/console-connect-sqlite-approval.png)和[试读结果](assets/console-connect-sqlite-trial.png)的示例截图。旧版手机扫码和邀请演示仅作设计参考。

**复查换库与异常恢复。** 在仓库根目录执行以下命令。每条都应显示 `OK`，并核对实际运行的测试数。第二条需要允许本机回环端口。

```bash
python3.12 -B -m unittest discover -s tests -p 'test_connect_sqlite.py' -k test_identity_resolution_replacement -v
python3.12 -B -m unittest discover -s tests -p 'test_connect_integration.py' -k test_real_loopback_full_flow_isolation_restart_and_redaction -v
python3.12 -B -m unittest discover -s tests -p 'test_connect_client.py' -k test_cross_installation_profile_rebind -v
```

1. **3 项换库检查。** 在认证、创建应用授权和创建设备配对时更换临时库，确认不会返回记忆，旧授权持续失效。
2. **1 项本机全流程。** 检查默认关闭、双设备隔离、服务重启、撤销和敏感信息保护。
3. **1 项跨安装取消。** 主机安装标识变化后，连接器不向新安装发送旧配对凭据。

**结果怎么看？** `ready` 表示已读到全部获批条目，`partial` 表示只交付能核验且符合长度限制的条目。`empty` 只说明清单没有选中项。`unavailable` 表示暂时无法核验，先检查原库是否在线。遇到 401 就停止重试并核对授权。试读成功只能证明连接器拿到了内容，模型是否采用还要另行验证。

### 6.1 Antigravity / Claude Desktop / Cursor / Gemini / Muse AI / dsh（本地 stdio）

```json
{
  "mcpServers": {
    "personal-memory": {
      "command": "python3",
      "args": ["/path/to/OneMem/src/server.py"]
    }
  }
}
```

### 6.2 OpenCode（本地 stdio）

```json
{
  "mcp": {
    "personal-memory": {
      "type": "local",
      "command": ["python3", "/path/to/OneMem/src/server.py"],
      "enabled": true
    }
  }
}
```

### 6.3 ChatGPT Web / iOS 及其他远程 MCP 客户端（Streamable HTTP）

- **Server URL**：`https://<your-domain-or-tailscale-host>/memory-mcp`（或 `/mcp`）
- **Authentication**：Bearer Token → 填入 `.env` 中的 `MEMORY_MCP_TOKEN`

### 6.4 Codex、WorkBuddy 与 Paseo

Codex 可将以下 TOML 加到 `~/.codex/config.toml`。安装脚本部署的用户应使用安装后的 `server.py` 绝对路径。

```toml
[mcp_servers.personal-memory]
command = "python3"
args = ["/path/to/OneMem/src/server.py"]
```

WorkBuddy 的本地 MCP 配置可使用 6.1 的 `mcpServers` 示例。Paseo 通过它启动的实际客户端接入 OneMem，例如 Codex 或 OpenCode。请检查该客户端读取的 MCP 配置和项目工作目录。

### 6.5 推荐配置的全局 AI 规则

OneMem 在 MCP 初始化时提供项目接续规则。可以把以下规则添加到客户端的 System Rules 或 Custom Instructions，供客户端在对话中使用。

```markdown
# 长期记忆规则
1. 当我明确说要继续某个项目时，先用项目的准确 `scope` 和任务调用 `memory_get_project_brief`。补查时给 `memory_search` 传相同的 `scope`。回源用 `memory_read_active`，传入来源 ID 和版本。答复给出下一步及来源 ID；证据不足、读取不完整或权限被拒时，说明能核对到哪里。项目记忆读取使用已接入的 OneMem 工具。
2. 当任务涉及我的个人偏好、本机环境、历史技术决策或跨项目背景时，自动调用 `memory_get_core_profile` 读取核心画像，或调用 `memory_search` 检索历史记忆。
3. 当我表达长期偏好、做出架构决策、解决可复用的问题，或说「记住这个」时，调用 `memory_upsert`。收到 `needs_review` 时展示差异，等我确认后再调用 `memory_merge_commit`。完成后告诉我已保存的标题。
4. 用户明确请求整理时，用 `memory_review` 生成指定项目的只读报告。由用户选定记录后，先预览，再等用户确认归档或合并。
5. 安全红线：严禁写入任何 API Key、密码、Cookie、Token、私钥等敏感凭据。
```

---

## 7. 在 AI 对话中管理记忆

### 7.1 继续读画像或浏览目录

新会话读取核心画像前 1,500 字和最近最多 30 条记忆目录。需要完整画像时，告诉 AI「继续读我的核心画像」。需要浏览更多项目时，可以说「按项目记忆列出 30 条，然后继续下一页」。AI 用返回的偏移或游标续读，分层计数由 `memory_stats` 按需获取。

### 7.2 整理一个项目的记忆

1. 告诉 AI「帮我整理项目 `project-A` 的记忆，先给我报告」。项目名要与保存记忆时的 `scope` 一致。
2. 查看归档候选、合并候选和待核对项。用 `next_cursor` 继续翻页，报告会比较本页和已扫描的较早记录，并在 `comparison_records` 列出候选组引用的前页来源。每次最多回读本页之前最近的 1,000 条目录记录。`comparison.complete` 为 `false` 时，按返回的原因说明覆盖缺口。90 天及以上未更新的记录单独列为待核对。
3. 需要更多结果时请 AI 继续查看。工具把 `next_cursor` 作为下一次请求的 `cursor`，保留相同的 `scope` 和页大小。报告只读取数据，显示扫描进度和跳过原因。

### 7.3 核对变更、合并与归档

- **同名更新**。AI 返回 `needs_review` 时，先核对差异，再决定合并、另存或取消。AI 在你确认后才提交原样草稿。
- **先看更新草稿**。从整理报告或搜索结果中选择同类型、同范围的 1–10 条活跃记忆，对 AI 说「按这些来源做一个只读更新草稿，我先核对」。客户端使用 `memory_merge_preview` 的 `draft_only: true` 模式。正文相同时可以直接生成草稿，正文有差异时先看出处，再决定草稿内容。
- **确认合并**。选定草稿后，客户端带上草稿和来源版本进入合并预览。若提示来源已变，重新查看材料。确认预览后才发布新稿并归档所选旧版。
- **主动归档**。对 AI 说「归档第 1、3 条，先让我核对」。每批最多 30 条。确认后逐条执行，预览后改过的记录需要重新核对。结果为 `pending` 时，用同一预览重试。

### 7.4 查看和恢复归档

对 AI 说「列出归档记忆」或「查看归档编号对应的原文」。确定要恢复哪一版后，用该 `archive_id` 恢复。若当前已有同名版本，先比较原文并确认要替换哪条。重试使用相同参数。WeKnora 恢复后的记录可能需要等待索引。

SQLite 把原文和操作记录保存在同一个数据库。WeKnora 需配置独立的 `WEKNORA_ARCHIVE_KB_ID`，并持久化以 `MEMORY_ARCHIVE_STATE_PATH` 加 `.d` 命名的 JSON 回执目录。将客户端连到同一个 OneMem 服务，再跨端确认或重试同一项操作。

#### 升级旧版 WeKnora 操作回执

仅当旧版 WeKnora 安装已生成回执文件时执行一次。SQLite 用户和全新安装跳过。转换只处理 OneMem 的操作记录，知识库中的记忆保持原样。新版服务不依赖 SQLite。独立转换工具需要带 `sqlite3` 的 Python 来读取旧格式。

1. 暂停所有可能写入的 OneMem 服务、客户端和后台任务。备份原有回执文件。若自定义了 `MEMORY_ARCHIVE_STATE_PATH`，下列命令改用实际路径。不要传入 SQLite 方案的 `memory.db`。
2. 在新版源码仓库根目录，运行与部署方式相符的一条命令。Docker 方式需先构建新版镜像并挂载原有数据卷。

```bash
# 本地源码安装
python3 src/migrate_weknora_receipts.py ~/.config/memory-mcp/archive-operations.db

# pip 安装
python3 -m migrate_weknora_receipts ~/.config/memory-mcp/archive-operations.db

# Docker Compose 安装
docker compose run --rm --no-deps personal-memory-mcp python3 /app/migrate_weknora_receipts.py /app/data/archive-operations.db
```

3. 核对转换条数和新目录 `archive-operations.db.d/`。原文件保留，配置前缀不变。转换工具拒绝覆盖已有目标目录。日后备份整个新目录，避免重试时丢失先前操作的状态。
4. 用原配置运行 `--check` 再启动服务。转换失败时保留原文件和报错，暂停依赖回执的写入。不要通过换空目录绕过检查。

### 7.5 启用定期整理提醒

先用当前部署的配置试跑一次。将 `project-A` 换成记忆中保存的项目范围。

```bash
python3 src/server.py --env-file .env --review-reminder project-A --reminder-dir ./data/reviews
```

打开输出指向的 JSON 报告，核对归档候选、跨页合并候选和待核对项。每次运行按存储目标与项目范围保存最新报告。旧版按项目名生成的报告保留，使用固定路径的脚本需更新文件名。只有发现待处理事项或扫描不完整时才会输出提醒。扫描不完整时可根据 `issues` 查原因，页数不足时可通过 `--reminder-max-pages` 调高上限。收到提醒后，在 AI 客户端选定记录并核对预览，再确认归档或合并。

例如，在部署机器的用户 crontab 添加下列内容，每周一按该机器的本地时间 09:00 运行。按安装位置替换路径。配置邮件投递的 cron 可以把命令输出发给 `MAILTO` 指定的地址。

```cron
MAILTO=you@example.com
0 9 * * 1 cd /opt/onemem && /usr/bin/python3 src/server.py --env-file .env --review-reminder project-A --reminder-dir /opt/onemem/data/reviews
```

对于 Docker 部署，可让宿主机调度以下命令，报告保存在现有数据卷。对不同部署使用独立的报告目录。

```bash
docker compose exec -T personal-memory-mcp python3 /app/server.py --review-reminder project-A --reminder-dir /app/data/reviews
```

共享安装可在 `.env` 中设置 `MEMORY_REVIEW_WEBHOOK_URL`，把摘要发给通知服务。Docker 需要重新创建容器以加载新增的环境变量。接收端需支持带 `text` 字段的 HTTPS JSON POST。摘要包含项目名、候选数量和覆盖提示，原文和候选明细留在本地报告。启用项目清单时可通过调度器收集标准输出或读取保存的报告。

### 7.6 项目语义召回与大库查询

使用 WeKnora 时，可以说「在项目蓝仓里按语义查找机房中断时如何维持服务」。客户端可调用 `memory_search({"scope":"蓝仓","query":"机房中断时如何维持服务","semantic":true})`。项目简报也可同时传 `task` 和 `semantic: true`。引用前，用结果中的 `scope`、`doc_id` 和 `revision` 读取原文。

SQLite 超过 1,000 条目录记录时，检索直接按精确项目范围定位，再对项目内的文本排序。现有 SQLite 库可运行 `python3 src/server.py --check` 建立项目索引。WeKnora 大库带查询时会从索引补充目录上限之外的候选，再核对每条原文。`partial` 表示可用证据仅覆盖部分记录，`recall.status` 提供索引阶段的状态。

WeKnora 部署配置了重排模型时，可在上述调用中加入 `"rerank":true`，让模型按任务相关性重排已核验候选。通过 `rerank.status` 核对模型是否成功。WeKnora 重排不可用时会保留基础排序。SQLite 始终使用本地词法排序，客户端工具清单只提供 SQLite 可用的参数。

### 7.7 自动刷新项目简报

```bash
python3 src/server.py --env-file .env --refresh-project 蓝仓 --refresh-interval 60
```

命令启动后立即核对一次，每轮结束后等 60 秒再读。写入、更新、归档和恢复等跨客户端变更会反映在下一轮读取的简报里。简报默认保存在 `~/.config/memory-mcp/project-briefs`，也可用 `--refresh-dir` 指定目录。无变化时沿用原文件，遇到读故障时文件会显示本次的 `partial` 或 `unavailable` 状态。按 **Ctrl+C** 结束持续刷新。省略 `--refresh-interval` 可执行一次，便于交给 cron 或 systemd timer。

---

## 8. 日常运维与数据灾备

| 操作目标 | 命令 | 说明 |
| :--- | :--- | :--- |
| 诊断配置与连通性 | `make check` 或 `python3 src/server.py --check` | 校验 `.env` 必填项并实测后端（WeKnora 文档数 / SQLite 检索模式与记忆条数） |
| 生成新 Bearer Token | `make token` 或 `python3 src/server.py --generate-token` | 生成高强度随机 `mmcp_` 令牌 |
| 单向只读 Markdown 备份 | `make backup` 或 `python3 src/backup_to_markdown.py` | 将 WeKnora 全部记忆导出为本地 `.md` 文件（默认 `./backups`） |
| SQLite 数据库备份 | SQLite CLI 的 `.backup` 命令 | 备份 `MEMORY_DB_PATH` 指定的数据库文件 |
| 运行单元测试 | `make test` | 运行全部零依赖 `unittest` 套件 |
| 查看容器日志 | `make logs` | 实时查看 Docker Compose 运行日志 |

---

### 受限接入的数据库恢复

临时缺库时，先恢复同一份原文件及访问权限。有效授权可在重新核验后继续使用。若已确认换库或回滚，放回旧文件和重启都不会恢复旧授权。即便没有自动告警，恢复历史备份后也应暂停受限接入，由安装所有者核实目标、完成[受控换绑](MEMORY_BOOTSTRAP_SPEC.md#已合入的故障处理规则)，再逐个应用批准。当前没有面向普通用户的换绑按钮。不要删除授权状态文件来绕过检查。

### 更新后的连接验证

1. 更新客户端实际启动的 OneMem 安装目录。扩展版的对话导入会使用同目录的 `history_import.py`。本地 stdio 客户端重新连接 MCP 或启动新会话，HTTP 部署重启 OneMem 服务。
2. 用 `tools/list` 核对常规入口。受限入口只列出 `memory_bootstrap`，不适用下述项目工具验证。首版试点有 16 个工具，扩展版有 21 个，并新增 `memory_graph_retrieve`、`memory_history_search`、`memory_read_history`、`memory_queue_generation` 和 `memory_generation_status`。`/health` 用于在线检查。
3. 用一个已有项目调用 `memory_get_project_brief({"scope":"project-A"})`，检查来源与读取状态。用简报中的范围、文档 ID 和版本调用 `memory_read_active`，核对原文。远程客户端使用已配置的 HTTPS 地址及 Bearer Token。

## 9. 常见问题排查（FAQ）

1. **`--check` 报错 `Missing or placeholder configuration`**
   - 仅 `weknora` 后端需要填写 `WEKNORA_BASE_URL`、`WEKNORA_API_KEY`、`WEKNORA_KB_ID`；若想零配置本地体验，请在 `.env` 中设置 `MEMORY_BACKEND=sqlite`。
   - 若通过 Tailscale 访问 WeKnora，可把 `WEKNORA_BASE_URL` 配置为节点的 Tailscale IP 和服务端口。OneMem 直接连接这个 IP，其他地址沿用系统代理设置。
2. **远程 HTTP 请求返回 `401 Unauthorized`**
   - 请检查客户端请求头是否为 `Authorization: Bearer <令牌>`。共享安装使用 `.env` 的令牌，启用项目清单的安装使用目标项目的令牌。
3. **自签名证书环境报 `SSL: CERTIFICATE_VERIFY_FAILED`**
   - 在 `.env` 中设置 `WEKNORA_VERIFY_SSL=false` 并重启服务。
4. **写入时报错 `Refused: potential secret/credential detected`**
   - 触发了写前安全门控（检测到 `sk-*`、`sk_live_*`、`ghp_*`、`AIza*`、`AKIA*`、`xox*-`、`mmcp_`、JWT、带凭据数据库连接串、私钥或明文密码）。请脱敏替换后再写入。
5. **Docker 内连接宿主机 WeKnora 失败**
   - 请在 `.env` 中将 `WEKNORA_BASE_URL` 设为 `http://host.docker.internal:8080`（根目录 `docker-compose.yml` 已配置 `host-gateway` 映射，Linux 与 macOS 均适用）。

## 打开管理页和切换模式

1. 首次安装时选定一种存储方案并完成配置。以后从 Windows 开始菜单、macOS 应用程序或 Linux 应用菜单打开 OneMem。源码用户运行 `python3 src/server.py --desktop`。浏览器会自动打开，端口由系统分配。
2. 按回车选择「只读查看」。需要新建项目、编辑记忆或接入客户端时，点「可写管理」。右上角显示当前模式。
3. 点击右上角的模式名称，再选另一种模式。当前项目和所在页面会保留，旧会话和未提交的预览会失效，自动采集停止。若看不到新建项目的「＋」，先检查是否为只读或已锁定项目。项目锁定在可写模式下依然有效。
4. 退出后双击应用重新进入。启动链接一小时内可选择写入权限，请勿分享。终端启动时请保留窗口，若浏览器没有自动打开，可加 `--no-open` 手动使用终端输出的完整链接。会话过期后用新链接。

以下命令适用于需要固定权限的场景。单独使用 `--console` 或 `--console-write` 时，浏览器不能更换权限。

## 本机只读管理页面

OneMem 管理页根据当前安装的存储方案自动配色。SQLite 使用绿色，WeKnora 使用蓝色。浏览器标签页也会显示方案名称。读写权限以页面右上角的「只读模式」或「可写模式」为准。

使用与 MCP 相同的配置，在运行 OneMem 的电脑上打开一个新终端。只运行适合当前安装的一条命令。

```bash
# 源码安装，在仓库根目录执行
python3 src/server.py --console

# 指定已有配置，打开后直接进入 OneMem 项目
python3 src/server.py --env-file .env --console --scope OneMem

# pip 安装（需要包含管理页的版本）
personal-memory-mcp --console

# 已启用项目隔离的安装，必须选定一个项目
python3 src/server.py --console --project-config projects.json --project project-a
```

复制终端输出的**完整链接**到本机浏览器，保留井号后面的临时访问码。该链接在本次启动后有效一小时，可重新打开，请勿转发、截图或贴入聊天。浏览器会从地址栏清除访问码，在当前标签页的会话存储中保留临时凭据。点击退出图标清除此标签页的凭据。要立即使全部链接失效，在启动终端按 Ctrl+C。过期后重新启动。

默认只监听 `127.0.0.1:3790`。端口占用可加 `--port 0` 让系统分配空闲端口。管理页和 MCP 各自独立，关闭管理页不会中断客户端。首版供本机使用，手机截图仅展示窄屏布局。Docker 镜像包含页面资源，Compose 不发布管理端口。

- **记忆**。SQLite 默认显示最近记录，可搜索标题和正文。WeKnora 默认进入全局范围，指定项目时优先展示项目简报。点击左侧项目名搜索或选择已有项目。共享安装的 `--scope` 仅指定初始筛选，项目清单的 `--project` 会锁定范围。项目简报需要具体项目。
- **核对原文**。选择列表项，可切换正文与原始 Markdown，复制来源 ID 和版本。长文点「继续读取」。原文有变化时重新加载列表，避免拼接不同版本。目录按页加载，WeKnora 会在已读取的目录页内匹配范围和关键词，当前页没有结果时可继续加载。
- **整理**。指定范围，查看正文相同、标签相同、标题相似、归档候选和至少 90 天未更新的记录。点开候选组并排核对。点击「加载更多」继续扫描。目录扫描结束时仍需关注跨页比较覆盖。页面不会自动合并、删除或归档。
- **检索测试**。输入任务，选择类型和返回条数，核对顺序、覆盖提示和引用。SQLite 使用本地词法排序。WeKnora 可按需勾选语义召回和模型重排，未应用时查看原因。测试结果代表本次查询，不能证明过去某个客户端调用过这些记忆。

WeKnora 用户可在所选配置或项目设置中增加 `WEKNORA_CONSOLE_URL`，填写不含账号、密码、查询参数和片段的管理前端地址。重启页面后可跳转原生控制台，单独登录管理知识库与模型。此设置不适用于 SQLite。

[桌面记忆页](assets/console-memories.png) · [整理对比](assets/console-review.png) · [检索诊断](assets/console-search.png) · [窄屏布局](assets/console-mobile.png)。示例截图均使用合成数据。

## 在管理页修改记忆

从桌面应用进入时，点击右上角「只读模式」并选择「可写管理」。若使用固定只读命令，先停止原只读管理页，或为新页面指定其他端口。选择与安装方式相符的一条命令，将示例项目名换成自己的项目。

```bash
python3 src/server.py --console-write --scope OneMem
personal-memory-mcp --console-write --scope OneMem
python3 src/server.py --console-write --project-config projects.json --project project-a
```

打开新链接，核对右上角「可写模式」和左上角项目名。共享安装的 `--scope` 仅设置启动范围。需要锁定项目时使用项目清单。SQLite 直接使用本地归档。WeKnora 需要配置与活跃库不同的 `WEKNORA_ARCHIVE_KB_ID` 才能编辑、合并、归档和恢复。未配置时仍能新建，知识库和模型仍在原生控制台管理。

1. **新建**　点「记忆 → 新建记忆」，填入类型、标题、标签和正文。出现同名时请打开原记录编辑。发现相似内容时，核对差异后才可勾选单独保存。
2. **编辑或合并**　从详情点「编辑」。合并可在「整理」中点「合并这组记忆」，也可在记忆页逐条点「加入合并」，选取同一项目、同一类型的 2–10 条记录。整理好正文后点「预览变更」，核对标题、标签及每份原文的差异。确认后旧版本进入归档。
3. **归档或恢复**　详情点「归档」可移出活跃检索。进入「归档」选择旧版本，点「恢复」。若已有同名活跃记录，先核对两份正文，确认后当前版本会进入归档。
4. **删除**　在可写模式的「记忆」列表中选中一条，点详情右上角「删除」。核对项目、类型和标题，再点「永久删除」。此操作不创建归档，无法撤销。已有归档、备份和历史对话保持不变。需要以后恢复时请选择「归档」。若删除结果不明，先刷新列表核对。
5. **处理冲突**　预览有效期 10 分钟。记录已变化时刷新并重新预览。WeKnora 索引延迟时点「核对并重试」。若已关页，使用相同配置重新打开可写页，进入「任务与备份 → 待核实的操作」继续。待处理的草稿可能暂存在本机回执目录，请保护该目录。

### 新建和切换项目

1. **选择项目**　点击左侧 OneMem 标志下方的项目名。输入关键词筛选，单击直接切换。也可用方向键选择、回车进入、Esc 关闭。当前项目带勾选标记，最近使用的项目排在前面。
2. **新建项目**　点项目名右侧「＋」，填写名称，点「创建并进入」。搜索不到项目时可沿用搜索词创建。空项目会保留，无需先建记忆。名称不能重复，不能含竖线或使用「全部范围」「全局记忆」「global」。
3. **重命名**　点项目右侧「⋯ → 重命名」。本机显示名可以修改，原始项目标识仍保留在「⋯」中，客户端和命令行继续使用原来的 `scope`。
4. **移除与恢复**　空项目可确认删除。已有数据时，核对活跃记忆、归档和历史片段数量后可从列表移除。在「已移除项目」中可恢复。移除保留所有内容、任务、备份及访问权限，SQLite 的「全部范围」仍可查看相关记忆。

可写模式会记住上次选择，显式指定的 `--scope` 优先。只读模式允许切换，仅在当前标签页会话保留最近选择。项目清单锁定时不允许切换或管理其他项目。切换项目会重置筛选和合并选择，停止当前页的自动采集。

目录、空项目和最近使用顺序保存在本机，按 SQLite 数据库或 WeKnora 活跃知识库分别管理。其他机器可从实际记忆发现项目，但不会同步本机显示名或空项目。目录未读完整时，请检查连接再重新打开下拉框。

### 接入客户端和采集记忆

打开可写管理页，点击左侧「接入与采集」。如果只想从旧聊天中提取几条记忆，可直接从第 2 步开始，无需更改客户端连接。

1. **接入客户端**　找到 Codex、Claude Code、Cursor 或 WorkBuddy，点「接入」。核对服务名称及配置文件后确认。配置对该客户端所有项目生效。已有 OneMem 服务时会提示替换，原文件会备份到同一目录。替换不会迁移原有记忆。需要恢复时退出客户端，把备份复制回原配置文件名。
2. **选择对话**　左上角选择具体项目。点「选择本机会话」，选客户端并点「列出会话」。按时间和大小勾选，再点「读取并提取」。只列出最近 200 个符合格式的会话。一次最多 20 个，合计不超过 16 MiB。也可以用「选择对话文件」打开 ChatGPT 的 `conversations.json` 或标准对话 JSON。上传 JSONL 前先选择对应来源。
3. **保存候选**　页面用本地规则识别用户明确表达的偏好、习惯、项目约定、决策等，例如「我偏好简洁的中文回答」「我们决定使用独立数据库」。请核对候选，必要时修改标题、类型和正文，点「预览变更」查重，最后点「确认新建记忆」。规则可能漏选或误选，敏感信息过滤也有局限，请自行检查。WeKnora 在预览查重时会访问当前知识库。
4. **自动提取**　选中本机会话后，可点「开启自动提取」。页面每 30 秒检查所选会话，只显示最近匹配的 60 条去重候选。可随时停止。刷新、切换项目、离开页面或退出会话会停止检查。新会话需重新选择。关闭页面后无后台采集。
5. **导入历史**　需要保留对话时点「导入历史对话」。核对项目、消息数量和目标后再确认。JSONL 提取可识别的用户与助手文本，跳过工具事件。历史与正式记忆分开保存。WeKnora 导入需要独立历史知识库。

「已配置」表示当前客户端的启动配置与本次安装一致。重启客户端，发起一次 OneMem 调用后刷新，查看「本库最近通信」。该时间记录通过此页配置的客户端上一次握手、工具列表请求或工具调用，无法证明此刻在线。右侧「记忆来源」按当前范围的活跃记忆和来源字段汇总，显示最近更新时间，不包含历史库或归档。列表不完整时点「继续统计」。

默认配置位置为 `~/.codex/config.toml`（支持 `CODEX_HOME`）、`~/.claude.json`、`~/.cursor/mcp.json`、`~/.workbuddy/mcp.json`。Codex 配置解析使用桌面包自带的 Python 3.12，源码运行需要 Python 3.11 或以上。请保护原配置备份。客户端自定义目录或会话格式不兼容时可改用标准导出文件。项目锁定模式不允许访问整机配置和会话目录，可手动选择文件。只读模式无法写入配置、提取或导入。

### 为什么看不到之前的聊天或记忆？

「记忆」只显示当前存储和项目中已保存的活跃记忆。先核对左上角项目名，选择「全部类型」，清空搜索词，再点右上角刷新。SQLite 和 WeKnora 各自独立，数据不会自动同步。

- **手动保存**　点「新建记忆」并确认后，列表自动更新。
- **AI 保存**　客户端和管理页需连接同一数据库或知识库。可以对 AI 说「请用 OneMem 把本项目使用 Python 3.12 保存为项目记忆，项目名为 test」。客户端成功调用 `memory_upsert` 后，选择 `test` 并刷新。未指定项目时，普通共享配置默认写入全局范围。
- **查看旧聊天**　打开「历史对话 → 导入对话」，选择当前项目的 ChatGPT `conversations.json` 或标准对话 JSON，预览后确认。导入内容只进入独立历史库。要把某条结论加入「记忆」，请单独保存。

[编辑确认示例](assets/console-confirm.png) · [任务与备份示例](assets/console-tasks.png)

### 任务、报告和项目备份

- **后台简报**　在具体项目下点「任务与备份 → 新建任务」，输入任务并确认。在另一个终端以相同配置运行 `python3 src/server.py --worker`，或用 `--worker-once` 处理当前队列。使用项目清单时追加 `--project-config projects.json`。刷新查看状态，完成后可看简报，失败后可重新创建。关闭管理页不会启动或停止 worker。
- **整理报告**　点「更新报告」重新扫描当前范围并保存结果。检查日期和扫描完整性，再点「查看当前整理建议」核对实时记录。若定期提醒使用了 `--reminder-dir`，启动页面时传入同一目录。页面手动更新不会发送通知，定时执行仍由系统调度。
- **备份**　点「创建备份」并确认，完成后点「下载」。页面列出最近 20 份，旧文件不会自动删除。服务器保存在 `BACKUP_DIR` 下的项目子目录，未设置时使用 OneMem 数据目录下的 `backups/`。备份含明文，请安全存放。
- **备份范围**　SQLite 的独立数据库包含当前范围内可识别的活跃记忆和归档。WeKnora 的 ZIP 包含当前范围内可识别的活跃 Markdown 和版本清单，建议在写入较少时导出。项目导出不含历史对话、任务、配置或操作回执。页面「恢复」只用于单条归档，整库灾备请另行保存完整数据和配置。

## 查看关系、决策和历史对话

启动只读或可写页面都能浏览这三个入口。菜单只显示当前安装可用的操作。

### 关系图

在「关系图」中搜索并选中一条起点记忆。选择 1–3 层关系，点击图上的节点或下方关系明细查看原文、来源 ID 和版本。窄屏可横向滚动。若只看到起点，请检查正文中是否单独写了一行显式关系，例如下方的依赖关系。将示例 ID 换成同一项目内目标记忆的来源 ID。

```text
Related-Memory: depends_on target_id
```

最多展示 12 个节点。已归档、未通过项目或版本核验的目标不会进入图中。若只完成部分核验，页面会提示覆盖不完整。

### 决策时间线

按活跃决策的更新时间、旧版本的归档时间查看已加载的记录。点击「查看被替代的决策」可核对原版本。跳转要求来源带有明确的 `Supersedes`，且前序决策在当前项目已加载、匹配唯一。仅仅同名或时间相邻不会建立关联。点击「加载更多」继续读取。WeKnora 未设置独立归档库时只显示活跃决策。

### 历史对话与导入

SQLite 默认在活跃数据库路径后追加 `.history`，可用 `MEMORY_HISTORY_DB_PATH` 指定独立文件。WeKnora 要先设置独立的 `WEKNORA_HISTORY_KB_ID`，不能与活跃库、归档库共用。修改配置后重启管理页。

1. 使用 `--console-write` 打开页面，选择具体项目，进入「历史对话 → 导入对话」。**文件中的所有对话都将归入所选项目**，导入前先检查是否混入其他项目或私人内容。
2. 选择 ChatGPT 导出的 `conversations.json` 或包含 `conversations` 数组的标准 JSON。点击「预览导入」，核对项目、消息数、可处理片段数和疑似凭据拦截数。确认后才会写入对应历史库。WeKnora 会将可导入内容发送到配置的历史知识库。
3. 导入结果分别列出新增、复用、拦截、待核实和失败数量。长消息每 6,000 个字符拆分，片段数可能超过消息数。遇到待核实或失败，可重新导入原文件。页面保留该项目最近一次页面导入的统计。
4. 在「历史对话」搜索标题或原始消息内容，点开查看消息与原始记录。完整消息存在已加载的上下级时，可点击上一条或后续回复。长消息按片段显示，可按会话标题继续查找。历史对话独立于活跃记忆，无法从这里直接修改活跃库。

页面导入请求上限为 16 MiB，展开后消息合计上限为 64 MiB。较大文件可在本机使用以下命令，按安装方式选择一条。

```bash
python3 src/server.py --import-history conversations.json --scope OneMem
python3 src/server.py --import-history conversations.json --project-config projects.json --project project-a
```

[关系图示例](assets/console-graph.png) · [决策时间线示例](assets/console-timeline.png) · [历史对话示例](assets/console-history.png)

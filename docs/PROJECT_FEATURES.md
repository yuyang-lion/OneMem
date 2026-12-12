# 项目关系、权限、对话历史与后台任务

OneMem 在同一安装中使用用户选定的一套后端。两套方案使用相同的 MCP 工具，项目权限和各自的数据源由安装配置决定。

**验收状态（2026 年 12 月 12 日）**。下列接口已在扩展工作树实现。SQLite 已完成本地实际文件与独立进程验证，WeKnora 扩展主要由模拟接口验证。真实知识库、部署 worker 和托管 CI 的进展见 [扩展验收矩阵](PROJECT_BRIEF_SPEC.md#54-扩展能力验收)。

| 功能 | SQLite | WeKnora |
| --- | --- | --- |
| 图关系检索 | 在本地 SQLite 读事务里逐条核对节点和关系 | 从项目知识库读取并复核每条节点的原始 Markdown 和版本 |
| 项目权限 | 每个项目使用独立的活跃数据库及历史数据库 | 每个项目使用独立的活跃知识库，按需配置各自的历史和归档知识库 |
| 历史对话 | 单独的 SQLite 文件，支持按范围过滤和本地 FTS 检索 | 专用历史知识库，索引结果需要回源核验，写入回执支持重试 |
| 后台生成 | 从本地记忆生成可核验的项目简报 | 从项目知识库生成简报，可按需启用已配置的语义召回和重排 |

## 图关系检索

在一条项目记忆的正文中，为每条关系单独写一行 `Related-Memory: depends_on <目标记忆ID>`。关系名支持字母、数字、下划线和连字符，以字母开头。常用关系名包括 `depends_on`、`supports` 和 `implements`。写入及修改关系沿用现有的保存与确认流程。

从项目简报或检索结果取得起点 ID，再调用 `memory_graph_retrieve({"scope":"project-a","root_ids":["<起点ID>"],"depth":2})`。工具沿明确记录的出边遍历，支持 1–5 个起点、1–3 跳以及最多 12 个结果节点。每个节点带原文版本，可用 `memory_read_active` 复核。跨项目节点和归档节点无论是否被正文引用，都不会出现在结果中。`partial` 表示读取或遍历受限。

## 启用项目权限

共享模式继续使用原有 `.env`。要启用项目权限，为本次安装选定一种后端，创建私有 `projects.json`，并给每个项目生成独立的令牌。令牌的权限覆盖该项目的 MCP 读写操作。HTTP 服务仅接受清单中的项目令牌。项目令牌可省略工具参数里的 `scope`，服务端会绑定其所属项目；请求其他范围会被拒绝。

下面是 SQLite 清单。用 `python3 src/server.py --generate-token` 分别生成两个真实令牌替换示例值。

```json
{
  "backend": "sqlite",
  "projects": {
    "project-a": {
      "MEMORY_DB_PATH": "./data/project-a.db",
      "MEMORY_MCP_TOKEN": "<generated-token-for-project-a>"
    },
    "project-b": {
      "MEMORY_DB_PATH": "./data/project-b.db",
      "MEMORY_MCP_TOKEN": "<generated-token-for-project-b>"
    }
  }
}
```

WeKnora 清单的 `backend` 为 `weknora`。每个项目使用 `WEKNORA_BASE_URL`、`WEKNORA_API_KEY`、`WEKNORA_KB_ID` 和 `MEMORY_MCP_TOKEN`。需要归档或导入历史时，再配置 `WEKNORA_ARCHIVE_KB_ID` 或 `WEKNORA_HISTORY_KB_ID`。预先在 WeKnora 建立用途明确的独立知识库。每个数据库或知识库中的已有数据都应属于配置它的项目。服务拒绝清单内重复使用的令牌和数据目的地。项目清单及其本地数据目录只授予部署账号访问权限，HTTP 客户端通过 HTTPS 传输令牌。通过本地 stdio 接入时，文件和进程访问权限由操作系统账号提供。

```json
{
  "backend": "weknora",
  "projects": {
    "project-a": {
      "WEKNORA_BASE_URL": "https://your-weknora-host",
      "WEKNORA_API_KEY": "replace-with-your-api-key",
      "WEKNORA_KB_ID": "replace-with-your-active-kb-id",
      "WEKNORA_ARCHIVE_KB_ID": "replace-with-your-archive-kb-id",
      "WEKNORA_HISTORY_KB_ID": "replace-with-your-history-kb-id",
      "MEMORY_MCP_TOKEN": "<generated-token-for-project-a>"
    }
  }
}
```

```bash
chmod 600 projects.json
# HTTP 客户端使用各自项目的 Bearer 令牌
python3 src/server.py --http --project-config projects.json

# 本地 stdio 客户端使用同样的参数绑定一个项目
python3 src/server.py --project-config projects.json --project project-a
```

原共享库中的记忆不会被自动分配或迁移。`--project-config` 与本地 `--project` 也可用于 `--check`、整理提醒、导入及快照刷新。

## 导入整份历史对话

准备已解包的 ChatGPT `conversations.json`，或通用 JSON。通用格式的每个对话需要 `id` 和 `messages`，每条消息需要 `id` 和 `content`，可以附加 `parent_id`、作者和时间等字段。

```json
{"conversations":[{"id":"chat-1","title":"发布讨论","messages":[{"id":"message-1","role":"user","content":"发布前需要完成回滚演练。"}]}]}
```

```bash
# 共享安装显式选择项目范围
python3 src/server.py --env-file .env --import-history conversations.json --scope project-a

# 已启用项目权限的安装
python3 src/server.py --project-config projects.json --project project-a --import-history conversations.json
```

导入保留导出 JSON 中所有消息分支、父节点 ID 和消息内容字段，长消息可分成多个历史原文片段。ZIP 中的附件二进制文件需另行保存，消息中已有的附件引用会保留。识别到潜在凭据的整条消息会被跳过并计入 `blocked`。`saved`、`reused`、`pending` 和 `failed` 按原文片段计数。命令发现阻断、待确认或失败项时返回非零状态。修正源文件或等待 WeKnora 确认后，重跑同一条命令可继续确认并复用已导入的片段。

从 `memory_history_search` 按范围检索，再用 `memory_read_history` 分页阅读历史原文。历史库与活跃记忆和记忆归档各自独立。SQLite 默认使用活跃数据库旁的 `.history` 文件，可用 `MEMORY_HISTORY_DB_PATH` 指定路径。WeKnora 需要配置 `WEKNORA_HISTORY_KB_ID`，导入的消息内容会写入该知识库。WeKnora 的大库结果受索引就绪状态和原文核验预算影响。

## 运行后台生成任务

客户端调用 `memory_queue_generation({"scope":"project-a","task":"核对发布准备","request_id":"release-check-1"})` 提交。符合当前配置时，WeKnora 请求还可以启用 `semantic` 或 `rerank`。worker 生成带来源的项目简报，客户端用返回的 `job_id` 和同一 `scope` 调用 `memory_generation_status` 查询进度及结果。

```bash
# 与 MCP 服务使用相同的配置和任务目录
python3 src/server.py --env-file .env --worker
python3 src/server.py --project-config projects.json --worker

# Docker Compose 共享模式下常驻运行
docker compose --profile worker up -d --build
```

本机可以把 `--worker` 命令交给常用的进程管理器，Linux 也可以把它设为独立 systemd 服务的 `ExecStart`。只处理当前可运行的任务时使用 `--worker-once`。隔离安装的 worker 默认服务清单内所有项目，`--project` 可将其绑定到单个项目。

任务状态存在 `MEMORY_JOB_DIR` 下，Docker 默认使用持久卷中的 `/app/data/generation-jobs`，本机默认使用 `~/.config/memory-mcp/generation-jobs`。隔离的 Docker 服务和 worker 应挂载同一份清单，并在清单中把数据和任务目录指向双方共有的持久卷。使用 `request_id` 可以重试同一提交；改变任务需要使用新 ID。进程重启后会继续处理未完成工作，临时读取失败最多尝试三次。完成结果保留在任务目录中，且不会写入或覆盖活跃记忆。

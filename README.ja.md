<div align="center">
  <img src="./docs/assets/logo.jpg" width="110" alt="OneMem Logo" />
  <h1>OneMem — マルチクライアント対応 AI 長期記憶 MCP</h1>
</div>

<p align="center"><a href="https://yuyang-lion.github.io/OneMem/?lang=ja"><strong>🌐 公式サイト</strong></a></p>

<p align="center">
  <a href="./README.md">简体中文</a> |
  <a href="./README.en.md">English</a> |
  <a href="./README.ko.md">한국어</a> |
  <a href="./README.ru.md">Русский</a> |
  <strong>日本語</strong>
</p>

[![CI](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml/badge.svg)](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib)-2ea44f)](#)
[![MCP Protocol](https://img.shields.io/badge/MCP-2024--11--05-6f42c1)](https://modelcontextprotocol.io/)

**あるクライアントで決めたことを、別のクライアントで確認できます。** OneMem は Claude、Cursor、Codex、ChatGPT などの MCP クライアントからプロジェクトの要約、出典、変更履歴を参照できる長期記憶サーバーです。

インストールごとに保存先を一つ選びます。**SQLite** は WeKnora や API キーなしでオフラインで使えます。**WeKnora** は既存のナレッジベースに接続し、設定に応じて意味検索やモデルによる再順位付けが使えます。障害時も保存先は変わりません。

**1.1.0 プレビュー版**では Windows、macOS、Linux の x64、ARM64 向けに Python 同梱の未署名パッケージを用意しています。ソースから設定した後は `python3 src/server.py --console` で記憶の関係や決定の履歴を閲覧できます。編集する場合は `--console-write` で起動し、内容を確認してから確定します。

[インストール手順](docs/DESKTOP_INSTALL.md) · [管理画面](https://yuyang-lion.github.io/OneMem/?lang=ja#console) · [正式版](https://github.com/yuyang-lion/OneMem/releases) · [既存の WeKnora 操作記録の移行](docs/USER_MANUAL.md#升级旧版-weknora-操作回执)

---

## インタラクティブ構成図と 4 つの記憶フロー

![Memory Flow Interactive 構成図](./docs/assets/architecture-flow.svg)

![OneMem v2.1 プラグイン型デュアルバックエンド動的アーキテクチャ](./docs/assets/architecture-v2.1-flow.svg)

> **オンライン・インタラクティブデモ (GitHub Pages)**: [記憶フロー 4 シナリオ（5言語対応）](https://yuyang-lion.github.io/OneMem/memory-flow-interactive.html?lang=ja) | [AI 記憶判定・ルーティング](https://yuyang-lion.github.io/OneMem/memory-decision-flow.html?lang=ja)
>
> **インストールウィザード**: [SQLite(設定不要)か WeKnora を選んでコマンドを生成](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ja)

| シナリオ | トリガー | 処理フローと安全対策 | 主な呼び出し |
| :--- | :--- | :--- | :--- |
| **1. 自動読み込み** | 好みや過去プロジェクトに関する新規セッション | 新しい会話ではプロフィールの先頭最大1,500文字と最近の一覧30件を読み、必要に応じて続きを取得します。 | `memory_get_core_profile()` / `memory_search()` |
| **2. 自動書き込み・重複排除** | 新しい好み、ADR、SOP、「これを覚えて」 | 同じ種類とスコープの変更や類似記憶を確認してから統合します。 | `memory_upsert(type, title, content)` |
| **3. 競合の淘汰** | 好みの変更や過去方針の撤回 | Supersedes 情報を付けて新版を保存したあと、選択した旧版をアクティブ一覧から外します。 | `memory_supersede(old_doc_id, ...)` |
| **4. Mac 停止時もスマホ利用** | Mac 電源オフ時に iPhone / ChatGPT Web から利用 | `HTTPS + Bearer Token` → Tailscale Funnel / Caddy（Let's Encrypt 443）→ クラウド OneMem → 選択した保存先 | `POST /memory-mcp`（定数時間認証） |

### AI 記憶ドキュメント判定・ルーティング構成図

![AI 記憶ドキュメント判定・ルーティング構成図](./docs/assets/memory-decision-flow.svg)

> **インタラクティブ判定デモ**: [docs/memory-decision-flow.html](./docs/memory-decision-flow.html?lang=ja) で3段階ゲート（**① 秘密情報遮断** → **② 長期価値・大容量ドキュメント分離** → **③ L0–L4 階層＆競合置換ルーティング**）を確認できます。

---

## 主な特徴

- **単一信頼源（SSOT）**: 1 つのストレージバックエンドが永続化と検索を一元化 —— **WeKnora**（Vector + BM25 ハイブリッド意味検索・上級者向け）またはローカル **SQLite**（FTS5 キーワード/CJK 部分文字列検索・設定不要）。
- **2 つのストレージバックエンド（`MEMORY_BACKEND`）**: `sqlite`（設定不要）/ `weknora`（未設定時の既定。既存環境は変更なし）。どちらのバックエンドでも16個の MCP ツールを利用できます。
- 同じ種類とスコープの変更や類似記憶を確認してから統合します。
- **5階層メモリモデル**: `[L0-Profile]`, `[L1-Pref]`, `[L2-ADR]`, `[L3-Project]`, `[L4-SOP]` プレフィックスで単一ナレッジベースを整理。
- **機密情報の検査**。保存前に一般的な API キー、トークン、秘密鍵、パスワードを検出します。
- **デュアルトランスポート**: ローカル `stdio` と 24時間稼働 `Streamable HTTP`（Bearer 認証・`/health` 対応）。
- **5言語対応（`zh` / `en` / `ko` / `ru` / `ja`）**: `.env` に `MEMORY_MCP_LANG=ja` を設定可能。

---

## ストレージバックエンドの選択

| | **SQLite（設定不要）** | **WeKnora（上級者向け）** |
| :--- | :--- | :--- |
| 向いている人 | 初めての方、単一端末、1 分で試したい | WeKnora を運用中／導入予定の方 |
| 必要なもの | なし | `WEKNORA_BASE_URL` / `WEKNORA_API_KEY` / `WEKNORA_KB_ID` |
| 検索 | FTS5 trigram キーワード / CJK 部分文字列（意味ベクトルなし） | Vector + BM25 ハイブリッド意味検索 |
| 複数端末での共有 | 既定は単一端末。共有するには HTTP サービスを 1 台のサーバーに配置し各クライアントをリモート接続 | 全クライアントを同じ WeKnora と MCP サービスに向ければ 1 つの記憶を共有 |

> [!NOTE]
> `memory.db` を iCloud / Dropbox で同期しないでください（破損・競合の恐れ）。`MEMORY_BACKEND` 未設定時は `weknora` として扱われます。

**どれを選ぶか迷ったら**、[オンラインのインストールウィザード](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ja)でバックエンドとデプロイ方式を選ぶと、インストールコマンド・`.env` プレビュー・クライアント設定が生成されます。

```bash
# どちらか一方を実行
bash ./install.sh --backend sqlite  --mode local
bash ./install.sh --backend weknora --mode docker --caddy
```

## ワンクリックデプロイ

### 方法 1: 対話型ワンクリックインストーラー（推奨）

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
bash ./install.sh
```

または `curl` によるワンライナー導入:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh)
```

### 方法 2: Docker Compose（24時間クラウド運用）

```bash
test -e .env || (umask 077 && cp .env.example .env)
# SQLite: MEMORY_BACKEND=sqlite, MEMORY_DB_PATH=/app/data/memory.db
# WeKnora: MEMORY_BACKEND=weknora, WEKNORA_BASE_URL, WEKNORA_API_KEY, WEKNORA_KB_ID
# HTTP: MEMORY_MCP_TOKEN, MEMORY_MCP_LANG=ja
docker compose up -d
# Caddy による自動 HTTPS を有効にする場合:
docker compose --profile caddy up -d
```

### 方法 3: クラウドワンクリックデプロイ（Render / Railway）

- **Render**: Blueprint としてリポジトリを取り込み（`render.yaml` 自動認識）。
- **Railway**: GitHub から直接デプロイ（`railway.json` + `deploy/Dockerfile`）。

### 方法 4: Linux `systemd` + Tailscale Funnel

```bash
bash ./install.sh --mode systemd
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 方法 5: ローカル `stdio`

```bash
bash ./install.sh --mode local
python3 src/server.py --check
python3 src/server.py
```

---

## 21 個の MCP ツール

| ツール | 用途 |
| :--- | :--- |
| `memory_get_core_profile`, `memory_read_core_profile`, `memory_list` | プロフィールの続きと一覧のページを読む |
| `memory_search`, `memory_stats`, `memory_upsert` | 記憶の検索・集計・保存 |
| `memory_merge_preview`, `memory_merge_commit`, `memory_supersede` | 統合のプレビューと確認 |
| `memory_get_project_brief`, `memory_read_active` | プロジェクトの要約と根拠となる原文を読む |
| `memory_review` | 読み取り専用のプロジェクトレポート |
| `memory_archive_preview`, `memory_archive_commit`, `memory_archive_list`, `memory_restore` | アーカイブのプレビュー・確定・閲覧・復元 |
| `memory_graph_retrieve` | 関係リンクをたどって同じプロジェクトの記憶を取得 |
| `memory_history_search`, `memory_read_history` | インポートした会話を検索・閲覧 |
| `memory_queue_generation`, `memory_generation_status` | バックグラウンドで要約を作成し結果を取得 |

`memory_review({"scope":"project-A"})` でレポートを生成します。90 日以上未更新の記憶は確認候補になります。`next_cursor` でページを進めると、同じプロジェクトと種類の記憶を前のページも含めて比較します。各比較でさかのぼるのは最大 1,000 件です。記憶を選び、プレビューを確認してからアーカイブや統合を確定します。

更新後に MCP を再接続し、`tools/list` に 21 個のツールが表示されることを確認してください。WeKnora の統合確定、アーカイブ、復元には専用のアーカイブ知識ベースが必要です。

---

## ドキュメント

- **ユーザーマニュアル**: [Markdown](./docs/USER_MANUAL.md) | [Word (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **インタラクティブ構成図**: [docs/memory-flow-interactive.html](./docs/memory-flow-interactive.html)
- **PRD / SPEC**: [PRD.md](./docs/PRD.md) | [SPEC.md](./docs/SPEC.md)

## ライセンス

[MIT](./LICENSE)

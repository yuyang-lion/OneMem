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

**外部依存ゼロ**（Python 3.9+ 標準ライブラリのみ）で動作する、マルチクライアント対応 AI 長期記憶 MCP サーバーです。クラウド上の **WeKnora** を単一信頼源（SSOT）兼ハイブリッド検索エンジンとして利用し、**Antigravity / Claude Desktop / Cursor / OpenCode / WorkBuddy / Paseo (Codex & Claude Code) / Gemini / Muse AI / DeepSeek Harness (dsh) / ChatGPT（Web・iOS）** 間で長期記憶をシームレスに共有します。

> **案内**：ストレージバックエンドは次のいずれかを選択します —— **SQLite**（設定不要・初めての方におすすめ・WeKnora 不要）または **WeKnora**（ハイブリッド意味検索。ご自身で構築、または組織提供の WeKnora サーバーが必要）。既存の WeKnora 環境は変更不要です。

---

## インタラクティブ構成図と 4 つの記憶フロー

![Memory Flow Interactive 構成図](./docs/assets/architecture-flow.svg)

![OneMem v2.1 プラグイン型デュアルバックエンド動的アーキテクチャ](./docs/assets/architecture-v2.1-flow.svg)

> **オンライン・インタラクティブデモ (GitHub Pages)**: [記憶フロー 4 シナリオ（5言語対応）](https://yuyang-lion.github.io/OneMem/memory-flow-interactive.html?lang=ja) | [AI 記憶判定・ルーティング](https://yuyang-lion.github.io/OneMem/memory-decision-flow.html?lang=ja)
>
> **インストールウィザード**: [SQLite(設定不要)か WeKnora を選んでコマンドを生成](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ja)

| シナリオ | トリガー | 処理フローと安全対策 | 主な呼び出し |
| :--- | :--- | :--- | :--- |
| **1. 自動読み込み** | 好みや過去プロジェクトに関する新規セッション | ローカル端末（`stdio` / API）→ Memory MCP v2.0 → WeKnora `<2ms` 内部直結で `[L0-Profile]` ＋ハイブリッド検索 | `memory_get_core_profile()` / `memory_search()` |
| **2. 自動書き込み・重複排除** | 新しい好み、ADR、SOP、「これを覚えて」 | 書き込み前に正規表現で秘密情報（`sk-*`, `ghp_*`, 秘密鍵, パスワード）を遮断 → 接頭辞付与 → 同名旧版を削除し保存 | `memory_upsert(type, title, content)` |
| **3. 競合の淘汰** | 好みの変更や過去方針の撤回 | `memory_list` で旧 `doc_id` を特定 → `DELETE` で旧版とベクトルを削除 → `Supersedes` 理由付きで新版を保存 | `memory_supersede(old_doc_id, ...)` |
| **4. Mac 停止時もスマホ利用** | Mac 電源オフ時に iPhone / ChatGPT Web から利用 | `HTTPS + Bearer Token` → Tailscale Funnel / Caddy（Let's Encrypt 443）→ クラウド `:3789` → WeKnora `127.0.0.1:8080` | `POST /memory-mcp`（定数時間認証） |

### AI 記憶ドキュメント判定・ルーティング構成図

![AI 記憶ドキュメント判定・ルーティング構成図](./docs/assets/memory-decision-flow.svg)

> **インタラクティブ判定デモ**: [docs/memory-decision-flow.html](./docs/memory-decision-flow.html?lang=ja) で3段階ゲート（**① 秘密情報遮断** → **② 長期価値・大容量ドキュメント分離** → **③ L0–L4 階層＆競合置換ルーティング**）を確認できます。

---

## 主な特徴

- **単一信頼源（SSOT）**: 1 つのストレージバックエンドが永続化と検索を一元化 —— **WeKnora**（Vector + BM25 ハイブリッド意味検索・上級者向け）またはローカル **SQLite**（FTS5 キーワード/CJK 部分文字列検索・設定不要）。
- **2 つのストレージバックエンド（`MEMORY_BACKEND`）**: `sqlite`（設定不要）/ `weknora`（未設定時の既定。既存環境は変更なし）。5 つの MCP ツールと安全ゲートは両バックエンドで同一に動作します。
- **先に書き込み、後で削除**: `memory_upsert` / `memory_supersede` は新しい文書を先に保存し、成功後に旧文書を削除します。書き込み失敗時も既存の記憶は保持されます。
- **5階層メモリモデル**: `[L0-Profile]`, `[L1-Pref]`, `[L2-ADR]`, `[L3-Project]`, `[L4-SOP]` プレフィックスで単一ナレッジベースを整理。
- **シークレット遮断と重複排除**: API キー・JWT・DB URI・Slack/Stripe トークン・パスワードの誤保存を防ぎ、先書き後削除による重複排除、1,000件上限を解除した動的ページング、旧決定の完全置換に対応。
- **デュアルトランスポート**: ローカル `stdio` と 24時間稼働 `Streamable HTTP`（Bearer 認証・`/health` 対応）。
- **5言語対応（`zh` / `en` / `ko` / `ru` / `ja`）**: `.env` に `MEMORY_MCP_LANG=ja` を設定可能。

---

## ストレージバックエンドの選択

| | **SQLite（設定不要）** | **WeKnora（上級者向け）** |
| :--- | :--- | :--- |
| 向いている人 | 初めての方、単一端末、1 分で試したい | WeKnora を運用中／導入予定の方 |
| 必要なもの | なし | `WEKNORA_BASE_URL` / `API_KEY` / `KB_ID` |
| 検索 | FTS5 trigram キーワード / CJK 部分文字列（意味ベクトルなし） | Vector + BM25 ハイブリッド意味検索 |
| 複数端末での共有 | 既定は単一端末。共有するには HTTP サービスを 1 台のサーバーに配置し各クライアントをリモート接続 | 全クライアントを同じ WeKnora と MCP サービスに向ければ 1 つの記憶を共有 |

> [!NOTE]
> `memory.db` を iCloud / Dropbox で同期しないでください（破損・競合の恐れ）。`MEMORY_BACKEND` 未設定時は `weknora` として扱われます。

**どれを選ぶか迷ったら**、[オンラインのインストールウィザード](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ja)でバックエンドとデプロイ方式を選ぶと、インストールコマンド・`.env` プレビュー・クライアント設定が生成されます。

```bash
# 非対話の例
./install.sh --backend sqlite  --mode local
./install.sh --backend weknora --mode docker --caddy
```

## ワンクリックデプロイ

### 方法 1: 対話型ワンクリックインストーラー（推奨）

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
./install.sh
```

または `curl` によるワンライナー導入:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh)
```

### 方法 2: Docker Compose（24時間クラウド運用）

```bash
cp .env.example .env && chmod 600 .env
# .env に WEKNORA_BASE_URL, WEKNORA_API_KEY, WEKNORA_KB_ID, MEMORY_MCP_TOKEN, MEMORY_MCP_LANG=ja を設定
docker compose up -d
# Caddy による自動 HTTPS を有効にする場合:
docker compose --profile caddy up -d
```

### 方法 3: クラウドワンクリックデプロイ（Render / Railway）

- **Render**: Blueprint としてリポジトリを取り込み（`render.yaml` 自動認識）。
- **Railway**: GitHub から直接デプロイ（`railway.json` + `deploy/Dockerfile`）。

### 方法 4: Linux `systemd` + Tailscale Funnel

```bash
./install.sh --mode systemd
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 方法 5: ローカル `stdio`

```bash
cp .env.example .env && chmod 600 .env
python3 src/server.py --check
python3 src/server.py
```

---

## 5つの MCP ツール

| ツール名 | 用途 |
| :--- | :--- |
| `memory_get_core_profile` | `[L0-Profile]` コアプロフィールとアクティブ記憶一覧を取得 |
| `memory_search` | WeKnora Vector + BM25 ハイブリッド検索（階層フィルタ対応） |
| `memory_upsert` | 秘密情報遮断＋プレフィックス正規化＋重複排除して保存 |
| `memory_supersede` | 古い `doc_id` を削除し、変更理由付きの最新版を保存 |
| `memory_list` | 保存済みアクティブ記憶の一覧表示（接頭辞フィルタ対応） |

---

## ドキュメント

- **ユーザーマニュアル**: [Markdown](./docs/USER_MANUAL.md) | [Word (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **インタラクティブ構成図**: [docs/memory-flow-interactive.html](./docs/memory-flow-interactive.html)
- **PRD / SPEC**: [PRD.md](./docs/PRD.md) | [SPEC.md](./docs/SPEC.md)

## ライセンス

[MIT](./LICENSE)

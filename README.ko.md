<div align="center">
  <img src="./docs/assets/logo.jpg" width="110" alt="OneMem Logo" />
  <h1>OneMem — 멀티 클라이언트 AI 장기 기억 MCP</h1>
</div>

<p align="center"><a href="https://yuyang-lion.github.io/OneMem/?lang=ko"><strong>🌐 공식 웹사이트</strong></a></p>

<p align="center">
  <a href="./README.md">简体中文</a> |
  <a href="./README.en.md">English</a> |
  <strong>한국어</strong> |
  <a href="./README.ru.md">Русский</a> |
  <a href="./README.ja.md">日本語</a>
</p>

[![CI](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml/badge.svg)](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib)-2ea44f)](#)
[![MCP Protocol](https://img.shields.io/badge/MCP-2024--11--05-6f42c1)](https://modelcontextprotocol.io/)

**한 클라이언트에서 기록한 결정을 다른 클라이언트에서 이어서 확인하세요.** OneMem은 Claude, Cursor, Codex, ChatGPT 등 MCP 클라이언트에서 프로젝트 요약과 원문, 변경 이력을 확인할 수 있는 장기 기억 서버입니다.

설치할 때 저장소를 하나만 선택합니다. **SQLite**는 WeKnora나 API 키 없이 오프라인으로 동작합니다. **WeKnora**는 기존 지식 베이스에 연결하며 설정에 따라 의미 검색과 모델 기반 재정렬을 지원합니다. 장애가 발생해도 저장소가 바뀌지 않습니다.

**1.1.0 미리보기**는 Windows, macOS, Linux의 x64 및 ARM64용 미서명 패키지에 Python을 포함합니다. 소스 설치 후 `python3 src/server.py --console`으로 기억 관계와 결정 이력을 조회하세요. 편집은 `--console-write`로 시작해 변경 사항을 확인한 뒤 적용합니다.

[설치 안내](docs/DESKTOP_INSTALL.md) · [관리 화면](https://yuyang-lion.github.io/OneMem/?lang=ko#console) · [정식 버전](https://github.com/yuyang-lion/OneMem/releases) · [이전 WeKnora 작업 기록 이전](docs/USER_MANUAL.md#升级旧版-weknora-操作回执)

---

## 동적 아키텍처 및 4대 핵심 메모리 흐름

![Memory Flow Interactive 아키텍처](./docs/assets/architecture-flow.svg)

![OneMem v2.1 플러그인형 이중 백엔드 동적 아키텍처](./docs/assets/architecture-v2.1-flow.svg)

> **온라인 인터랙티브 데모 (GitHub Pages)**: [메모리 흐름 4대 시나리오 (5개 언어)](https://yuyang-lion.github.io/OneMem/memory-flow-interactive.html?lang=ko) | [AI 기억 판별·라우팅](https://yuyang-lion.github.io/OneMem/memory-decision-flow.html?lang=ko)
>
> **설치 마법사**: [SQLite(무설정) 또는 WeKnora를 선택해 설치 명령 생성](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ko)

| 시나리오 | 트리거 조건 | 핵심 흐름 및 보안 장치 | 주요 호출 |
| :--- | :--- | :--- | :--- |
| **1. 자동 읽기** | 새 세션에서 선호나 과거 프로젝트 질문 | 새 대화에서 프로필 앞부분 최대 1,500자와 최근 목록 30개를 읽고 필요하면 다음 부분을 조회합니다. | `memory_get_core_profile()` / `memory_search()` |
| **2. 자동 쓰기·중복 제거** | 새 선호, ADR, SOP 또는 "기억해줘" 요청 | 같은 유형과 범위의 변경 및 유사 기록을 검토한 뒤 병합합니다. | `memory_upsert(type, title, content)` |
| **3. 충돌 폐기** | 선호 변경 또는 기존 기술 결정 철회 | Supersedes 설명을 포함한 새 결정을 먼저 저장하고 기존 기록을 활성 목록에서 제거합니다. | `memory_supersede(old_doc_id, ...)` |
| **4. Mac 꺼져도 모바일 사용** | Mac 전원 꺼짐 / 외출 중 iOS·ChatGPT 사용 | 원격 `HTTPS + Bearer Token` → Tailscale Funnel / Caddy(Let's Encrypt 443) → 클라우드 OneMem → 선택한 저장소 | `POST /memory-mcp` (상수 시간 인증) |

### AI 기억 문서 판별 및 라우팅 동적 아키텍처

![AI 기억 문서 판별 및 라우팅 아키텍처](./docs/assets/memory-decision-flow.svg)

> **인터랙티브 판별 데모**: [docs/memory-decision-flow.html](./docs/memory-decision-flow.html?lang=ko)에서 3단계 게이트(**① 민감 정보 차단** → **② 장기 가치·대용량 문서 분리** → **③ L0–L4 계층 및 충돌 폐기 라우팅**)를 단계별로 확인할 수 있습니다.

---

## 주요 기능

- **단일 진실 공급원(SSOT)**: 하나의 저장소 백엔드가 저장과 검색을 모두 처리합니다 — **WeKnora**(Vector + BM25 하이브리드 시맨틱 검색, 고급) 또는 로컬 **SQLite**(FTS5 키워드/CJK 부분 문자열 검색, 무설정).
- **이중 저장소 백엔드(`MEMORY_BACKEND`)**: `sqlite`(무설정) / `weknora`(미설정 시 기본값, 기존 배포 영향 없음). 두 백엔드 모두 21개의 MCP 도구를 제공합니다.
- 같은 유형과 범위의 변경 및 유사 기록을 검토한 뒤 병합을 확인합니다.
- **5계층 메모리 모델**: `[L0-Profile]`, `[L1-Pref]`, `[L2-ADR]`, `[L3-Project]`, `[L4-SOP]` 접두사로 단일 지식 베이스를 깔끔하게 계층화합니다.
- **민감 정보 차단**. 저장 전에 API 키, 토큰, 개인키와 비밀번호 형식을 검사합니다.
- **이중 전송 프로토콜**: 로컬 `stdio` + 24시간 클라우드 `Streamable HTTP`(Bearer Token 인증 + `/health`).
- **5개 언어 지원(`zh` / `en` / `ko` / `ru` / `ja`)**: `.env`에 `MEMORY_MCP_LANG=ko` 설정 시 프로필 제목과 대체 사유가 한국어로 생성됩니다.

---

## 저장소 백엔드 선택

| | **SQLite (무설정)** | **WeKnora (고급)** |
| :--- | :--- | :--- |
| 적합 대상 | 신규 사용자, 단일 기기, 1분 체험 | WeKnora를 운영 중이거나 배포할 사용자 |
| 필요 항목 | 없음 | `WEKNORA_BASE_URL` / `WEKNORA_API_KEY` / `WEKNORA_KB_ID` |
| 검색 | FTS5 trigram 키워드 / CJK 부분 문자열 (시맨틱 벡터 없음) | Vector + BM25 하이브리드 시맨틱 검색 |
| 다기기 공유 | 기본은 단일 기기. 기기 간 공유는 HTTP 서비스를 한 서버에 배포하고 각 클라이언트를 원격 연결 | 모든 클라이언트가 같은 WeKnora와 MCP 서비스를 사용하면 하나의 기억 공유 |

> [!NOTE]
> `memory.db`를 iCloud / Dropbox로 동기화하지 마세요(손상·충돌 위험). `MEMORY_BACKEND`가 설정되지 않으면 `weknora`로 처리됩니다.

**어떤 걸 고를지 모르겠다면?** [온라인 설치 마법사](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ko)에서 백엔드와 배포 방식을 선택하면 설치 명령, `.env` 미리보기, 클라이언트 설정을 생성해 줍니다.

```bash
# 아래 명령 중 하나만 실행
bash ./install.sh --backend sqlite  --mode local
bash ./install.sh --backend weknora --mode docker --caddy
```

## 원클릭 배포

### 방법 1: 대화형 원클릭 설치 스크립트 (권장)

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
bash ./install.sh
```

또는 한 줄 명령으로 원격 설치:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh)
```

### 방법 2: Docker Compose (24시간 서버)

```bash
test -e .env || (umask 077 && cp .env.example .env)
# SQLite: MEMORY_BACKEND=sqlite, MEMORY_DB_PATH=/app/data/memory.db
# WeKnora: MEMORY_BACKEND=weknora, WEKNORA_BASE_URL, WEKNORA_API_KEY, WEKNORA_KB_ID
# HTTP: MEMORY_MCP_TOKEN, MEMORY_MCP_LANG=ko
docker compose up -d
# Caddy 자동 HTTPS 사용 시:
docker compose --profile caddy up -d
```

### 방법 3: 클라우드 원클릭 배포 (Render / Railway)

- **Render**: `render.yaml` Blueprint로 바로 배포.
- **Railway**: GitHub 연동 시 `railway.json`과 `deploy/Dockerfile` 자동 인식.

### 방법 4: Linux `systemd` + Tailscale Funnel

```bash
bash ./install.sh --mode systemd
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 방법 5: 로컬 `stdio`

```bash
bash ./install.sh --mode local
python3 src/server.py --check
python3 src/server.py
```

---

## MCP 도구 21개

| 도구 | 용도 |
| :--- | :--- |
| `memory_get_core_profile`, `memory_read_core_profile`, `memory_list` | 프로필과 기록 목록을 페이지별로 읽기 |
| `memory_search`, `memory_stats`, `memory_upsert` | 기억 검색, 집계 및 저장 |
| `memory_merge_preview`, `memory_merge_commit`, `memory_supersede` | 병합 미리보기 및 확인 |
| `memory_get_project_brief`, `memory_read_active` | 프로젝트 요약과 근거 원문 읽기 |
| `memory_review` | 읽기 전용 프로젝트 보고서 생성 |
| `memory_archive_preview`, `memory_archive_commit`, `memory_archive_list`, `memory_restore` | 보관 미리보기, 확인, 조회 및 복원 |
| `memory_graph_retrieve` | 관계 링크를 따라 같은 프로젝트의 기억 조회 |
| `memory_history_search`, `memory_read_history` | 가져온 대화 검색 및 읽기 |
| `memory_queue_generation`, `memory_generation_status` | 백그라운드 요약 생성 요청 및 결과 확인 |

`memory_review({"scope":"project-A"})`로 보고서를 만듭니다. 90일 이상 갱신되지 않은 항목은 검토 대상으로 표시합니다. `next_cursor`로 다음 페이지를 읽으면 같은 프로젝트와 유형의 항목을 이전 페이지에서도 비교합니다. 이전 항목은 비교할 때마다 최대 1,000개까지 확인합니다. 항목을 선택한 다음 미리보기를 확인해야 보관하거나 병합합니다.

업데이트 후 MCP 연결을 새로 열고 `tools/list`에 도구 21개가 있는지 확인하세요. WeKnora의 확인된 병합, 보관 및 복원에는 별도 보관 지식 베이스가 필요합니다.

---

## 문서

- **사용자 매뉴얼**: [Markdown](./docs/USER_MANUAL.md) | [Word (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **인터랙티브 아키텍처**: [docs/memory-flow-interactive.html](./docs/memory-flow-interactive.html)
- **PRD / SPEC**: [PRD.md](./docs/PRD.md) | [SPEC.md](./docs/SPEC.md)

## 라이선스

[MIT](./LICENSE)

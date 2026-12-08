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

**외부 의존성이 전혀 없는**(순수 Python 3.9+ 표준 라이브러리) 멀티 클라이언트 AI 장기 기억 MCP 서버입니다. 클라우드 **WeKnora**를 단일 진실 공급원(SSOT)이자 하이브리드 시맨틱 검색 엔진으로 사용하여 **Antigravity / Claude Desktop / Cursor / OpenCode / WorkBuddy / Paseo (Codex & Claude Code) / Gemini / Muse AI / DeepSeek Harness (dsh) / ChatGPT (Web & iOS)** 전체에서 하나의 장기 기억을 공유합니다.

> **안내**: 저장소 백엔드는 둘 중 하나를 선택합니다 — **SQLite**(무설정, 신규 사용자 추천, WeKnora 불필요) 또는 **WeKnora**(하이브리드 시맨틱 검색, 직접 호스팅한 서버 또는 조직 제공 서버 필요). 기존 WeKnora 배포는 변경이 필요 없습니다.

---

## 동적 아키텍처 및 4대 핵심 메모리 흐름

![Memory Flow Interactive 아키텍처](./docs/assets/architecture-flow.svg)

![OneMem v2.1 플러그인형 이중 백엔드 동적 아키텍처](./docs/assets/architecture-v2.1-flow.svg)

> **온라인 인터랙티브 데모 (GitHub Pages)**: [메모리 흐름 4대 시나리오 (5개 언어)](https://yuyang-lion.github.io/OneMem/memory-flow-interactive.html?lang=ko) | [AI 기억 판별·라우팅](https://yuyang-lion.github.io/OneMem/memory-decision-flow.html?lang=ko)
>
> **설치 마법사**: [SQLite(무설정) 또는 WeKnora를 선택해 설치 명령 생성](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ko)

| 시나리오 | 트리거 조건 | 핵심 흐름 및 보안 장치 | 주요 호출 |
| :--- | :--- | :--- | :--- |
| **1. 자동 읽기** | 새 세션에서 선호나 과거 프로젝트 질문 | 로컬 클라이언트(`stdio` / API) → Memory MCP v2.0 → WeKnora `<2ms` 내부 통신으로 `[L0-Profile]` + 하이브리드 검색 | `memory_get_core_profile()` / `memory_search()` |
| **2. 자동 쓰기·중복 제거** | 새 선호, ADR, SOP 또는 "기억해줘" 요청 | 쓰기 전 정규식 민감 정보 차단(API 키/JWT/DB URI/개인키/비밀번호) → 접두사 자동 부여 → **먼저 쓰고 나중에 삭제** | `memory_upsert(type, title, content)` |
| **3. 충돌 폐기** | 선호 변경 또는 기존 기술 결정 철회 | `memory_list`로 구 `doc_id` 조회 → `DELETE`로 구 문서·벡터 삭제 → `Supersedes` 사유 포함 신버전 저장 | `memory_supersede(old_doc_id, ...)` |
| **4. Mac 꺼져도 모바일 사용** | Mac 전원 꺼짐 / 외출 중 iOS·ChatGPT 사용 | 원격 `HTTPS + Bearer Token` → Tailscale Funnel / Caddy(Let's Encrypt 443) → 클라우드 `:3789` → WeKnora `127.0.0.1:8080` | `POST /memory-mcp` (상수 시간 인증) |

### AI 기억 문서 판별 및 라우팅 동적 아키텍처

![AI 기억 문서 판별 및 라우팅 아키텍처](./docs/assets/memory-decision-flow.svg)

> **인터랙티브 판별 데모**: [docs/memory-decision-flow.html](./docs/memory-decision-flow.html?lang=ko)에서 3단계 게이트(**① 민감 정보 차단** → **② 장기 가치·대용량 문서 분리** → **③ L0–L4 계층 및 충돌 폐기 라우팅**)를 단계별로 확인할 수 있습니다.

---

## 주요 기능

- **단일 진실 공급원(SSOT)**: 하나의 저장소 백엔드가 저장과 검색을 모두 처리합니다 — **WeKnora**(Vector + BM25 하이브리드 시맨틱 검색, 고급) 또는 로컬 **SQLite**(FTS5 키워드/CJK 부분 문자열 검색, 무설정).
- **이중 저장소 백엔드(`MEMORY_BACKEND`)**: `sqlite`(무설정) / `weknora`(미설정 시 기본값, 기존 배포 영향 없음). 5개 MCP 도구와 보안 게이트는 두 백엔드에서 동일하게 동작합니다.
- **먼저 쓰고 나중에 삭제**: `memory_upsert` / `memory_supersede`는 새 문서를 먼저 저장한 뒤 이전 문서를 삭제하므로, 쓰기 실패 시 기존 기억이 보존됩니다.
- **5계층 메모리 모델**: `[L0-Profile]`, `[L1-Pref]`, `[L2-ADR]`, `[L3-Project]`, `[L4-SOP]` 접두사로 단일 지식 베이스를 깔끔하게 계층화합니다.
- **민감 정보 차단 및 중복 방지**: API 키/JWT/DB URI/Slack·Stripe 토큰/비밀번호 자동 차단, 먼저 쓰고 나중에 삭제하는 제목 기반 중복 제거, 1,000건 초과 동적 페이지네이션, 충돌 문서 폐기(`memory_supersede`)를 내장했습니다.
- **이중 전송 프로토콜**: 로컬 `stdio` + 24시간 클라우드 `Streamable HTTP`(Bearer Token 인증 + `/health`).
- **5개 언어 지원(`zh` / `en` / `ko` / `ru` / `ja`)**: `.env`에 `MEMORY_MCP_LANG=ko` 설정 시 프로필 제목과 대체 사유가 한국어로 생성됩니다.

---

## 저장소 백엔드 선택

| | **SQLite (무설정)** | **WeKnora (고급)** |
| :--- | :--- | :--- |
| 적합 대상 | 신규 사용자, 단일 기기, 1분 체험 | WeKnora를 운영 중이거나 배포할 사용자 |
| 필요 항목 | 없음 | `WEKNORA_BASE_URL` / `API_KEY` / `KB_ID` |
| 검색 | FTS5 trigram 키워드 / CJK 부분 문자열 (시맨틱 벡터 없음) | Vector + BM25 하이브리드 시맨틱 검색 |
| 다기기 공유 | 기본은 단일 기기. 기기 간 공유는 HTTP 서비스를 한 서버에 배포하고 각 클라이언트를 원격 연결 | 모든 클라이언트가 같은 WeKnora와 MCP 서비스를 사용하면 하나의 기억 공유 |

> [!NOTE]
> `memory.db`를 iCloud / Dropbox로 동기화하지 마세요(손상·충돌 위험). `MEMORY_BACKEND`가 설정되지 않으면 `weknora`로 처리됩니다.

**어떤 걸 고를지 모르겠다면?** [온라인 설치 마법사](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ko)에서 백엔드와 배포 방식을 선택하면 설치 명령, `.env` 미리보기, 클라이언트 설정을 생성해 줍니다.

```bash
# 비대화형 예시
./install.sh --backend sqlite  --mode local
./install.sh --backend weknora --mode docker --caddy
```

## 원클릭 배포

### 방법 1: 대화형 원클릭 설치 스크립트 (권장)

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
./install.sh
```

또는 한 줄 명령으로 원격 설치:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh)
```

### 방법 2: Docker Compose (24시간 서버)

```bash
cp .env.example .env && chmod 600 .env
# .env에 WEKNORA_BASE_URL, WEKNORA_API_KEY, WEKNORA_KB_ID, MEMORY_MCP_TOKEN, MEMORY_MCP_LANG=ko 입력
docker compose up -d
# Caddy 자동 HTTPS 사용 시:
docker compose --profile caddy up -d
```

### 방법 3: 클라우드 원클릭 배포 (Render / Railway)

- **Render**: `render.yaml` Blueprint로 바로 배포.
- **Railway**: GitHub 연동 시 `railway.json`과 `deploy/Dockerfile` 자동 인식.

### 방법 4: Linux `systemd` + Tailscale Funnel

```bash
./install.sh --mode systemd
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### 방법 5: 로컬 `stdio`

```bash
cp .env.example .env && chmod 600 .env
python3 src/server.py --check
python3 src/server.py
```

---

## 5대 MCP 도구

| 도구명 | 설명 |
| :--- | :--- |
| `memory_get_core_profile` | `[L0-Profile]` 핵심 프로필과 전체 활성 메모리 목록 로드 |
| `memory_search` | WeKnora Vector + BM25 하이브리드 시맨틱 검색 |
| `memory_upsert` | 민감 정보 차단 + 접두사 정규화 + 중복 제거 저장 |
| `memory_supersede` | 구 `doc_id` 삭제 후 변경 사유가 포함된 신버전 저장 |
| `memory_list` | 저장된 전체 활성 메모리 목록 조회(접두사 필터 지원) |

---

## 문서

- **사용자 매뉴얼**: [Markdown](./docs/USER_MANUAL.md) | [Word (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **인터랙티브 아키텍처**: [docs/memory-flow-interactive.html](./docs/memory-flow-interactive.html)
- **PRD / SPEC**: [PRD.md](./docs/PRD.md) | [SPEC.md](./docs/SPEC.md)

## 라이선스

[MIT](./LICENSE)

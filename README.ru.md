<div align="center">
  <img src="./docs/assets/logo.jpg" width="110" alt="OneMem Logo" />
  <h1>OneMem — Кроссплатформенная долгосрочная память ИИ (MCP)</h1>
</div>

<p align="center"><a href="https://yuyang-lion.github.io/OneMem/?lang=ru"><strong>🌐 Официальный сайт</strong></a></p>

<p align="center">
  <a href="./README.md">简体中文</a> |
  <a href="./README.en.md">English</a> |
  <a href="./README.ko.md">한국어</a> |
  <strong>Русский</strong> |
  <a href="./README.ja.md">日本語</a>
</p>

[![CI](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml/badge.svg)](https://github.com/yuyang-lion/OneMem/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib)-2ea44f)](#)
[![MCP Protocol](https://img.shields.io/badge/MCP-2024--11--05-6f42c1)](https://modelcontextprotocol.io/)

**Сохраните решение в одном клиенте MCP и продолжите работу в другом.** OneMem позволяет получать сводки проектов, проверять источники и историю решений в Claude, Cursor, Codex, ChatGPT и других клиентах MCP.

При установке выберите **одно хранилище**. SQLite работает локально без WeKnora и ключей API. WeKnora подключается к существующей базе знаний и поддерживает семантический поиск и повторное ранжирование при наличии модели. При сбое хранилище не меняется.

**Предварительная версия 1.1.0** включает пакеты без цифровой подписи со встроенным Python для Windows, macOS и Linux на x64 и ARM64. После установки из исходного кода запустите `python3 src/server.py --console` для просмотра связей и истории решений. Для редактирования с подтверждением запустите сервер с `--console-write`.

[Установка](docs/DESKTOP_INSTALL.md) · [Панель управления](https://yuyang-lion.github.io/OneMem/?lang=ru#console) · [Стабильные версии](https://github.com/yuyang-lion/OneMem/releases) · [Перенос журнала операций WeKnora](docs/USER_MANUAL.md#升级旧版-weknora-操作回执)

---

## Интерактивная архитектура и 4 сценария работы памяти

![Memory Flow Interactive Архитектура](./docs/assets/architecture-flow.svg)

![Динамическая архитектура OneMem v2.1 с двумя бэкендами](./docs/assets/architecture-v2.1-flow.svg)

> **Онлайн-демо (GitHub Pages)**: [Интерактивная архитектура (5 языков)](https://yuyang-lion.github.io/OneMem/memory-flow-interactive.html?lang=ru) | [Схема маршрутизации памяти AI](https://yuyang-lion.github.io/OneMem/memory-decision-flow.html?lang=ru)
>
> **Мастер установки**: [выберите SQLite (без настройки) или WeKnora и получите готовую команду](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ru)

| Сценарий | Триггер | Поток данных и защита | Основной вызов |
| :--- | :--- | :--- | :--- |
| **1. Авточтение** | Новая сессия с вопросом о предпочтениях или проектах | Новая сессия читает до 1 500 символов профиля и 30 недавних записей. Дальнейшее чтение выполняется по запросу. | `memory_get_core_profile()` / `memory_search()` |
| **2. Автозапись и дедуп** | Новое предпочтение, ADR, SOP или «запомни это» | Проверьте изменения и похожие записи одного типа и области перед объединением. | `memory_upsert(type, title, content)` |
| **3. Вытеснение конфликтов** | Смена предпочтений или пересмотр решения | Сохраните новое решение с пометкой Supersedes, затем удалите выбранную старую запись из активного списка. | `memory_supersede(old_doc_id, ...)` |
| **4. Мобильный доступ 24/7** | Mac выключен; работа с iOS / ChatGPT Web | `HTTPS + Bearer Token` → Tailscale Funnel / Caddy (Let's Encrypt 443) → Облако OneMem → выбранное хранилище | `POST /memory-mcp` (constant-time auth) |

### Динамическая схема принятия решений и маршрутизации памяти AI

![Схема принятия решений и маршрутизации памяти AI](./docs/assets/memory-decision-flow.svg)

> **Интерактивная демонстрация**: откройте [docs/memory-decision-flow.html](./docs/memory-decision-flow.html?lang=ru), чтобы увидеть 3 уровня фильтрации: **① Блокировка секретов** → **② Оценка долгосрочной ценности** (крупные PRD/мануалы остаются в GitHub; в `mem` попадают только краткие сводки `[L3-Project]`) → **③ Маршрутизация L0–L4** (`memory_upsert` / `memory_supersede`).

---

## Ключевые возможности

- **Единый источник истины (SSOT)**: одно хранилище отвечает и за запись, и за поиск — **WeKnora** (гибридный Vector + BM25, для продвинутых) или локальный **SQLite** (FTS5: ключевые слова / подстроки CJK, без настройки).
- **Два бэкенда хранения (`MEMORY_BACKEND`)**: `sqlite` (без настройки) / `weknora` (по умолчанию, существующие установки не меняются). Оба бэкенда предоставляют 21 инструмент MCP.
- Перед объединением проверьте изменения и похожие записи одного типа и области.
- **5-уровневая структура памяти**: автоматические префиксы `[L0-Profile]`, `[L1-Pref]`, `[L2-ADR]`, `[L3-Project]`, `[L4-SOP]`.
- **Проверка секретов** выявляет распространённые форматы ключей API, токенов, закрытых ключей и паролей до записи.
- **Двойной транспорт**: локальный `stdio` и облачный 24/7 `Streamable HTTP` с Bearer-авторизацией и `/health`.
- **Поддержка 5 языков (`zh` / `en` / `ko` / `ru` / `ja`)**: укажите `MEMORY_MCP_LANG=ru` в `.env`.

---

## Выбор хранилища

| | **SQLite (без настройки)** | **WeKnora (продвинутый)** |
| :--- | :--- | :--- |
| Подходит | Новичкам, один компьютер, проба за минуту | Тем, у кого есть или будет WeKnora |
| Требуется | Ничего | `WEKNORA_BASE_URL` / `WEKNORA_API_KEY` / `WEKNORA_KB_ID` |
| Поиск | FTS5 trigram: ключевые слова / подстроки CJK (без семантических векторов) | Гибридный семантический поиск Vector + BM25 |
| Несколько устройств | По умолчанию один компьютер; для общей памяти разверните HTTP-сервис на одном сервере и подключайте клиентов удалённо | Направьте всех клиентов на один WeKnora и один MCP-сервис |

> [!NOTE]
> Не синхронизируйте `memory.db` через iCloud / Dropbox — возможны повреждения и конфликты. Если `MEMORY_BACKEND` не задан, используется `weknora`.

**Не уверены, что выбрать?** Откройте [онлайн-мастер установки](https://yuyang-lion.github.io/OneMem/install-wizard.html?lang=ru): выберите хранилище и способ развёртывания — получите команду установки, предпросмотр `.env` и конфигурацию клиента.

```bash
# Выполните одну из команд
bash ./install.sh --backend sqlite  --mode local
bash ./install.sh --backend weknora --mode docker --caddy
```

## Развёртывание в один клик

### Способ 1: Интерактивный установщик (рекомендуется)

```bash
git clone https://github.com/yuyang-lion/OneMem.git
cd OneMem
bash ./install.sh
```

Или одной командой через `curl`:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/yuyang-lion/OneMem/main/install.sh)
```

### Способ 2: Docker Compose (сервер 24/7)

```bash
test -e .env || (umask 077 && cp .env.example .env)
# SQLite: MEMORY_BACKEND=sqlite, MEMORY_DB_PATH=/app/data/memory.db
# WeKnora: MEMORY_BACKEND=weknora, WEKNORA_BASE_URL, WEKNORA_API_KEY, WEKNORA_KB_ID
# HTTP: MEMORY_MCP_TOKEN, MEMORY_MCP_LANG=ru
docker compose up -d
# Или с автоматическим HTTPS через Caddy:
docker compose --profile caddy up -d
```

### Способ 3: Облачный деплой (Render / Railway)

- **Render**: импортируйте репозиторий как Blueprint (`render.yaml`).
- **Railway**: развёртывание напрямую из GitHub (`railway.json` + `deploy/Dockerfile`).

### Способ 4: Linux `systemd` + Tailscale Funnel

```bash
bash ./install.sh --mode systemd
tailscale funnel --bg --https=443 --set-path /memory-mcp http://127.0.0.1:3789
```

### Способ 5: Локальный `stdio`

```bash
bash ./install.sh --mode local
python3 src/server.py --check
python3 src/server.py
```

---

## 21 инструмент MCP

| Инструменты | Назначение |
| :--- | :--- |
| `memory_get_core_profile`, `memory_read_core_profile`, `memory_list` | Чтение профиля и страниц каталога |
| `memory_search`, `memory_stats`, `memory_upsert` | Поиск, подсчёт и сохранение памяти |
| `memory_merge_preview`, `memory_merge_commit`, `memory_supersede` | Предпросмотр и подтверждение объединения |
| `memory_get_project_brief`, `memory_read_active` | Сводка проекта и чтение исходных записей |
| `memory_review` | Отчёт по проекту без изменения данных |
| `memory_archive_preview`, `memory_archive_commit`, `memory_archive_list`, `memory_restore` | Предпросмотр, подтверждение, чтение и восстановление архива |
| `memory_graph_retrieve` | Поиск записей по явным связям внутри проекта |
| `memory_history_search`, `memory_read_history` | Поиск и чтение импортированных бесед |
| `memory_queue_generation`, `memory_generation_status` | Фоновая подготовка сводки и получение результата |

Создайте отчёт через `memory_review({"scope":"project-A"})`. Записи без изменений не менее 90 дней отмечаются для проверки. Используйте `next_cursor`, чтобы найти кандидатов на объединение среди записей одного проекта и типа на разных страницах. При каждом сравнении проверяется до 1 000 предыдущих записей каталога. Перед архивацией или объединением выберите записи и подтвердите предпросмотр.

После обновления переподключите MCP и проверьте, что `tools/list` возвращает 21 инструмент. Для подтверждённого объединения, архивации и восстановления в WeKnora требуется отдельная база знаний для архива.

---

## Документация

- **Руководство пользователя**: [Markdown](./docs/USER_MANUAL.md) | [Word (.docx)](./docs/Personal-Memory-MCP-User-Manual.docx)
- **Интерактивная архитектура**: [docs/memory-flow-interactive.html](./docs/memory-flow-interactive.html)
- **PRD / SPEC**: [PRD.md](./docs/PRD.md) | [SPEC.md](./docs/SPEC.md)

## Лицензия

[MIT](./LICENSE)

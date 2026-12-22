# Project Brief

## Customer Job

The client's own entries, quoted verbatim and in the client's own language. This file is
maintained by the factory from the wishlist and must not be edited by hand or translated -
it is the referent every later artifact is checked against.

1. Создать компактный веб-сервис «Инженерная доска замеров» (стек: Python 3.12, FastAPI, Uvicorn, pytest, без внешней БД — хранение в локальном SQLite файле /tmp/metrics.db). Реализовать всё в 1–2 компактных вертикальных задачах без лишней инфраструктуры:
   1. Эндпоинт GET /health возвращает HTTP 200 и JSON {"status": "ok"}.
   2. REST API для карточек замеров на инженерной доске: POST /api/measurements (поля: title, metric_value, unit, note; валидация непустого title и числового metric_value), GET /api/measurements (список всех замеров в порядке убывания создания + агрегаты count и avg_value), DELETE /api/measurements/{id} (удаление по id, HTTP 404 если запись не найдена).
   3. Русскоязычная HTML-страница на GET / с отображением доски замеров и формой добавления нового замера через fetch к /api/measurements.
   4. Полное покрытие тестами pytest (проверка /health, CRUD /api/measurements, валидации 422, 404 и рендера /), requirements.txt, самодостаточный Dockerfile и docker-compose.yml в корне репозитория с пробросом порта 8000:8000 для немедленного smoke-запуска в RuntimeLauncher.

2. [CONSOLIDATED WISHLIST — 1 source item(s)]
   1. Создать компактный веб-сервис «Инженерная доска замеров» (стек: Python 3.12, FastAPI, Uvicorn, pytest, без внешней БД — хранение в локальном SQLite файле /tmp/metrics.db). Реализовать всё в 1–2 компактных вертикальных задачах без лишней инфраструктуры:
   1. Эндпоинт GET /health возвращает HTTP 200 и JSON {"status": "ok"}.
   2. REST API для карточек замеров на инженерной доске: POST /api/measurements (поля: title, metric_value, unit, note; валидация непустого title и числового metric_value), GET /api/measurements (список всех замеров в порядке убывания создания + агрегаты count и avg_value), DELETE /api/measurements/{id} (удаление по id, HTTP 404 если запись не найдена).
   3. Русскоязычная HTML-страница на GET / с отображением доски замеров и формой добавления нового замера через fetch к /api/measurements.
   4. Полное покрытие тестами pytest (проверка /health, CRUD /api/measurements, валидации 422, 404 и рендера /), requirements.txt, самодостаточный Dockerfile и docker-compose.yml в корне репозитория с пробросом порта 8000:8000 для немедленного smoke-запуска в RuntimeLauncher.
   
   Lineage / Source Wishlists:
   - [id=3d38240e-6780-42cf-9a5c-2474a50b331b, source=client, createdAt=2026-12-22T17:54:37.054739Z]

---

Entries: 2. Anything this product claims - a page
heading, a filter, a capability - must trace to one of them or to a declared route.

---

## Runtime Contract & Architecture Boundary (ADR — e1c8c1f8)

- **Role:** `BARCAN-TAG-01` (Solution Architect)
- **Lineage Envelope:**
  - `rootWishlistId`: `e1c8c1f8-6f3e-4bbf-b1aa-c03f89e4b774`
  - `tocConstraintRef`: `BOOTSTRAP-ENVIRONMENT-BOUNDARY`
  - `briefSha256`: `cc971a03792e3cc1cd84c7ad2c3d9c67999a550359c7469c4dfd3e617ac7b902`
- **Status:** Accepted

### 1. Project Root & Repository Layout

- **Project Root:** `.` (repository root)
- **Existing Repository Files:** `.env.example`, `.github/workflows/ci.yml`, `README.md`, `docs/PROJECT_BRIEF.md`, `docs/architecture/bootstrap.md`
- **Target Code Placement (for implementation slices):**
  - `app/__init__.py` — Python package marker for the service.
  - `app/main.py` — FastAPI application entrypoint, HTTP route bindings (`GET /health`, `GET /`, `POST /api/measurements`, `GET /api/measurements`, `DELETE /api/measurements/{id}`), and startup schema initialization.
  - `app/domain.py` — Domain entity (`Measurement`), validation invariants (non-empty `title`, numeric `metric_value`, `unit`, optional `note`), and aggregate computation (`count`, `avg_value`). Business logic lives here rather than in thin route handlers.
  - `app/repository.py` — SQLite persistence boundary targeting `/tmp/metrics.db` by default (overridable via `METRICS_DB_PATH` environment variable for deterministic test isolation).
  - `app/templates/index.html` — Russian-language HTML UI rendered by `GET /` with client-side `fetch` calls to `/api/measurements`.
  - `tests/test_app.py` — `pytest` verification suite covering `/health`, CRUD `/api/measurements`, HTTP 422 validation, HTTP 404 on missing delete target, and `GET /` HTML rendering.
  - `requirements.txt` — Python 3.12 runtime and test dependencies (`fastapi`, `uvicorn`, `jinja2`, `pytest`, `httpx`).
  - `Dockerfile` — Self-contained Python 3.12 image running `uvicorn app.main:app --host 0.0.0.0 --port 8000`.
  - `docker-compose.yml` — Single service exposing port `8000:8000` for immediate smoke-launch in `RuntimeLauncher`.

### 2. Local Runtime Contract (Commands)

| Action | Command |
|---|---|
| **Install** | `python3 -m pip install -r requirements.txt` |
| **Run (Local)** | `uvicorn app.main:app --host 0.0.0.0 --port 8000` |
| **Run (Container / RuntimeLauncher)** | `docker compose up --build` |
| **Test** | `pytest -q` |
| **Smoke Check** | `curl -fsS http://localhost:8000/health` (expects HTTP 200 and `{"status": "ok"}`) |

### 3. Service & Context Boundaries

- **Bounded Context:** Single self-contained context `MeasurementBoard` («Инженерная доска замеров»). No external database server, no message broker, and no separate frontend build pipeline.
- **Backend Boundary (`app/`):** Owns FastAPI HTTP API, Pydantic schema validation, domain invariants (`app/domain.py`), and SQLite storage (`app/repository.py` -> `/tmp/metrics.db`).
- **Frontend Boundary (`app/templates/index.html`):** Server-rendered Russian HTML page served on `GET /`. No Node.js/npm toolchain or separate SPA directory. Browser JavaScript interacts exclusively with `/api/measurements` via `fetch`.
- **Storage Boundary:** Single SQLite file (`/tmp/metrics.db`, configurable via `METRICS_DB_PATH`) with one `measurements` table (`id`, `title`, `metric_value`, `unit`, `note`, `created_at`). No PII or authentication is in scope.

```mermaid
flowchart LR
    Browser["Browser (GET / Russian HTML + fetch)"] -->|"HTTP :8000"| Main["app/main.py (FastAPI Routes)"]
    Main --> Domain["app/domain.py (Measurement & Aggregates)"]
    Main --> Repo["app/repository.py (SQLite Repository)"]
    Repo --> DB[("SQLite /tmp/metrics.db")]
```

### 4. Epistemic Guardrails & Contract Invariants

- **`[ACP-011]` Schema & Contract Validation:** FastAPI/Pydantic models enforce non-empty `title`, numeric `metric_value`, `unit`, optional `note`, and return HTTP 422 on contract violation.
- **`[ACP-012]` Consumer-Driven Contract Tests:** `tests/test_app.py` verifies exact JSON shapes consumed by the `GET /` `fetch` client (`status`, `items`, `count`, `avg_value`, and HTTP 404/422 responses).
- **`[D003]` Rigid API Referent:** Route paths (`/health`, `/`, `/api/measurements`, `/api/measurements/{id}`) and JSON field names remain fixed across vertical slices.
- **`[D011]` Teleosemantic Feedback:** Every required path and command is declared above so downstream agents execute without guessing repository layout.
- **`[D013]` Supervenience Watch:** Every card, `count`, and `avg_value` rendered on `GET /` strictly supervenes on persisted rows in the `measurements` SQLite table.

### 5. Next Implementation Owners & Handoff

- **Primary Implementation Owner:** `BARCAN-TAG-09` (Vertical Slice Implementation — `app/`, `tests/test_app.py`, `requirements.txt`, `Dockerfile`, `docker-compose.yml`).
- **Contract Notification:** `BARCAN-TAG-02` notified to lock the OpenAPI/JSON schema for `/health` and `/api/measurements`.
- **Data Catalog Notification:** `BARCAN-TAG-08` notified of the `measurements` table in `/tmp/metrics.db`.
- **Security/PII Note:** `BARCAN-TAG-07` not triggered for this slice (no PII or authentication in the brief).

---

## Runtime Contract & Execution Boundary Confirmation (ADR — 27fa7e13)

- **Role:** `BARCAN-TAG-01` (Solution Architect)
- **Lineage Envelope:**
  - `rootWishlistId`: `27fa7e13-385a-4506-a373-703c6c3bf069`
  - `tocConstraintRef`: `BOOTSTRAP-ENVIRONMENT-BOUNDARY`
  - `briefSha256`: `cc971a03792e3cc1cd84c7ad2c3d9c67999a550359c7469c4dfd3e617ac7b902`
- **Status:** Accepted (reaffirms and extends ADR `e1c8c1f8` for EMS bootstrap execution)

### 1. Repository Execution Boundary & Code Placement

- **Project Root:** `.` (repository root)
- **Existing Tracked Files:** `.env.example`, `.github/workflows/ci.yml`, `README.md`, `docs/PROJECT_BRIEF.md`, `docs/architecture/bootstrap.md`
- **Where New Code Must Be Placed:**
  - **Backend Domain & API (`app/`):**
    - `app/__init__.py` — package initializer.
    - `app/domain.py` — rich domain entity `Measurement` (with UUID identity, non-empty `title`, finite numeric `metric_value`, `unit`, optional `note`, and UTC `created_at`) plus `MeasurementBoardSummary` aggregate logic (`count`, `avg_value`). Domain invariants live here, not in route handlers.
    - `app/repository.py` — SQLite persistence adapter targeting `/tmp/metrics.db` by default, overridable via `METRICS_DB_PATH` for isolated tests. Owns `measurements` table DDL and parameterized queries.
    - `app/main.py` — FastAPI application wiring `GET /health`, `GET /`, `POST /api/measurements`, `GET /api/measurements`, and `DELETE /api/measurements/{id}`.
  - **Frontend Boundary (`app/templates/`):**
    - `app/templates/index.html` — self-contained Russian-language HTML page served at `GET /` that renders the measurement board and submits/deletes records via browser `fetch` against `/api/measurements`. No separate SPA repo or Node.js build step.
  - **Test Boundary (`tests/`):**
    - `tests/test_app.py` — `pytest` suite using FastAPI `TestClient` (`httpx`) with isolated temporary SQLite DB (`METRICS_DB_PATH`) and injectable clock/ID generator for deterministic assertions.
  - **Runtime & Packaging (repository root):**
    - `requirements.txt` — pinned Python 3.12 dependencies (`fastapi`, `uvicorn`, `jinja2`, `pytest`, `httpx`).
    - `Dockerfile` — Python 3.12 container starting `uvicorn app.main:app --host 0.0.0.0 --port 8000`.
    - `docker-compose.yml` — single service exposing `8000:8000` for `RuntimeLauncher` smoke execution.

### 2. Local Runtime Contract

| Operation | Exact Command | Expected Outcome |
|---|---|---|
| **Install** | `python3 -m pip install -r requirements.txt` | Installs Python 3.12 runtime and test dependencies |
| **Run (Local)** | `uvicorn app.main:app --host 0.0.0.0 --port 8000` | Serves HTTP API and Russian HTML UI on port `8000` |
| **Run (Container)** | `docker compose up --build` | Builds image and binds `8000:8000` for `RuntimeLauncher` |
| **Test** | `pytest -q` | Executes `/health`, CRUD, `422`, `404`, and `GET /` tests |
| **Health Smoke** | `curl -fsS http://localhost:8000/health` | Returns HTTP `200` with `{"status": "ok"}` |

### 3. Bounded Context Map & C4 Component Boundary

- **Single Bounded Context:** `MeasurementBoard` («Инженерная доска замеров»). No external DBMS, no message queue, no separate frontend build pipeline.
- **Integration Points:**
  - `Browser UI (GET /)` -> `FastAPI HTTP API (/api/measurements)` via JSON over HTTP `:8000`.
  - `RuntimeLauncher` -> `FastAPI Health Endpoint (GET /health)` via HTTP `:8000`.
  - `app/main.py` -> `app/domain.py` (in-process domain validation & aggregation) and `app/repository.py` -> `SQLite (/tmp/metrics.db)`.

```mermaid
flowchart TD
    Launcher["RuntimeLauncher"] -->|"GET /health"| API["app/main.py (FastAPI)"]
    User["Browser (app/templates/index.html)"] -->|"GET / & fetch /api/measurements"| API
    API --> Domain["app/domain.py (Measurement & Aggregates)"]
    API --> Repo["app/repository.py (SQLite Adapter)"]
    Repo --> SQLite[("SQLite /tmp/metrics.db")]
```

### 4. Epistemic Guardrails & Verification Obligations

- **`[ACP-011]` Schema & Contract Validation:** Pydantic request/response schemas enforce non-empty `title`, numeric `metric_value`, `unit`, and optional `note`, returning HTTP `422` on invalid payloads.
- **`[ACP-012]` Consumer-Driven Contract Tests:** `tests/test_app.py` locks the exact JSON contract consumed by `app/templates/index.html` (`items`, `count`, `avg_value`, HTTP `201`/`200`/`404`/`422`).
- **`[D003]` Rigid API Referent:** Endpoint paths (`/health`, `/`, `/api/measurements`, `/api/measurements/{id}`) and JSON field names remain invariant across slices.
- **`[D011]` Teleosemantic Feedback:** Explicit paths and commands above eliminate ambiguity for downstream agents and prevent misplaced files or ungrounded infrastructure.
- **`[D013]` Supervenience Watch:** Every measurement card, `count`, and `avg_value` shown in `GET /` strictly supervenes on rows persisted in the `measurements` table of `/tmp/metrics.db`.

### 5. Handoff & Role Notifications

- **Next Implementation Owner:** `BARCAN-TAG-09` (implements `app/`, `tests/test_app.py`, `requirements.txt`, `Dockerfile`, and `docker-compose.yml` against this contract).
- **API Contract Owner (`BARCAN-TAG-02`):** Notified to formalize OpenAPI/JSON contract checks for `/health` and `/api/measurements`.
- **Data Catalog Owner (`BARCAN-TAG-08`):** Notified of the `measurements` table schema in `/tmp/metrics.db`.
- **Security/PII Owner (`BARCAN-TAG-07`):** Not triggered (no PII or authentication in scope).

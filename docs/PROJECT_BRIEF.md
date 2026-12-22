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

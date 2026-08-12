# Project Rules

## Структура
- `backend/` — Python API (отдельный репозиторий)
- `frontend/` — JavaScript/TypeScript приложение (отдельный репозиторий)

## Workflow
1. Всегда начинай с `@orchestrator` для анализа и планирования.
2. Orchestrator создаёт план в `.opencode/plans/` и сохраняет контекст в Obsidian через obsidian-second-brain skill (путь к vault skill знает сам).
3. После утверждения плана вызывай `@python-expert` или `@js-expert`.
4. Sub-agents строго следуют плану и не выходят за рамки задачи.

## Код-стайл
- Python: PEP 8, Black, Ruff, mypy strict
- JS/TS: ESLint, Prettier, strict TypeScript

## Тесты
- Каждый PR должен содержать тесты.
- Покрытие не ниже 80% для нового кода.

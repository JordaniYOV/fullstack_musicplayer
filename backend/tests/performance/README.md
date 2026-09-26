# Locust: batch play events

Все команды выполняются из `backend` в рабочем Python-окружении:

```powershell
python -m pip install -r requirements/performance.txt
python -m locust -f tests/performance/locustfile.py --host http://localhost:8000
```

Интерфейс Locust: http://localhost:8089. Пример запуска без UI:

```powershell
python -m locust -f tests/performance/locustfile.py --host http://localhost:8000 --headless -u 50 -r 5 -t 2m --play-batch-size 10 --track-limit 10000 --csv play-events
```

`--play-batch-size`: 1–100 событий в запросе, по умолчанию 10.
`--track-limit`: максимум загружаемых треков, по умолчанию 10000.
`--api-prefix /api`: если reverse proxy добавляет `/api`; при прямом доступе
к FastAPI префикс пустой.

Подключение использует `settings.ASYNC_DB_URL`, как `app/core/db.py` и
`app/api/deps.py`. Настройте `ASYNC_DB_URL` через переменную окружения или
`backend/.env` на ту же БД, с которой работает выбранный HTTP-сервер.
Значение по умолчанию в конфигурации — локальная БД, не адрес prod.

Перед началом нагрузки каждый worker один раз читает только `track.id` и
`track.duration_sec` через PostgreSQL-транзакцию `READ ONLY`, затем закрывает
соединение. При пустом каталоге пользователи не запускаются. Pytest-фикстуры
`prod_db_session` и `prod_tracks` используют тот же код; pytest-фикстуры сами
по себе не выполняются в Locust.

Каждый виртуальный пользователь регистрируется через `POST /signup`, входит
через `POST /auth/login/access-token` с form data и отправляет
`PUT /auth/charts/playevent` с паузой 1–3 секунды между batch-запросами.
События содержат новые UUID, случайные реальные треки, длительность в пределах
длины трека и лимита API, текущее UTC-время. `completed` соответствует полному
прослушиванию. При 401/403 выполняется повторный вход для следующих запросов.
HTTP 202 проверяется по результатам событий: `failed`, `rejected`, пропавшие
или чужие события учитываются как ошибки. `queued` означает подтверждение
очереди; этот сценарий не измеряет последующее сохранение Kafka consumer.

Запуск нагрузки создаёт пользователей и play events в выбранном окружении;
автоматического удаления нет. Только чтение каталога выполняется read-only.

Проверка сценария без сети и prod-БД:

```powershell
$env:LOCUST_SKIP_MONKEY_PATCH = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
python -m pytest --confcutdir=tests/performance tests/performance -q
Remove-Item Env:LOCUST_SKIP_MONKEY_PATCH
Remove-Item Env:PYTEST_DISABLE_PLUGIN_AUTOLOAD
```

`--confcutdir` исключает родительские фикстуры `tests/conftest.py`, которые
создают и удаляют таблицы тестовой БД.

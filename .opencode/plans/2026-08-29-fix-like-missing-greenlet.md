# План: Фикс like-флоу — MissingGreenlet + соседние баги

## Контекст
POST /me/tracks/{id}/like падает: sqlalchemy.exc.MissingGreenlet.
Причина: like_track обращается к relationship-коллекциям НЕзагруженных persistent-объектов
в async-контексте (lazy load вне greenlet). Тесты этого не ловят: фикстура создаёт User через
session.add (коллекция инициализирована в памяти), а реальный роут грузит User через select
(коллекция не загружена -> lazy load -> MissingGreenlet).

## Затронутые компоненты
- backend/app/core/services/like.py (like_track, get_liked_tracks, is_track_liked)
- backend/app/models/tracks.py (UserLikedTrack.added_at, DailyTop.chart_date)
- backend/app/api/routes/auth/library.py (get_liked_tracks роут)
- backend/tests/services/test_like.py (устаревшие ассерты на user.liked_songs)

## Баги и фиксы
1. [BUG MissingGreenlet] like.py:51-58 — UserLikedTrack(user=user, track=track) +
   user.user_liked_link.append(user_liked) триггерят lazy load коллекций
   user_liked_link/liked_by_link. Фикс: создавать UserLikedTrack ТОЛЬКО с FK
   (user_id, track_id), session.add, БЕЗ relationship-kwargs и БЕЗ append;
   убрать лишний session.add(user)
2. [BUG нет dup-check] like_track не проверяет существующий лайк -> повторный лайк =
   IntegrityError 500 вместо ValueError 409 (задокументировано в docstring).
   Фикс: select UserLikedTrack по (user_id, track_id) -> raise ValueError
3. [BUG datetime] tracks.py:18 — default_factory=datetime.utcnow() ВЫЗЫВАЕТСЯ при импорте:
   либо TypeError при инстанцировании, либо одна и та же метка у всех строк
   (ломает сортировку added_at и курсор). Фикс: default_factory=datetime.now (callable,
   консистентно с Track.created_at)
4. [BUG тот же паттерн] tracks.py:87 — DailyTop.chart_date: default_factory=date.today()
   -> date.today
5. [BUG AttributeError] like.py:139 — result.scalars.all() -> result.scalars().all()
6. [BUG несуществующая колонка] like.py курсор-пагинация: UserLikedTrack.created_at не
   существует -> added_at (2 места в where + last.created_at -> last.added_at в next_cursor)
7. [BUG контракт] роут library.py get_liked_tracks итерирует результат сервиса как список
   Track, но сервис возвращает dict {items: [{track, liked_at}], next_cursor, has_more}
   -> итерация по ключам dict -> AttributeError. Фикс: распаковать result[items],
   брать item[track]
8. [BUG AttributeError] like.py:175 is_track_liked — user.liked_songs не существует
   на модели User -> переписать на select UserLikedTrack по (user_id, track_id)

## Тесты
- [ ] Обновить test_like.py: ассерты user.liked_songs -> проверка таблицы UserLikedTrack
- [ ] Регрессионный тест MissingGreenlet: User загружается через SELECT (не add) -> like_track
- [ ] pytest tests/services/test_like.py — зелёный
- [ ] Ручной smoke: POST like x2 (второй -> 409), GET /me/tracks/liked -> список

## Критерии приёмки
- [ ] POST /me/tracks/{id}/like — 200, повторный — 409, без MissingGreenlet
- [ ] GET /me/tracks/liked — 200 с реальными треками
- [ ] added_at у каждой строки свой (не время импорта модуля)
- [ ] pytest test_like.py зелёный

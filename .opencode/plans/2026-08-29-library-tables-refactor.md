# План: Albums saves + Creator follows на таблицах AlbumUserLike / CreatorUserLike

## Контекст
Пользователь добавил две таблицы-связки в models и просит перевести сервисные функции и роуты library на них:
- `backend/app/models/albums.py` → `AlbumUserLike` (PK user_id+album_id, added_at, Index idx_user_album_added; relationships user/album)
- `backend/app/models/creator.py` → `CreatorUserLike` (PK user_id+creator_id, added_at, Index idx_user_creator_added)
- Сервис: `backend/app/core/services/like.py` (LikeService)

Текущее состояние:
- `like_album` уже частично на таблице (dup-check → ValueError, insert AlbumUserLike(user_id, album_id), update Album.added_count) — оставить, но убрать лишний `_get_user_and_album` (достаточно проверить существование Album; сам user не нужен — известен user_id).
- `unlike_album` СЛОМАН: пишет в несуществующее поле `user.liked_albums` (JSON). Переписать на delete по AlbumUserLike + decrement added_count; не сохранён → ошибка (как unlike_track: NotLiked → 404 на роуте).
- `follow_creator`/`unfollow_creator` НЕ пишут в CreatorUserLike — только счётчик followers. Повторный follow = PK-конфликт (500). Нужно: dup-check (ValueError → 409), insert/delete записи в CreatorUserLike, инкремент/декремент followers (с clamp >= 0 — уже есть через where followers > 0), commit.
- `get_liked_albums` — offset-пагинация из JSON-поля. Переписать на AlbumUserLike: order_by added_at DESC + album_id DESC, limit+1, курсор "added_at.isoformat()__album_id" (точно как get_liked_tracks), selectinload(AlbumUserLike.album), вернуть dict {"items": [{"album", "saved_at"}], "next_cursor", "has_more"}.
- НОВОЕ: `get_followed_creators` по аналогии (CreatorUserLike → CreatorProfile, курсор), вернуть dict {"items": [{"creator", "followed_at"}], ...}.

## Затронутые компоненты
- backend/app/core/services/like.py — main work
- backend/app/api/routes/auth/library.py — роуты
- backend/tests/services/test_like.py — обновление тестов

## Шаги реализации

### 1. like.py — сервис
- [ ] `like_album`: заменить `_get_user_and_album` на прямую проверку `select(Album).where(Album.id == album_id)` (user не нужен); остальное (dup-check ValueError, insert, added_count+1, commit, logger) — уже корректно.
- [ ] `unlike_album`: переписать по образцу unlike_track:
  1. Проверить существование Album (select) → None → return False
  2. `delete(AlbumUserLike).where(user_id, album_id)` → rowcount == 0 → `raise NotSaved` (или ValueError с текстом "not saved"; консистентнее — новый AppError NotSaved(user_id, album_id) в core/errors.py, роут мапит в 404)
  3. update Album.added_count - 1 (только если > 0: where added_count > 0)
  4. commit
- [ ] `get_liked_albums`: переписать на курсорную пагинацию (копия паттерна get_liked_tracks):
  - select(AlbumUserLike).where(user_id) order_by(added_at DESC, album_id DESC) limit+1, selectinload(AlbumUserLike.album)
  - cursor: f"{last.added_at.isoformat()}__{last.album_id}"
  - return {"items": [{"album": item.album, "saved_at": item.added_at}], "next_cursor", "has_more"}
- [ ] `follow_creator(user_id, creator_id)`:
  1. _get_creator → None → return False
  2. dup-check: select(CreatorUserLike).where(user_id, creator_id) → есть → raise ValueError("... already following ...")
  3. insert CreatorUserLike(user_id=..., creator_id=...) + session.add (НЕ relationship-kwargs — тот же MissingGreenlet-паттерн, что был на треках!)
  4. update CreatorProfile.followers + 1
  5. commit + logger
- [ ] `unfollow_creator`:
  1. _get_creator → None → return False
  2. delete(CreatorUserLike).where(user_id, creator_id) → rowcount == 0 → raise NotFollowing (или ValueError)
  3. update CreatorProfile.followers - 1 where followers > 0 (clamp уже есть)
  4. commit + logger
- [ ] НОВЫЙ `get_followed_creators(user_id, limit=20, cursor=None)`: select(CreatorUserLike) order_by(added_at DESC, creator_id DESC), selectinload(CreatorUserLike.creator), курсор added_at__creator_id, return dict {"items": [{"creator", "followed_at"}], ...}
- [ ] Почистить импорты: AlbumUserLike уже импортирован; добавить CreatorUserLike из app.models.creator; удалить ненужное (update остаётся, selectinload остаётся).

### 2. core/errors.py
- [ ] Добавить `class NotSaved(AppError)` и `class NotFollowing(AppError)` по образцу NotLiked (404 через глобальный хендлер — проверить, что NotLiked → 404; если глобальный хендлер отдаёт status_code из AppError, поставить 404).

### 3. library.py — роуты
- [ ] `unsave_album`: except ValueError/NotSaved → 404 "Album not saved" (сейчас 400); при ok=False → 404 "Album not found". Ответ Message "Album removed from library".
- [ ] `get_saved_albums`: распаковка dict: `for item in result["items"] for a in [item["album"]]`; проброс limit/cursor query-параметров (опционально: `limit: int = 20, cursor: str | None = None` — минимум не сломать контракт).
- [ ] `follow_artist`: + except ValueError → 409 (dup-check).
- [ ] `unfollow_artist`: + except NotFollowing/ValueError → 404; ответ Message.
- [ ] НОВЫЙ `GET /me/creators/followed` → response_model=list[CreatorSearchResult]: распаковка dict, маппинг CreatorProfile → CreatorSearchResult (id, name, bio, verified, monthly_listeners, followers).
- [ ] Мёртвый импорт `from psycopg import IntegrityError` и соответствующий except в like_track — удалить (SQLAlchemy оборачивает в sqlalchemy.exc.IntegrityError, хендлер мёртвый; dup-check уже ловит дубли через ValueError).
- [ ] Обновить docstring модуля: добавить GET /me/creators/followed.

### 4. test_like.py
- [ ] Фикстура user: убрать `liked_albums=[]` (поля больше нет — сейчас тесты album, возможно, падают из-за него... ПРОВЕРИТЬ: в users.py поля liked_albums НЕТ; фикстура передаст лишний kwarg → TypeError. Удалить обязательно.)
- [ ] `test_like_album_success` / `test_unlike_album_success`: ассерты на таблицу AlbumUserLike (select → scalar_one_or_none), НЕ на user.liked_albums.
- [ ] `test_like_album_duplicate_raises`: match "already saved" — сверить с фактическим текстом ValueError в like_album ("already added") — выровнять тексты (поменять сообщение сервиса на "already saved" или матч в тесте).
- [ ] `test_unlike_album_not_saved_raises`: ValueError → NotSaved.
- [ ] `get_liked_albums`: тесты под dict-контракт + пагинация по курсору (по образцу get_liked_tracks_pagination). Понадобится >1 альбома: расширить фикстуру album → сделать factory-фикстуру или создавать 2-3 альбома в тесте.
- [ ] follow/unfollow: + тесты на записи CreatorUserLike (после follow — запись есть; после unfollow — нет), dup-follow → ValueError, unfollow не-подписанного → NotFollowing.
- [ ] get_followed_creators: пусто / порядок / пагинация.
- [ ] Регрессионный тест (по образцу persistent-user greenlet-теста): follow_creator с fresh-select User — не должно быть MissingGreenlet.

## Тесты
- [ ] `backend\.venv\Scripts\python.exe -m pytest tests/services/test_like.py -x -q` — все зелёные
- [ ] Grep-проверки: 0 совпадений `user.liked_albums` (сервис/роуты), 0 `followers + 1` без записи в CreatorUserLike рядом

## Критерии приёмки
- [ ] Все 4 группы операций (like/unlike/list albums, follow/unfollow/list creators) пишут/читают таблицы AlbumUserLike / CreatorUserLike
- [ ] Повторный save/follow → 409; unfollow/save несуществующего → 404
- [ ] Пагинация get_liked_albums и get_followed_creators — курсорная, контракт dict {items, next_cursor, has_more}
- [ ] Никаких relationship-kwargs / collection.append (MissingGreenlet-безопасно)
- [ ] pytest tests/services/test_like.py — 0 failed
- [ ] БЕЗ миграций БД: таблицы уже описаны в models (user создаёт alembic сам, если нужно)
- [ ] Не трогать: models/*, test_library.py, фронтенд

## Примечания
- ВАЖНО: fixed паттерн — НЕ использовать relationship-kwargs при создании AlbumUserLike/CreatorUserLike (MissingGreenlet, урок треков 2026-08-29)
- Текст ошибки like_album сейчас "already added", тест ждёт "already saved" — выровнять
- Не забыть: PowerShell here-strings за ОДИН вызов; CRLF/LF сохранять родные; pytest через backend\.venv\Scripts\python.exe -m pytest

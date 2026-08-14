# План: Исправление pre-existing багов (импорты, имена полей, несоответствия artist→creator)

## Контекст
После Фазы 3 логирования обнаружены pre-existing баги: 4 тестовых файла не собираются из-за устаревших импортов (`app.models.artists` не существует), `UserCreate` импортируется не оттуда, `ENTITY_ARTIST` переименован в `ENTITY_CREATOR`. Также `app/api/deps.py` использует несуществующие `UserRole.Artist` и `artist_profile`. При детальном анализе выявлен каскад связанных багов в сервисах и роутах.

## Затронутые компоненты

### Код (backend/app/)
- `app/api/deps.py` — UserRole.Artist/ARTIST → CREATOR, artist_profile → creator_profile
- `app/core/services/like.py` — _get_artist → _get_creator, user.albums → user.liked_albums, artist_id → creator_id в логах
- `app/core/services/search.py` — creator=t.artist → t.creator, creator_name=a.artist_name → a.creator_name, переменные creator/artists, total_artists
- `app/schemas/search.py` — поле creator → creators, total_artists → total_creators
- `app/api/routes/auth/library.py` — artist=t.artist → t.creator, artist_name → creator_name, follow_artist → follow_creator, unfollow_artist → unfollow_creator

### Тесты (backend/tests/)
- `tests/conftest.py` — sample_tracks_data: "artist" → "creator"
- `tests/api/routes/test_library.py` — Artist → CreatorProfile, поля
- `tests/api/routes/test_search.py` — Artist → CreatorProfile, body["artists"] → body["creators"]
- `tests/services/test_search.py` — ENTITY_ARTIST → ENTITY_CREATOR, Artist → CreatorProfile
- `tests/services/test_like.py` — UserCreate импорт, Artist → CreatorProfile, follow_artist → follow_creator, user.albums → user.liked_albums

## Шаги реализации

### 1. app/api/deps.py
- [ ] Строка 122: `UserRole.Artist` → `UserRole.CREATOR`
- [ ] Строка 122: `current_user.artist_profile` → `current_user.creator_profile`
- [ ] Строка 135: `UserRole.ARTIST` → `UserRole.CREATOR`
- [ ] Строка 135: `current_user.artist_profile.artist_verified` → `current_user.creator_profile.verified`

### 2. app/core/services/like.py
- [ ] Строки 289, 315: `self._get_artist(creator_id)` → `self._get_creator(creator_id)`
- [ ] Строка 329: `str(artist_id)` → `str(creator_id)` (переменная artist_id не определена)
- [ ] Строки 193, 200, 218, 241, 248: `user.albums` → `user.liked_albums` (поле User называется liked_albums)

### 3. app/schemas/search.py
- [ ] Поле `creator: list[CreatorSearchResult]` → `creators: list[CreatorSearchResult]`
- [ ] Поле `total_artists: int` → `total_creators: int`

### 4. app/core/services/search.py
- [ ] Строка 91: `artists: list[CreatorSearchResult] = []` → `creators: list[CreatorSearchResult] = []`
- [ ] Строка 100: `creator = await self._search_creators(...)` → `creators = await self._search_creators(...)` (и убрать условие или инициализировать `creators = []` до if)
- [ ] Строка 106: `creator=creator` → `creators=creators`
- [ ] Строка 109: `total_artists=len(artists)` → `total_creators=len(creators)`
- [ ] Строка 155: `creator=t.artist` → `creator=t.creator` (у Track поле `creator`, не `artist`)
- [ ] Строка 197: `creator_name=a.artist_name` → `creator_name=a.creator_name` (у Album поле `creator_name`)

### 5. app/api/routes/auth/library.py
- [ ] Строка 98: `artist=t.artist` → `creator=t.creator`
- [ ] Строка 188: `artist_name=a.artist_name` → `creator_name=a.creator_name`
- [ ] Строка 209: `_svc(session).follow_artist(...)` → `_svc(session).follow_creator(user_id=..., creator_id=artist_id)`
- [ ] Строка 228: `_svc(session).unfollow_artist(...)` → `_svc(session).unfollow_creator(user_id=..., creator_id=artist_id)`

### 6. tests/conftest.py
- [ ] Строки 230-234: `sample_tracks_data` — ключ `"artist"` → `"creator"` (поле Track называется `creator`)

### 7. tests/api/routes/test_library.py
- [ ] Строка 21: `from app.models.artists import Artist` → `from app.models.users import CreatorProfile, User`
- [ ] Fixture `db_artist` (48-60): создать `User` затем `CreatorProfile` (требует user_id, hashed_password, name). Убрать photo/image_type (нет таких полей). Поля: name, hashed_password, verified, monthly_listeners, followers, user_id
- [ ] Fixture `db_album` (63-80): `artist_name` → `creator_name`, `artist_id` → `creator_id`
- [ ] Строка 291: `from app.models.artists import Artist as ArtistModel` → `from app.models.users import CreatorProfile`
- [ ] Строка 294: `select(ArtistModel).where(ArtistModel.id...)` → `select(CreatorProfile).where(CreatorProfile.id...)`

### 8. tests/api/routes/test_search.py
- [ ] Строка 13: `from app.models.artists import Artist` → `from app.models.users import CreatorProfile, User`
- [ ] Fixture `search_artist` (19-32): создать `CreatorProfile` (с User и hashed_password)
- [ ] Fixture `search_album` (35-52): `artist_name` → `creator_name`, `artist_id` → `creator_id`
- [ ] Строки 78, 141, 147: `body["artists"]` → `body["creators"]`
- [ ] Строки 80, 141: `body["total_artists"]` → `body["total_creators"]`
- [ ] Строки 142, 149: `a["name"]` — оставить (CreatorProfile имеет поле name)

### 9. tests/services/test_search.py
- [ ] Строка 16: `ENTITY_ARTIST` → `ENTITY_CREATOR`
- [ ] Строка 17: `from app.models.artists import Artist` → `from app.models.users import CreatorProfile, User`
- [ ] Fixture `artist_fixture` (30-43): создать `CreatorProfile`
- [ ] Fixture `album_fixture` (46-64): `artist_name` → `creator_name`, `artist_id` → `creator_id`
- [ ] Все `ENTITY_ARTIST` → `ENTITY_CREATOR` (строки 70, 166, 173, 178, 201, 213, 251, 257, 263)
- [ ] Все `result.artists` → `result.creators` (строки 167, 168, 179, 180, 181, 191, 204, 214)
- [ ] `result.total_artists` → `result.total_creators` (строки 167, 173)

### 10. tests/services/test_like.py
- [ ] Строка 16: `from app.models.users import User, UserCreate` → `from app.models.users import User` (UserCreate не используется)
- [ ] Строка 17: `from app.models.artists import Artist` → `from app.models.users import CreatorProfile`
- [ ] Fixture `user` (27-40): убрать `full_name`, `is_superuser`, `albums`; добавить `liked_albums=[]`
- [ ] Fixture `artist` (44-57): создать `CreatorProfile` (с user_id и hashed_password)
- [ ] Fixture `album` (61-78): `artist_name` → `creator_name`, `artist_id` → `creator_id`
- [ ] Строки 240-266: `svc.follow_artist` → `svc.follow_creator`, `svc.unfollow_artist` → `svc.unfollow_creator`
- [ ] Строки 245, 258, 274: `select(Artist)` → `select(CreatorProfile)`
- [ ] Строки 203, 218: `user.albums` → `user.liked_albums`

## Тесты
- [ ] `python -m py_compile` для всех изменённых файлов
- [ ] `pytest --co` (collection) — все 4 проблемных файла должны собираться
- [ ] Полный прогон pytest требует PostgreSQL/Redis/Kafka — не запускать, только collection

## Критерии приёмки
- [ ] `pytest --co` собирает все тесты без ошибок импорта
- [ ] В `deps.py` нет ссылок на `UserRole.Artist`/`ARTIST` или `artist_profile`
- [ ] В `like.py` нет вызовов `_get_artist` или `user.albums`
- [ ] В `search.py` нет `t.artist` или `a.artist_name`
- [ ] В тестах нет импортов из `app.models.artists`
- [ ] В тестах нет `ENTITY_ARTIST`
- [ ] `SearchResponse` имеет поля `creators` и `total_creators`
- [ ] `library.py` роут вызывает `follow_creator`/`unfollow_creator`
- [ ] `conftest.py` sample_tracks_data использует ключ `creator`

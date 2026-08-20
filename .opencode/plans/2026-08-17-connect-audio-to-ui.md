# План: Подключение аудио-движка к UI и замена мок-данных на backend (Frontend)

## Контекст

Аудио-движок (контекст, hook, AudioPlayer, musicplayer, miniplayer) реализован и собирается без ошибок, но **музыка не играет**: `playTrackById` определён в `useAudioPlayer.ts`, но ни один UI-компонент его не вызывает. Главная страница (`home.jsx`) и страница "Liked Songs" (`songs.jsx`) рендерят списки из захардкоженных моков в `info.jsx`, у которых **нет `id`** — поэтому даже при подключении `playTrackById` нечего передать.

Backend уже починен пользователем:
- ✅ CORS: `allow_origins=["http://localhost:5173", ...]`, `allow_credentials=True`
- ✅ Refresh token в httponly cookie (последний коммит `20d7ef5`)
- ✅ Поле `creator` в `Track`/`TrackSearchResult` (раньше было расхождение `artist`/`creator`)

Цель плана: **сделать так, чтобы музыка реально заиграла** — подключить `playTrackById` к UI-спискам, заменить моки на загрузку с backend, починить утечку памяти blob URL, и привести `api.ts` в соответствие с реальными эндпоинтами backend.

## Затронутые компоненты

### Frontend (только frontend — backend уже готов)
- `frontend/src/services/api.ts` — поправить пути, добавить методы
- `frontend/src/info.jsx` — оставить как fallback-моки, но расширить типы (добавить `id`)
- `frontend/src/hooks/useAudioPlayer.ts` — без изменений (уже готов)
- `frontend/src/context/AudioPlayerContext.tsx` — добавить `URL.revokeObjectURL`
- `frontend/src/components/ui/page-components/toplist.jsx` — добавить `onClick` на song-item → `playTrackById`
- `frontend/src/components/ui/page-components/songs.jsx` — загрузка реальных треков (опционально через data prop)
- `frontend/src/pages/home.jsx` — загрузка `/charts/trending`, `/albums/popular`, `/search` (top artists)
- `frontend/src/types/audio.ts` — без изменений (проверить совместимость)

### Backend (НЕ трогать — уже починено пользователем)
- `/charts/trending` → `list[TrendingTrack]` (auth)
- `/albums/popular` → `list[AlbumSearchResult]` (auth)
- `/search?q=&types=&limit=` → `SearchResponse` (open)
- `/track/{id}/metadata/` → `Track` (auth)
- `/track/{id}/stream/?net_quality=` → audio stream (auth)

## Backend-эндпоинты (контракт для frontend)

### 1. `GET /charts/trending?hours=24&limit=20` (auth)
Response: `list[TrendingTrack]`
```json
[{
  "track_id": "uuid",
  "title": "string",
  "creator": "string",
  "current_rank": 1,
  "previous_rank": 2,
  "position_change": 1,
  "velocity": 0.5
}]
```
⚠ Поля: `track_id` (не `id`!), `creator` (не `artist`!). Нет `duration_sec`, `genre`, `likes`.

### 2. `GET /albums/popular?limit=20` (auth)
Response: `list[AlbumSearchResult]`
```json
[{
  "id": "uuid",
  "album_name": "string",
  "creator_name": "string",
  "year_release": 2020,
  "total_tracks": 12,
  "play_count": 1000
}]
```
⚠ Поле `creator_name` (не `artist_name`!). Нет обложки.

### 3. `GET /search?q=...&types=track,album,artist&limit=10` (open)
Response: `SearchResponse`
```json
{
  "query": "string",
  "tracks": [{ "id": "uuid", "title": "...", "creator": "...", "genre": "...", "duration_sec": 180, "album_id": "uuid|null", "all_time_plays": 100, "likes": 5 }],
  "albums": [{ "id": "uuid", "album_name": "...", "creator_name": "...", "year_release": 2020, "total_tracks": 12, "play_count": 1000 }],
  "creators": [{ "id": "uuid", "name": "...", "bio": "...", "verified": true, "monthly_listeners": 100, "followers": 50 }],
  "total_tracks": 10,
  "total_albums": 10,
  "total_creators": 10
}
```
⚠ Путь `/search` (НЕ `/track/search`!). Для top artists можно использовать `types=artist` или отдельный запрос.

### 4. `GET /track/{track_id}/metadata/` (auth)
Response: `Track` (SQLModel)
```json
{ "id": "uuid", "title": "...", "duration_sec": 180, "creator": "...", "genre": "...", "all_time_plays": 100, "likes": 5, ... }
```

### 5. `GET /track/{track_id}/stream/?net_quality=medium` (auth)
Response: audio stream (blob). Поддерживает Range-запросы (206).

## Шаги реализации

### Шаг 1: `api.ts` — привести в соответствие с backend
- [ ] 1.1. Поправить `searchTracks(query)` → путь `/search` (не `/track/search`), параметры `q`, `types`, `limit`. Вернуть `SearchResponse`.
- [ ] 1.2. Удалить/переименовать `getPopularTracks(period, limit)` → `/track/trand/` закомментирован на backend. Заменить на `getTrendingTracks(hours=24, limit=20)` → `GET /charts/trending`.
- [ ] 1.3. Добавить `getPopularAlbums(limit=20)` → `GET /albums/popular`.
- [ ] 1.4. Добавить `searchAll(q, types, limit)` → `GET /search` (обёртка над `searchTracks`).
- [ ] 1.5. Добавить `getTopArtists(limit=10)` → `GET /search?q=a&types=artist&limit=10` (временный workaround, пока нет отдельного эндпоинта top artists). ИЛИ оставить моки для artists (см. шаг 4).
- [ ] 1.6. Проверить `getAudioTrack` — поле `artist: metadata.creator` уже корректно (backend отдаёт `creator`).

### Шаг 2: `AudioPlayerContext.tsx` — починить утечку blob URL
- [ ] 2.1. В `play()` перед установкой `audio.src = track.url` проверить `state.currentTrack?.url` и вызвать `URL.revokeObjectURL(state.currentTrack.url)` если это blob URL (начинается с `blob:`).
- [ ] 2.2. В cleanup `useEffect` (return) вызвать `URL.revokeObjectURL` для текущего `state.currentTrack?.url`.
- [ ] 2.3. Опционально: заменить внутренний `loadTrack` на использование `getAudioTrack` (консистентность с `useAudioPlayer.playTrackById`).

### Шаг 3: `toplist.jsx` — подключить `playTrackById` к song-item
- [ ] 3.1. Импортировать `useAudio` из `../hooks/useAudioPlayer` (или `useAudioPlayer` из контекста — но `playTrackById` только в хуке `useAudio`).
- [ ] 3.2. В `listType === 2` (songs) добавить `onClick={() => item.id && playTrackById(item.id)}` на `.song-item`.
- [ ] 3.3. Добавить визуальный feedback: подсветка активного трека (сравнить `item.id === currentTrack?.id`), cursor: pointer.
- [ ] 3.4. Опционально: добавить `addToQueueById` через контекстное меню (SeeMoreButton) — пока отложить, только play.
- [ ] 3.5. Сохранить `data` prop fallback на моки `info.jsx` (для обратной совместимости во время разработки).

### Шаг 4: `home.jsx` — загрузка реальных данных
- [ ] 4.1. Создать хук `useHomeData` (или inline `useEffect` в `home.jsx`): загружает `/charts/trending`, `/albums/popular`, и top artists (через `/search?types=artist` или оставить моки).
- [ ] 4.2. Маппинг `TrendingTrack` → формат `toplist` song-item:
  ```js
  { id: t.track_id, num: t.current_rank, name: t.title, artist: t.creator, duration: '--:--', plays: 'N/A' }
  ```
  ⚠ `TrendingTrack` не содержит `duration_sec` и `all_time_plays` — отобразить заглушку или сделать доп. запрос metadata (отложить, оставить заглушку).
- [ ] 4.3. Маппинг `AlbumSearchResult` → album-item:
  ```js
  { id: a.id, num: i+1, name: a.album_name, description: `${a.creator_name} · ${a.year_release}` }
  ```
  ⚠ Нет обложки — использовать placeholder `images/albumcover.png`.
- [ ] 4.4. Маппинг `CreatorSearchResult` → artist-item (если используется `/search?types=artist`):
  ```js
  { id: c.id, num: i+1, artistName: c.name, followersNumber: c.followers ?? 'N/A', playsNumber: c.monthly_listeners ?? 'N/A' }
  ```
  ⚠ Нет фото — placeholder.
- [ ] 4.5. Состояния: `loading` (spinner/skeleton), `error` (сообщение + fallback на моки `info.jsx`), `data` (передать в `<TopList data={...} />`).
- [ ] 4.6. Передать `data` prop в `<TopList listType={2} data={{ songs: trending }} />` и `listType={3} data={{ albums: popularAlbums }}`.

### Шаг 5: `songs.jsx` — страница Liked Songs
- [ ] 5.1. Опционально: загрузка liked tracks из backend (если есть эндпоинт `/library/liked` или подобный — проверить `auth/library.py`).
- [ ] 5.2. Если эндпоинта нет — оставить моки `info.jsx`, но расширить мок-тип полем `id` (строка-заглушка), чтобы `playTrackById` не падал.
- [ ] 5.3. Подключить `playTrackById` через `data` prop → `<TopList listType={2} data={{ songs: likedTracks }} />`.

### Шаг 6: `info.jsx` — расширить моки полем `id`
- [ ] 6.1. Добавить `id` (строка) в каждый элемент `songsList`, `albumslist`, `artistsList` — для fallback и тестирования.
- [ ] 6.2. Значения `id` — заглушки вида `'mock-1'`, `'mock-2'` (чтобы backend-запрос падал с 404, но UI не падал).
- [ ] 6.3. Опционально: вынести мок-данные в отдельный файл `mocks.jsx` для чистоты `info.jsx` (только SVG-иконки остаются).

### Шаг 7: Финальная полировка
- [ ] 7.1. `npm run lint` — исправить warnings (unused imports, any-types в api.ts).
- [ ] 7.2. `npm run build` — проверить, что собирается без ошибок.
- [ ] 7.3. Ручной тест: открыть `http://localhost:5173`, залогиниться, кликнуть на трек в Trending → музыка играет, ProgressBar двигается, musicplayer/miniplayer показывают трек.
- [ ] 7.4. Ручной тест: переключение треков → предыдущий blob URL освобождается (проверить в DevTools → Memory или через `URL.revokeObjectURL` лог).
- [ ] 7.5. Ручной тест: refresh страницы → трек восстанавливается из localStorage (currentTrack), но `audio.src` пустой → нажать play → перезагрузить трек через `getAudioTrack`.

## Тесты

- [ ] Unit: `api.ts` — мок-тесты для `getTrendingTracks`, `getPopularAlbums`, `searchAll` (vitest + msw, если настроено).
- [ ] Integration: `toplist.jsx` — render с mock data, клик на song-item → вызов `playTrackById` с правильным `id`.
- [ ] E2E (опционально): playwright — логин → клик на трек → аудио играет.

## Критерии приёмки

- [ ] AC1: Клик на трек в списке "Trending right now" на `home.jsx` запускает воспроизведение через `playTrackById` — `currentTrack` в контексте не null, `isPlaying === true`, аудио слышно.
- [ ] AC2: `home.jsx` загружает данные с backend (`/charts/trending`, `/albums/popular`) вместо моков `info.jsx`. При ошибке backend — fallback на моки.
- [ ] AC3: `api.ts` использует корректные пути (`/search`, `/charts/trending`, `/albums/popular`) — нет 404 на несуществующие `/track/search`, `/track/trand/`.
- [ ] AC4: При смене трека предыдущий blob URL освобождается через `URL.revokeObjectURL` — нет утечки памяти.
- [ ] AC5: `npm run build` проходит без ошибок и warnings.
- [ ] AC6: `npm run lint` проходит без warnings (или warnings задокументированы).
- [ ] AC7: Активный трек в списке визуально подсвечен (currentTrack.id === item.id).

## Риски и открытые вопросы

1. **`TrendingTrack` не содержит `duration_sec` и `all_time_plays`** — в UI отображаются `duration` и `plays`. Варианты: (a) заглушка `'--:--'`/`'N/A'`, (b) доп. запрос `/track/{id}/metadata/` для каждого трека (N+1 — плохо), (c) попросить backend добавить поля в `TrendingTrack`. Рекомендация: (a) заглушка, (c) как follow-up.
2. **Нет отдельного эндпоинта "top artists"** — `/search?types=artist&q=*` не подходит (нужен query). Варианты: (a) оставить моки `artistsList` для Top Artists, (b) использовать `/search?q=a&types=artist&limit=10` (костыль), (c) попросить backend добавить `/creators/popular`. Рекомендация: (a) моки пока, (c) как follow-up.
3. **Нет обложек альбомов и фото артистов** — backend отдаёт только метаданные. `/album/cover/{cover_id}` есть в admin-роутах, но `AlbumSearchResult` не содержит `cover_id`. Варианты: (a) placeholder `images/albumcover.png`, (b) попросить backend добавить `cover_id`/`cover_url` в `AlbumSearchResult`. Рекомендация: (a) placeholder.
4. **`/track/{id}/stream/` требует auth** — `getAudioStream` использует `fetch` с Bearer из localStorage. Если токен истёк (access 1 минута!), нужно чтобы interceptor axios обновлял токен через refresh cookie. Проверить: `fetch` не использует axios interceptor → refresh может не сработать. Риск: через 1 минуту аудио перестанет играть. Follow-up: использовать axios для stream или добавить refresh-логику в `getAudioStream`.
5. **`ACCESS_TOKEN_EXPIRE_MINUTES: 1`** — очень короткий access token (1 минута). Это для тестирования refresh. В проде увеличить до 15-30 минут.

## Порядок выполнения (для @js-expert)

Шаги 1 → 2 → 3 → 6 можно делать параллельно с 4 → 5 (разные файлы). Рекомендация:
1. Сначала Шаг 1 (api.ts) + Шаг 6 (info.jsx) — фундамент.
2. Затем Шаг 2 (AudioPlayerContext) + Шаг 3 (toplist.jsx) — ядро воспроизведения.
3. Затем Шаг 4 (home.jsx) + Шаг 5 (songs.jsx) — загрузка данных.
4. Финал: Шаг 7 (lint + build + ручной тест).

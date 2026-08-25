# План: Source-aware Queue + Shuffle + Genre-based fill (до 20 треков)

## Контекст

Аудиоплеер играет один трек по клику (`playTrackById`), очередь (`queue`) всегда пуста. Кнопки Random/Repeat — чисто визуальные (локальный `useState`). Перемотка может не работать из-за `duration = 0` (blob URL не всегда отдаёт metadata).

**Новый дизайн (по запросу пользователя):**
- При клике на трек в блоке (Trending / Favourites) создаётся **очередь из треков этого блока**
- Без shuffle — порядок как в блоке
- С shuffle — треки в очереди перемешиваются
- Если треков в очереди < 20 — догружаются **похожие по жанру** (лимит очереди: 20 треков)
- URL треков загружается по требованию (не заранее) — очередь хранит только metadata

**Проблема backend:** нет endpoint для "похожих по жанру". Есть только `/search?q=...` (по тексту) и `/charts/trending`. У Track есть поле `genre` (обязательное). Нужно добавить backend endpoint.

## Затронутые компоненты

### Backend (новый endpoint)
- `backend/app/api/routes/auth/track.py` — добавить `GET /tracks/by-genre`
- `backend/app/core/services/track.py` (или новый) — метод `get_tracks_by_genre(genre, limit, exclude_ids)`
- `backend/tests/api/routes/test_track.py` — тесты нового endpoint

### Frontend
- `frontend/src/types/audio.ts` — новые типы (TrackRef, расширение PlayerState)
- `frontend/src/types/api.ts` — обновить TrendingTrack (добавить duration, genre)
- `frontend/src/context/AudioPlayerContext.tsx` — ядро логики очереди
- `frontend/src/hooks/useAudioPlayer.ts` — новый метод `playFromContext`
- `frontend/src/services/api.ts` — `getLikedTracks()`, `getTracksByGenre()`, хелперы конвертации
- `frontend/src/components/ui/page-components/toplist.jsx` — клик → playFromContext
- `frontend/src/pages/home.jsx` — маппинг полей TrendingTrack → TrackRef
- `frontend/src/components/ui/song-control/randombutton.jsx` — controlled
- `frontend/src/components/ui/song-control/repeatbutton.jsx` — controlled
- `frontend/src/pages/musicplayer.jsx` — подключение Random/Repeat к контексту
- `frontend/src/components/ui/page-components/miniplayer.jsx` — подключение Random/Repeat

## Дизайн

### Тип очереди: `TrackRef[]` (без url)

Очередь хранит **только metadata** (id, title, artist, duration, genre, cover_url?) — НЕ url. Причина: не загружать все blob URL'ы заранее (дорого по памяти/сети, каждый трек = отдельный fetch). URL загружается по требованию в `loadAndPlay(ref)` через `audioApi.getAudioTrack(ref.id)`.

### Лимит очереди: 20 треков

- При `playFromContext(tracks, startIndex, contextType)`:
  - Если `tracks.length >= 20` — берём первые 20 (или все если меньше)
  - Если `tracks.length < 20` — догружаем похожие по жанру через `getTracksByGenre(genre, 20 - tracks.length, excludeIds)` 
  - Жанр берём из текущего трека (tracks[startIndex].genre) — если есть; иначе пропускаем догрузку
  - Исключаем дубликаты по id

### Shuffle
- `shuffle: boolean` в state
- При `toggleShuffle(true)` — перемешать очередь (Fisher-Yates), сохраняя текущий трек первым (или на текущей позиции)
- При `toggleShuffle(false)` — восстановить оригинальный порядок (нужен `originalQueue` в state)
- `playNext` при shuffle — следующий в перемешанной очереди (или random из оставшихся)

### Repeat modes: `'off' | 'all' | 'one'`
- `off` — останавливается в конце очереди
- `all` — зацикливает очередь (после последнего → первый)
- `one` — повторяет текущий трек (handleEnded → seek(0) + play)

### Seek fix
В `play()` добавить `dispatch({ type: 'SET_DURATION', payload: track.duration })` — фикс перемотки при duration=0 (blob URL не всегда отдаёт metadata через loadedmetadata).

## Шаги реализации

### Backend

#### B1. Endpoint `GET /tracks/by-genre` — `backend/app/api/routes/auth/track.py`
- [ ] Добавить route: `GET /tracks/by-genre?genre=rock&limit=20&exclude=uuid1,uuid2`
- [ ] Response: `list[TrackSearchResult]` (как `/me/tracks/liked`)
- [ ] Параметры: `genre: str` (required), `limit: int = 20` (ge=1, le=50), `exclude: Optional[str]` (comma-separated UUIDs)
- [ ] Логика: SELECT tracks WHERE genre = :genre AND id NOT IN exclude ORDER BY all_time_plays DESC LIMIT :limit
- [ ] Возвращает TrackSearchResult[] (id, title, creator, genre, duration_sec, album_id, all_time_plays, likes)

#### B2. Service method — `backend/app/core/services/track.py` (или создать)
- [ ] `get_tracks_by_genre(genre, limit, exclude_ids) -> list[Track]`
- [ ] ILIKE или точное совпадение по genre (точное — genre обязательное поле)
- [ ] Исключить exclude_ids
- [ ] ORDER BY all_time_plays DESC

#### B3. Тесты — `backend/tests/api/routes/test_track.py`
- [ ] `test_get_tracks_by_genre_returns_list`
- [ ] `test_get_tracks_by_genre_excludes_ids`
- [ ] `test_get_tracks_by_genre_unknown_genre_returns_empty`
- [ ] `test_get_tracks_by_genre_requires_auth`

### Frontend

#### F1. Типы — `frontend/src/types/audio.ts`
- [ ] Добавить `TrackRef` interface (id, title, artist, duration?, cover_url?, album?, genre?)
- [ ] `AudioTrack extends TrackRef` + `url: string` + `bitrate?`
- [ ] Расширить `PlayerState`: `shuffle: boolean`, `repeat: 'off'|'all'|'one'`, `contextType: string|null`, `originalQueue: TrackRef[]`
- [ ] Изменить `queue: AudioTrack[]` → `queue: TrackRef[]`

#### F2. Типы API — `frontend/src/types/api.ts`
- [ ] Обновить `TrendingTrack`: добавить `duration: number`, `genre?: string` (backend возвращает duration: int, genre есть в Track)

#### F3. AudioPlayerContext — `frontend/src/context/AudioPlayerContext.tsx`
- [ ] initialState: `shuffle: false`, `repeat: 'off'`, `contextType: null`, `originalQueue: []`
- [ ] Actions: `SET_SHUFFLE`, `SET_REPEAT`, `SET_CONTEXT_TYPE`, `SET_ORIGINAL_QUEUE`
- [ ] `loadAndPlay(ref: TrackRef)` — загружает url через `audioApi.getAudioTrack(ref.id)`, revokeObjectURL старого, устанавливает src, играет, `SET_DURATION` из ref.duration (фикс перемотки)
- [ ] `playFromContext(tracks: TrackRef[], startIndex: number, contextType?: string)`:
  - Сохранить originalQueue = tracks
  - Если tracks.length < 20 и tracks[startIndex].genre — догрузить похожие через `audioApi.getTracksByGenre(genre, 20 - tracks.length, excludeIds)`
  - Объединить без дубликатов по id
  - SET_QUEUE + SET_ORIGINAL_QUEUE + SET_CURRENT_INDEX(startIndex) + SET_CONTEXT_TYPE
  - loadAndPlay(tracks[startIndex])
- [ ] `toggleShuffle()` — если включаем: перемешать queue (Fisher-Yates, текущий трек первым); если выключаем: восстановить originalQueue, найти индекс текущего трека
- [ ] `playNext()` — если repeat='one' → seek(0)+play; иначе следующий индекс (при repeat='all' зациклить); при shuffle можно random
- [ ] `playPrev()` — если currentTime > 3s → seek(0); иначе предыдущий индекс
- [ ] `handleEnded` — если repeat='one' → seek(0)+play; иначе playNext; если repeat='off' и конец → стоп
- [ ] `play()` — добавить `SET_DURATION` из track.duration (фикс перемотки)
- [ ] `setRepeat(mode: 'off'|'all'|'one')`
- [ ] Context value: + `shuffle`, `repeat`, `contextType`, `toggleShuffle`, `setRepeat`, `playFromContext`

#### F4. useAudioPlayer hook — `frontend/src/hooks/useAudioPlayer.ts`
- [ ] Добавить `playFromContext(tracks: TrackRef[], startIndex: number, contextType?: string)` — обёртка над `player.playFromContext`
- [ ] Оставить `playTrackById` (для одиночного воспроизведения)

#### F5. AudioService — `frontend/src/services/api.ts`
- [ ] `getLikedTracks(): Promise<TrackSearchResult[]>` → `GET /me/tracks/liked`
- [ ] `getTracksByGenre(genre: string, limit: number, excludeIds: string[]): Promise<TrackSearchResult[]>` → `GET /tracks/by-genre?genre=...&limit=...&exclude=...`
- [ ] Хелперы: `trendingToTrackRef(t): TrackRef`, `searchToTrackRef(t): TrackRef`

#### F6. TopList — `frontend/src/components/ui/page-components/toplist.jsx`
- [ ] listType===2 (songs): при клике `playFromContext(songs, index, 'trending')` вместо `playTrackById`
- [ ] Найти индекс кликнутого элемента (через map index)
- [ ] Подсветка активного трека — оставить

#### F7. Home — `frontend/src/pages/home.jsx`
- [ ] Маппинг TrendingTrack → TrackRef: id=track_id, title, artist=creator, duration, genre (если есть)
- [ ] Убедиться что поле `duration` передаётся (сейчас есть, но проверить тип)

#### F8. RandomButton — `frontend/src/components/ui/song-control/randombutton.jsx`
- [ ] Controlled: props `active: boolean`, `onToggle: () => void`
- [ ] Убрать локальный useState

#### F9. RepeatButton — `frontend/src/components/ui/song-control/repeatbutton.jsx`
- [ ] Controlled: props `mode: 'off'|'all'|'one'`, `onToggle: () => void`
- [ ] Убрать локальный useState
- [ ] Цикл: off → all → one → off

#### F10. MusicPlayer — `frontend/src/pages/musicplayer.jsx`
- [ ] Из контекста: `shuffle`, `toggleShuffle`, `repeat`, `setRepeat`
- [ ] `<RandomButton active={shuffle} onToggle={toggleShuffle} />`
- [ ] `<RepeatButton mode={repeat} onToggle={cycleRepeat} />` (cycleRepeat: off→all→one→off)

#### F11. MiniPlayer — `frontend/src/components/ui/page-components/miniplayer.jsx`
- [ ] Аналогично подключить Random/Repeat к контексту
- [ ] `displayQueue` уже работает с queue (TrackRef имеет title/artist)

## Тесты

### Backend
- [ ] `pytest backend/tests/api/routes/test_track.py -v` — новые тесты by-genre
- [ ] `pytest backend/tests/ -k "genre" -v`

### Frontend
- [ ] `npm run lint` — 0 ошибок (warnings pre-existing ok)
- [ ] `npm run build` — OK
- [ ] Ручной тест: Login → Home → клик по треку в Trending → играет → очередь заполнилась (до 20, с догрузкой по жанру)
- [ ] Next → следующий трек из очереди → Prev → предыдущий (или seek(0) если >3s)
- [ ] Shuffle ON → очередь перемешалась → Next → случайный трек
- [ ] Shuffle OFF → оригинальный порядок восстановлен
- [ ] Repeat 'all' → до конца очереди → первый трек
- [ ] Repeat 'one' → трек заканчивается → играет заново
- [ ] Перемотка — перетащить ProgressBar → позиция меняется
- [ ] MiniPlayer "Up Next" показывает треки из очереди

## Критерии приёмки

- [ ] Backend: `GET /tracks/by-genre` работает, возвращает TrackSearchResult[]
- [ ] Backend: тесты проходят
- [ ] При клике на трек в Trending — очередь заполняется (до 20 треков, с догрузкой похожих по жанру если <20)
- [ ] Без shuffle — порядок как в блоке
- [ ] С shuffle — очередь перемешивается, оригинальный порядок восстанавливается при выключении
- [ ] Next/Prev переключают треки в пределах очереди
- [ ] Repeat 'all' зацикливает, 'one' повторяет трек
- [ ] Перемотка работает (ProgressBar draggable, позиция меняется)
- [ ] MiniPlayer "Up Next" показывает реальные треки очереди
- [ ] RandomButton/RepeatButton отражают состояние контекста
- [ ] `npm run lint` — 0 ошибок, `npm run build` — OK

## Замечания

- **Favourites блок**: на home.jsx сейчас только Trending + Popular Albums. Favourites (liked songs) — отдельная страница (songs.jsx), пока на моках. Логика queue та же, когда подключим `getLikedTracks()` к UI.
- **Blob URL cleanup**: в `loadAndPlay` вызывать `URL.revokeObjectURL` для старого currentTrack.url перед загрузкой нового.
- **BOM warning**: в прошлой сессии js-expert добавил BOM (U+FEFF) во все файлы. В промпте явно указать: UTF-8 без BOM, не использовать Set-Content с BOM.
- **Жанр для догрузки**: берём из текущего трека (tracks[startIndex].genre). Если genre отсутствует — пропускаем догрузку, очередь остаётся как есть.
- **TrendingTrack.duration**: backend возвращает `duration: int` (не duration_sec). Проверить реальный ответ и обновить frontend types/api.ts.

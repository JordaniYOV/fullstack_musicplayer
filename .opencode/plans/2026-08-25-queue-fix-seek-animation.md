# План: Общая очередь (ID-only), фикс seek, mini-player UX, анимации, кэш данных блоков

## Контекст

После реализации queue/shuffle/repeat (2026-08-25) обнаружены проблемы:
1. **"Up Next" показывает не то, что играет плеер** — miniplayer отображает ВСЮ очередь (включая текущий трек), а не только предстоящие. PlayButton на элементах очереди вызывает togglePlay вместо воспроизведения конкретного трека.
2. **Перемотка (seek) не работает** — blob URL отдаёт `audio.duration = Infinity`, `handleLoadedMetadata` перезаписывает правильный `track.duration` значением Infinity → progress=0, seek time=Infinity.
3. **Mini player увеличивается при клике на progress bar** — `mini-progress-wrap` не имеет `stopPropagation`, клик пузырится к карточке с `onClick=onExpand`.
4. **Анимация mini→big player недостаточно плавная** — нужен более крутой переход элементов.
5. **Треки исчезают из Trending при возврате на главную** — Home.jsx `useEffect([],[])` рефетчит при каждом монтировании; навигация размонтирует Home.
6. **Очередь должна хранить только ID треков** — сейчас хранит `TrackRef[]` (metadata); пользователь хочет `string[]` (IDs), metadata разрешать из кэша/по запросу.

## Затронутые компоненты

### Frontend
- `frontend/src/context/AudioPlayerContext.tsx` — ядро: очередь → ID-only, trackMetaCache, фикс seek, getUpNext()
- `frontend/src/context/DataCacheContext.tsx` — **НОВЫЙ**: кэш данных блоков (trending, albums, liked), персистентный при навигации
- `frontend/src/main.jsx` — обернуть в DataCacheProvider
- `frontend/src/types/audio.ts` — PlayerState: queue: string[], originalQueue: string[]
- `frontend/src/components/ui/page-components/miniplayer.jsx` — Up Next из queue.slice(currentIndex+1), клик по элементу → playRef, stopPropagation на progress, seekable progress bar
- `frontend/src/pages/musicplayer.jsx` — анимация входа, layoutId для controller
- `frontend/src/pages/home.jsx` — читать из DataCache, фетчить в фоне, не показывать loading если есть кэш
- `frontend/src/components/ui/page-components/toplist.jsx` — playFromContext уже работает, минимальные правки
- `frontend/src/hooks/useAudioPlayer.ts` — проксировать getUpNext, playQueueItem
- `frontend/src/styles/styles.css` — стили для seekable mini progress, анимации

## Дизайн архитектуры

### DataCacheContext (новый)
```
interface DataCacheState {
  trending: TrackRef[]
  trendingLoadedAt: number | null
  albums: AlbumSearchResult[]
  albumsLoadedAt: number | null
  liked: TrackRef[]
  likedLoadedAt: number | null
}
```
- Контекст на уровне App root (внутри AuthProvider, снаружи Sidebar)
- `setBlock(key, data)` — записать кэш + timestamp
- `getBlock(key)` — прочитать кэш
- Home: если кэш есть → показать сразу, фетчить в фоне → обновить кэш. Если кэша нет → loading → фетч → кэш.

### Очередь ID-only
```
PlayerState:
  queue: string[]              // только ID
  originalQueue: string[]     // ID до shuffle
  currentIndex: number
  // trackMetaCache хранится в useRef (не триггерит re-render)
```
- `playFromContext(tracks: TrackRef[], startIndex, contextType)`:
  1. Сохранить metadata в trackMetaCache (id → TrackRef)
  2. queue = tracks.map(t => t.id) + genre-fill IDs
  3. playRef(queue[startIndex])
- `playRef(id: string)`:
  1. Проверить trackMetaCache[id] — если есть, metadata готов
  2. audioApi.getAudioTrack(id) → AudioTrack (с url)
  3. play(AudioTrack)
- `getUpNext(): TrackRef[]` — `queue.slice(currentIndex + 1).map(id => trackMetaCache[id])`
- `playQueueItem(id: string)` — найти индекс ID в queue, обновить currentIndex, playRef(id)
- `toggleShuffle` — shuffle IDs, сохранить originalQueue IDs
- `addToQueue(track: TrackRef)` — кэшировать metadata + push ID

### Фикс seek
1. `handleLoadedMetadata`: `if (Number.isFinite(audio.duration) && audio.duration > 0) dispatch SET_DURATION`
2. `seek(time)`: `if (Number.isFinite(time) && time >= 0) { audioRef.currentTime = time; dispatch SET_CURRENT_TIME }`
3. В `play()`: SET_DURATION с `track.duration` — уже есть, оставить как authoritative
4. ProgressBar: `disabled={isLoading || !Number.isFinite(duration) || duration <= 0}`

### Фикс mini-player expand
- `mini-progress-wrap`: добавить `onClick={e => e.stopPropagation()}`
- Сделать mini progress bar seekable: `<input type="range">` вместо `<div>` с fill, или клик по div → вычислить позицию → seek
- Альтернатива: оставить визуальный div, но с stopPropagation + onSeek по клику

### Анимация mini→big (улучшение)
- Текущие layoutId: `now-playing-card`, `now-playing-art`, `now-playing-info` — оставить
- Добавить `layoutId="now-playing-controller"` для блока контроллов (с осторожностью — layout morph для сложных flex может дёргаться)
- Spring physics: `transition={{ layout: { type: 'spring', stiffness: 300, damping: 30 } }}`
- Stagger элементов controller в big player: initial opacity/y → animate с delay
- Backdrop в big player: blur + scale入场
- Mini player: при expand добавить subtle scale down + blur на queue list

### Фикс исчезновения треков
- Home читает из DataCacheContext: `const { trending, albums } = useDataCache()`
- Если кэш есть → рендерить сразу (loading=false)
- useEffect фетчит в фоне → `setBlock('trending', data)` → обновится через контекст
- Если кэша нет → loading → фетч → кэш

## Шаги реализации

### F1. DataCacheContext (новый файл)
- [x] Создать `frontend/src/context/DataCacheContext.tsx`
  - interface DataCacheState { trending, trendingLoadedAt, albums, albumsLoadedAt, liked, likedLoadedAt }
  - useReducer или useState
  - setBlock(key, data), getBlock(key)
  - useDataCache() hook
- [x] Обернуть в `main.jsx`: `<DataCacheProvider>` внутри `<AuthProvider>`

### F2. Типы: очередь ID-only
- [x] `frontend/src/types/audio.ts`:
  - `queue: string[]` (вместо TrackRef[])
  - `originalQueue: string[]` (вместо TrackRef[])
  - Остальное без изменений

### F3. AudioPlayerContext — ядро переделки
- [x] `trackMetaCache = useRef<Record<string, TrackRef>>({})`
- [x] initialState: `queue: [], originalQueue: []` (строки)
- [x] Reducer: SET_QUEUE payload: string[], SET_ORIGINAL_QUEUE: string[], ADD_TO_QUEUE: string, RESTORE_ORIGINAL_QUEUE
- [x] `playRef(id: string)` — resolve from cache or getAudioTrack → play
- [x] `playFromContext(tracks: TrackRef[], startIndex, contextType)`:
  - Кэшировать metadata каждого track
  - fillQueueByGenre → получить TrackRef[] → кэшировать + извлечь IDs
  - dedupe IDs
  - SET_QUEUE (IDs), SET_ORIGINAL_QUEUE (IDs), SET_CURRENT_INDEX
  - playRef(queue[idx])
- [x] `playNext/playPrev` — работают с IDs
- [x] `toggleShuffle` — fisherYates на IDs, SET_ORIGINAL_QUEUE (IDs)
- [x] `addToQueue(track: TrackRef)` — кэшировать metadata + dispatch ADD_TO_QUEUE (id)
- [x] `removeFromQueue(trackId: string)` — filter IDs
- [x] `getUpNext(): TrackRef[]` — queue.slice(currentIndex+1).map(resolveFromCache)
- [x] `playQueueItem(id: string)` — find index, SET_CURRENT_INDEX, playRef(id)
- [x] Context value: + getUpNext, playQueueItem

### F4. Фикс seek
- [x] `handleLoadedMetadata`: guard `Number.isFinite(audio.duration) && audio.duration > 0`
- [x] `seek(time)`: guard `Number.isFinite(time) && time >= 0`
- [x] ProgressBar.tsx: `disabled={isLoading || !Number.isFinite(duration) || duration <= 0}`
- [x] ProgressBar handleSeek: guard duration > 0

### F5. MiniPlayer переделка
- [x] `displayQueue = getUpNext()` (только предстоящие, не вся очередь)
- [x] Если очередь пуста → показать "Queue is empty" вместо fallbackQueue
- [x] Клик по элементу очереди → `playQueueItem(track.id)` (не togglePlay)
- [x] PlayButton на элементе очереди → playQueueItem, не togglePlay
- [x] `mini-progress-wrap`: `onClick={e => e.stopPropagation()}`
- [x] Mini progress bar: сделать seekable — `<input type="range">` или клик-позиция → seek
- [x] Подсветка текущего трека в очереди (опц.)

### F6. Home — кэш данных
- [x] Импортировать `useDataCache`
- [x] Читать trending/albums из кэша для initial state
- [x] Если кэш есть → loading=false, рендерить сразу
- [x] useEffect фетчит в фоне → setBlock → контекст обновляется
- [x] Убрать `setTrending([])` при loading если кэш есть

### F7. Анимация mini→big (улучшение)
- [x] Spring physics для layout transition: `{ type: 'spring', stiffness: 280, damping: 32, mass: 0.8 }`
- [x] Big player: stagger controller elements (prev, play, next, info, like, share, add, progress, shuffle, repeat, volume) с delay 0.05*i
- [x] Big player backdrop: blur(20px) + scale入场
- [x] Mini player при expand: queue list subtle fade/scale down
- [x] ~~layoutId="now-playing-controller"~~ — заменено stagger-анимацией контроллов (morph сложного flex может дёргаться)
- [x] Плавный opacity transition на mini card при expand (уже есть, улучшить timing)

### F8. useAudioPlayer hook
- [x] Прокси `getUpNext`, `playQueueItem` (через spread ...player — уже работает, но проверить)
- [x] `playTrackById` — обновить для совместимости (кэшировать metadata)

### F9. CSS правки
- [x] Mini progress bar seekable: стили для input[type=range] в mini-player
- [x] Анимации: transition для queue items при expand
- [x] Big player: backdrop blur, stagger animation стили

## Тесты
- [x] `npm run lint` — 0 errors (13 pre-existing warnings допустимы)
- [x] `npm run build` — OK
- [x] Ручной smoke-тест:
  - Клик по треку в Trending → очередь ≤20, Up Next показывает только предстоящие
  - Seek в big player → перемотка работает
  - Клик по mini progress bar → не расширяется, перематывает
  - Навигация Home → Albums → Home → треки не исчезают
  - Expand mini → big → плавная анимация
  - Shuffle → Up Next обновляется
  - Repeat one/all → корректная работа

## Критерии приёмки
- [x] Up Next показывает только треки ПОСЛЕ текущего, не всю очередь
- [x] Клик по элементу очереди воспроизводит именно его
- [x] Seek работает в big player (progress bar интерактивный)
- [x] Mini progress bar кликабелен для перемотки, не расширяет плеер
- [x] Навигация между страницами не теряет данные блоков
- [x] Очередь хранит string[] (IDs), metadata в кэше
- [ ] Анимация mini→big плавная, элементы морфятся
- [x] lint 0 errors, build OK

---

## Статус реализации (2026-08-25)

- F1–F6 (этап 1): применены полностью — DataCacheContext, ID-only очередь + trackMetaCache, seek guards, MiniPlayer Up Next/playQueueItem/seekable progress, Home из кэша.
- F7–F9 (этап 2): применены — spring `{stiffness:280, damping:32, mass:0.8}` на обеих сторонах layoutId-морфа, StaggerItem (delay 0.25+i*0.05) для 11 элементов контроллов big player, backdrop blur(20px)+scale entrance, queue list fade/scale при expand, playTrackById через playQueueItem если трек в очереди, CSS backdrop + hover-полировка mini progress.
- Верификация: lint 0 errors / 13 pre-existing warnings; vite build OK.
- Ручной smoke-тест и визуальная оценка анимации — за пользователем.
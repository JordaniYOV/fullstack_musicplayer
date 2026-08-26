# План: Liked Songs — подключение реальных данных

## Контекст
Страница Liked Songs (`songs.jsx` → `TopList listType={2}`) рендерит моки из `info.jsx`
(хардкод "9 tracks", статический список песен). Клик по мок-треку даёт 404 (нет реальных track_id).

Всё готово для подключения:
- Backend: `GET /api/v1/auth/me/tracks/liked` → `response_model=list[TrackSearchResult]` (library.py:85)
- Frontend: `api.getLikedTracks(limit=50)` уже реализован, возвращает `TrackRef[]` (id/title/artist/duration/genre?)
- `DataCacheContext` (KEYS.LIKED='liked') создан и зарегистрирован в main.jsx; паттерн cache-first
  (getBlock → instant render, fetch → setBlock) уже работает в home.jsx
- `TopList listType=2` принимает `data={{ songs }}`, строит очередь через `playFromContext`

## Затронутые компоненты
- frontend/src/components/ui/page-components/songs.jsx — основной (fetch + маппинг + header)
- frontend/src/components/ui/page-components/toplist.jsx — contextType как prop (сейчас хардкод 'trending')
- frontend/src/pages/home.jsx — передать contextType='trending' явно (обратная совместимость)

## Шаги реализации
1. [ ] songs.jsx: useDataCache(KEYS.LIKED) + useState + useEffect — cache-first рендер,
       фоновый fetch getLikedTracks(50) → setBlock; обработка loading/error
2. [ ] Маппинг TrackRef[] → song-item: { id, num: i+1, name: title, artist,
       duration: секунды → "MM:SS", plays: '—', src: './images/albumcover.png' (fallback) }
3. [ ] Header: реальный счётчик треков вместо "9 tracks" (скелетон/0 при загрузке)
4. [ ] toplist.jsx: prop contextType (default 'trending') → playFromContext(songRefs, i, contextType)
5. [ ] songs.jsx: <TopList listType={2} data={{ songs }} contextType="liked" />
6. [ ] Empty state: 0 треков → "No liked tracks yet" в стиле страницы

## Тесты
- [ ] npm run lint — 0 errors (13 pre-existing warnings допустимы)
- [ ] npm run build — OK
- [ ] Ручной smoke: login → лайкнуть трек на Home → Liked Songs показывает его → клик играет,
      очередь = liked-треки, повторный вход на страницу мгновенный (кэш)

## Критерии приёмки
- [ ] Страница отображает реальные залайканные треки пользователя (не моки)
- [ ] Клик по треку запускает воспроизведение, очередь строится из liked (contextType 'liked')
- [ ] Счётчик треков в header соответствует реальным данным
- [ ] Пустое состояние и ошибка сети обрабатываются без краша
- [ ] lint/build без новых ошибок

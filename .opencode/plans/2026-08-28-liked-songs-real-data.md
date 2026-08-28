# План: Liked Songs — реальные данные вместо моков

## Контекст
Страница Liked Songs (songs.jsx) рендерит моки из info.jsx через TopList listType=2.
Backend-эндпоинт готов: GET /auth/me/tracks/liked (backend/app/api/routes/auth/library.py:84)
возвращает list[TrackSearchResult]: {id, title, creator, genre, duration_sec, album_id, all_time_plays, likes}.
Frontend api.ts уже имеет getLikedTracks(), DataCacheContext уже содержит KEYS.LIKED='liked'.
Параметра limit у эндпоинта НЕТ — текущий getLikedTracks(limit=50) шлёт его зря (FastAPI игнорирует).
Логин работает (пользователь откатил изменения authService) — authService НЕ трогать.

## Затронутые компоненты
- frontend/src/types/api.ts
- frontend/src/services/api.ts
- frontend/src/components/ui/page-components/toplist.jsx
- frontend/src/components/ui/page-components/songs.jsx

## Шаги реализации
1. [ ] types/api.ts — добавить интерфейс LikedTrack (TrackRef + plays: number, likes: number)
2. [ ] services/api.ts — getLikedTracks(): убрать параметр limit, возвращать LikedTrack[]
       (plays: t.all_time_plays, likes: t.likes)
3. [ ] toplist.jsx — опциональный проп contextType (default 'trending'),
       использовать в обоих вызовах playFromContext (listType=2);
       фикс нумерации: String(item.num).padStart(2,'0') вместо "0"+item.num (иначе 10-й трек = «010»)
4. [ ] songs.jsx — загрузка реальных данных по паттерну home.jsx (стр. 27-94):
       useDataCache(KEYS.LIKED) для мгновенного рендера + фоновый refresh + cancelled flag;
       маппинг LikedTrack -> display-shape {id, num: String(i+1), src: 'images/albumcover.png',
       name: title, artist, duration: "M:SS", genre, plays};
       реальный счётчик треков в шапке (вместо «9 tracks»);
       состояния loading / error / empty («No liked songs yet»);
       <TopList listType={2} data={{ songs: liked }} contextType="liked" />
       ВАЖНО: пустой массив truthy — моки НЕ подставятся (fallback: data?.songs || songsList)

## Тесты
- [ ] npm run lint — 0 errors (12-13 pre-existing warnings допустимы)
- [ ] npm run build — OK
- [ ] Ручной smoke: login -> Liked Songs -> треки с бэкенда -> клик играет, очередь = лайкнутые

## Критерии приёмки
- [ ] Liked Songs показывает реальные лайкнутые треки из GET /auth/me/tracks/liked
- [ ] Клик по треку запускает воспроизведение, очередь = список лайкнутых (contextType 'liked')
- [ ] В шапке реальное количество треков
- [ ] Пустое состояние при отсутствии лайков; моки больше не показываются
- [ ] Кэш: возврат на страницу не мигает (мгновенный рендер из KEYS.LIKED)
- [ ] lint 0 errors, build OK

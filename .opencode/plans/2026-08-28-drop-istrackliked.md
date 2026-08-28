# План: Убрать использование is_track_liked во фронте (бэкенд НЕ трогать)

## Контекст
Пользователь: роут GET /me/tracks/{track_id}/liked во фронте не использовать, бэкенд не трогать
(роут в backend/app/api/routes/auth/library.py остаётся, но фронт его больше не вызывает).

## Затронутые компоненты
- frontend/src/services/api.ts (удалить метод isTrackLiked, строка ~134)
- frontend/src/components/ui/song-control/likebutton.jsx (заменить источник начального статуса)

## Шаги реализации
1. [ ] api.ts — удалить метод isTrackLiked
2. [ ] likebutton.jsx — вместо запроса статуса per-track:
       модульный кэш liked-ids: общий promise + Set<string> через audioApi.getLikedTracks()
       (1 запрос на сессию вместо N; эндпоинт уже используется страницей Liked Songs);
       на маунте (initialLiked === null && валидный UUID): setLiked(set.has(trackId)) + cancelled-флаг;
       после успешного лайка (вкл. 409): likedIds.add(trackId); после анлайка: likedIds.delete(trackId);
       остальное без изменений: оптимистичный toggle, откат, 409-обработка, clearBlock(KEYS.LIKED),
       disabled-логика, разметка

## Тесты
- [ ] npm run lint — 0 errors
- [ ] npm run build — OK
- [ ] Smoke: сердечки на Home показывают корректный статус; лайк/анлайк работают

## Критерии приёмки
- [ ] Во фронте нет вызовов GET /me/tracks/{track_id}/liked
- [ ] Начальный статус сердечек определяется через getLikedTracks (общий кэш, 1 запрос)
- [ ] Бэкенд не изменён
- [ ] lint 0 errors, build OK

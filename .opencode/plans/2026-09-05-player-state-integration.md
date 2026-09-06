# План: Интеграция 3-слойной архитектуры со старым плеером

## Контекст
После внедрения 3-слойного хранения (см. 2026-09-05-album-cover-loading / changelogs/2026-09-05-(23_16).md) существуют ДВА источника состояния плеера: старый AudioPlayerContext (useReducer + trackMetaCache) и новый stores/playerStore. Плюс DataCacheContext дублирует то, что теперь делает TanStack Query (KEYS.TRENDING, KEYS.LIKED). Нужна постепенная интеграция без поломки UI.

## Стратегия
API useAudio() НЕ меняется (все компоненты продолжают работать), меняются внутренности: состояние плеера переезжает в playerStore, списки (trending/liked) — на useQuery-хуки.

## Затронутые компоненты
- frontend/src/hooks/useTrendingTracks.ts (новый), useLikedTracks.ts (новый)
- frontend/src/context/AudioPlayerContext.tsx (рефакторинг состояния)
- frontend/src/pages/home.jsx, frontend/src/components/ui/page-components/songs.jsx
- frontend/src/context/DataCacheContext.tsx (выпилить, если останется без ключей)

## Шаги реализации
1. [ ] hooks/useTrendingTracks.ts: useQuery ['trending', hours, limit] → GET /charts/trending → нормализация в TrackRef-подобные + album/addedAt → зеркало setTracks в musicStore + db; вернуть список с rank/album/addedAt (для toplist listType 2)
2. [ ] hooks/useLikedTracks.ts: useQuery ['liked'] → GET /me/tracks/liked → LikedTrack[] → зеркало; инвалидация после toggleLike
3. [ ] home.jsx: заменить DataCacheContext (KEYS.TRENDING) на useTrendingTracks
4. [ ] songs.jsx: заменить KEYS.LIKED на useLikedTracks
5. [ ] AudioPlayerContext.tsx: состояние (isPlaying/currentTime/volume/queue/currentIndex/...) перенести на playerStore; сохранить публичный API useAudio() 1-в-1 (currentTrack, queue, playFromContext, playNext/Prev, seek, setVolume, shuffle, repeat, ...); аудио-элемент, слушатели событий и getAudioStream→objectURL оставить как есть
6. [ ] DataCacheContext: если после мигинации не осталось ключей — удалить файл и провайдер из main.jsx
7. [ ] Проверки: tsc --noEmit 0, lint 0 new errors, build OK

## Тесты
- [ ] Ручной: логин → trending грузится через Query (DevTools Network: нет дублей) → play/pause/next/prev/seek/volume/shuffle/repeat работают → лайк/анлайк работает → F5: очереди/настройки восстанавливаются ожидаемо (настройки — да; плеер — нет, по спеке)

## Критерии приёмки
- [ ] Один источник состояния плеера (playerStore)
- [ ] Trending/Liked через TanStack Query (кэш, дедуп, персист в IDB)
- [ ] UI не сломан (все потребители useAudio() работают без изменений)
- [ ] tsc/lint/build зелёные

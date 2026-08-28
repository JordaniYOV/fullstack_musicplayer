# План: Лайк/анлайк треков из UI (LikeButton)

## Контекст
LikeButton декоративный (чекбокс без логики) в 2 местах: строки списков (toplist.jsx:145)
и плеер (now-playing.jsx:271). Backend-эндпоинты готовы (backend/app/api/routes/auth/library.py):
- POST   /auth/me/tracks/{track_id}/like  -> Message (409 уже лайкнут, 404 нет трека)
- DELETE /auth/me/tracks/{track_id}/like  -> Message (400/404)
- GET    /auth/me/tracks/{track_id}/liked -> {track_id: str, liked: bool}
track_id строго UUID -> мок-идентификаторы (mock-N) отсекать на фронте.
CSS-состояние сердечка управляется селектором .heart-container .checkbox:checked ~ .svg-container
-> достаточно контролируемого чекбокса.

## Затронутые компоненты
- frontend/src/services/api.ts
- frontend/src/components/ui/song-control/likebutton.jsx
- frontend/src/components/ui/page-components/toplist.jsx
- frontend/src/components/ui/page-components/now-playing.jsx

## Шаги реализации
1. [ ] api.ts — добавить методы:
       likeTrack(trackId) -> POST /me/tracks/{id}/like
       unlikeTrack(trackId) -> DELETE /me/tracks/{id}/like
       isTrackLiked(trackId) -> GET /me/tracks/{id}/liked -> boolean
2. [ ] likebutton.jsx — функциональный:
       пропсы { trackId, initialLiked = null } (null = статус неизвестен);
       валидация UUID (regex) — невалидный/отсутствующий id -> чекбокс disabled, без запросов;
       на маунте: если initialLiked === null и id валиден -> isTrackLiked().catch(-> false);
       клик: оптимистичный toggle -> likeTrack/unlikeTrack; при ошибке откат + console.error;
       409 (уже лайкнут) трактовать как liked=true;
       после успеха: useDataCache().clearBlock(KEYS.LIKED) — инвалидация кэша Liked Songs;
       разметку/классы сохранить (heart-container/checkbox/svg-container),
       checked={liked}, disabled={pending || !valid}
3. [ ] toplist.jsx — <LikeButton trackId={item.id}
       initialLiked={contextType === 'liked' ? true : null} />
4. [ ] now-playing.jsx — <LikeButton trackId={currentTrack?.id} />

## Тесты
- [ ] npm run lint — 0 errors
- [ ] npm run build — OK
- [ ] Ручной smoke: лайк на Home -> сердечко заполнено -> Liked Songs показывает трек;
      анлайк в Liked Songs -> после возврата трек исчез

## Критерии приёмки
- [ ] Клик по сердцу лайкает/анлайкает через API, состояние сохраняется между сессиями
- [ ] Мок-треки (не-UUID id) — кнопка неактивна, запросов нет
- [ ] В Liked Songs сердечки сразу залиты (initialLiked, без лишних запросов)
- [ ] Ошибка API откатывает оптимистичное состояние
- [ ] Кэш KEYS.LIKED инвалидируется после лайка/анлайка
- [ ] lint 0 errors, build OK

## Известные компромиссы
- GET статуса на каждую строку списка (20 запросов на Home) — приемлемо для v1,
  батч-эндпоинта на бэкенде нет
- После анлайка строка остаётся в текущем рендере Liked Songs до следующего захода
  (кэш очищен, при возврате список обновится)

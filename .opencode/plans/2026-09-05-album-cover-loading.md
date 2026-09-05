# План: Загрузка album_cover при воспроизведении трека

## Контекст
Обложки хранятся в таблице `albums_covers`, ссылка на них — `Album.cover_id`. Пользователь добавил backend:
- сервис `app/core/services/album.py::AlbumService.get_album_cover(album_id)` (Album → cover_id → AlbumsCover)
- роут `app/api/routes/auth/album.py::GET /auth/albums/cover?album_id=<uuid>` — возвращает бинарную картинку, `media_type` из `cover_type`, заголовок `Cache-Control: public, max-age=86400`. Роутер `/auth` БЕЗ auth-зависимости → эндпоинт публичный, обложку можно вешать прямо как `<img src>` (браузер сам закэширует).

`album_id` уже приходит на фронт:
- `TrackSearchResult.album_id` (search, /track/by-genre, /me/tracks/liked) — типизирован в `types/api.ts:38`
- `GET /auth/track/{id}/metadata/` возвращает весь ORM `Track` → в JSON есть `album_id` (фронт-интерфейс `TrackMetadata` его пока не объявляет)

Отображение обложки уже реализовано и читает `currentTrack.cover_url`:
- `src/components/AudioPlayer/AudioPlayer.tsx:19`
- `src/components/ui/page-components/now-playing.jsx:66` (фолбэк `images/muse.png`)

## Backend: обязательные правки (без них роут не работает)
1. `app/core/services/album.py:17` — `.scalar_on_or_none()` не существует → `.scalar_one_or_none()` (сейчас AttributeError на любой запрос)
2. None-safety: album не найден / `cover_id is None` / cover не найден → `HTTPException(404)` вместо AttributeError → 500
3. (опц.) типизировать параметр: `album_id: uuid.UUID` в роуте

## Затронутые компоненты (frontend)
- `src/types/audio.ts` — TrackRef
- `src/services/api.ts` — getAlbumCover (сломанный), TrackMetadata, toTrackRef, getAudioTrack

## Шаги реализации
1. [ ] Backend: исправить `scalar_one_or_none` + 404 None-safety в `AlbumService.get_album_cover`
2. [ ] `types/audio.ts`: в `TrackRef` добавить `album_id?: string | null` (`AudioTrack.cover_url` уже есть)
3. [ ] `services/api.ts`: удалить/заменить сломанный `getAlbumCover(coverId)` (старый путь `album/cover/${coverId}` не существует) на `getAlbumCoverUrl(albumId: string): string` → `` `${baseURL}/albums/cover?album_id=${albumId}` `` (прямой URL — ноль JS-запросов, кэш браузера по Cache-Control)
4. [ ] `services/api.ts`: `TrackMetadata` += `album_id?: string | null`
5. [ ] `services/api.ts`: `toTrackRef` прокидывает `album_id` (автоматически покрывает `getTracksByGenre` и `getLikedTracks`)
6. [ ] `services/api.ts`: в `getAudioTrack` добавить `cover_url: metadata.album_id ? getAlbumCoverUrl(metadata.album_id) : undefined` — при загрузке трека обложка прикладывается автоматически
7. [ ] now-playing.jsx / AudioPlayer.tsx — БЕЗ изменений (уже читают cover_url с фолбэком)

Примечания:
- Trending (`TrendingTrack`) не содержит album_id (backend trending его не отдаёт) — обложка всё равно подтянется в `getAudioTrack` через metadata при воспроизведении; в списке трендов обложки не отображаются.
- `TrackRef` попадает в `trackMetaCache` — album_id поедет с ним бесплатно.

## Тесты
- [ ] Backend smoke: `GET /auth/albums/cover?album_id=<valid>` → 200 + image/*; `<несуществующий uuid>` → 404
- [ ] Фронт: воспроизвести трек из Liked Songs / trending → в now-playing видна обложка альбома
- [ ] Фолбэк: трек без album_id → `images/muse.png`
- [ ] Network: повторная загрузка обложки из memory/disk cache (не новый запрос)
- [ ] `npm run lint` — 0 errors; `npm run build` — OK

## Критерии приёмки
- [ ] При воспроизведении любого трека с album_id now-playing и AudioPlayer показывают обложку альбома
- [ ] Треки без album_id/обложки — фолбэк muse.png, без падений
- [ ] Обложка запрашивается один раз и кэшируется браузером (max-age=86400)
- [ ] Lint/build без новых ошибок

# План: Trending right now — без plays, + альбом и дата добавления, duration в минутах

## Контекст
В блоке «Trending right now» (home.jsx) в строках трека: убрать количество прослушиваний, добавить название альбома и дату добавления трека, длительность показывать как M:SS (минуты:секунды), а не сырые секунды. Бэкенд сейчас не отдаёт added_at и album в TrendingTrack — нужны правки на обеих сторонах.

## Затронутые компоненты
- backend/app/models/tracks.py — схема TrendingTrack
- backend/app/core/services/charts.py — get_trending + get_tracks
- frontend/src/types/api.ts — TrendingTrack
- frontend/src/pages/home.jsx — маппинг trending
- frontend/src/components/ui/page-components/toplist.jsx — listType 2
- frontend/src/styles/styles.css — новые ячейки строки

## Шаги реализации

### Backend
1. [ ] `TrendingTrack` (tracks.py:146): + `added_at: datetime | None = None`, + `album: str | None = None`. Поле `plays` ОСТАВИТЬ (используется liked-страницей через другой эндпоинт — нет, plays тут только для trending; оставить для совместимости, фронт просто не рендерит).
2. [ ] `get_tracks` (charts.py:267): `select(Track).limit(limit)` + `.options(selectinload(Track.album))`; при построении TrendingTrack добавить `added_at=track.created_at`, `album=track.album.album_name if track.album else None`.
3. [ ] `get_trending` (charts.py:230): текущий путь строит TrendingTrack БЕЗ required duration/plays (latent ValidationError) и с лишним velocity kwarg. После отбора track_id: догрузить `select(Track).where(Track.id.in_([...])).options(selectinload(Track.album))`, построить map id->track, заполнить `duration=track.duration_sec, added_at=track.created_at, album=..., plays=current['plays']`. Убрать мёртвый `velocity=velocity` kwarg. Сортировку по velocity сохранить (локальная переменная).

### Frontend
4. [ ] `types/api.ts` TrendingTrack: + `album?: string | null`, + `added_at?: string | null`.
5. [ ] `home.jsx` маппинг (строки 62-71): убрать `plays`; добавить `album: t.album ?? null`, `addedAt: t.added_at ?? null`. Продолжить слушать чипы (slice 0,3) не трогать.
6. [ ] `toplist.jsx` listType 2: локальный форматтер
   ```js
   const formatDuration = (d) =>
       typeof d === 'number' && d > 0
           ? `${Math.floor(d / 60)}:${String(d % 60).padStart(2, '0')}`
           : typeof d === 'string' && d.includes(':') ? d : '0:00'
   ```
   Ветвление по contextType:
   - contextType === 'trending' (default): duration -> formatDuration(item.duration); УБРАТЬ `<div className="song-plays">`; добавить `<div className="song-album">{item.album ?? '—'}</div>` и `<div className="song-added">{formatAddedDate(item.addedAt)}</div>` где formatAddedDate: ISO -> `DD.MM.YYYY`, null -> '—'.
   - contextType === 'liked' и остальные: вид НЕ менять (song-duration сырым? НЕТ — duration тоже форматировать formatDuration для единообразия; song-plays оставить).
   Статические моки (info.jsx songsList): duration строки "MM:SS" — форматтер уже пропускает как есть.
7. [ ] `styles.css`: + `.song-album` / `.song-added` по образцу `.song-plays` (text-dim, 12px, nowrap, margin-right 15px, min-width, text-align right); `.song-plays` оставить в CSS (используется liked-веткой).

### Порядок в строке (trending): song-info -> song-album -> song-added -> song-duration -> song-actions

## Тесты
- [ ] Backend: pytest tests/...charts... (если есть тесты charts — прогнать; если нет — py_compile + ручной GET /auth/charts/trending)
- [ ] Frontend: npm run lint (0 errors, 12 pre-existing warnings), npm run build

## Критерии приёмки
- [ ] В Trending right now нет числа прослушиваний
- [ ] Показаны альбом и дата добавления (DD.MM.YYYY); при отсутствии данных — '—'
- [ ] Duration в формате M:SS
- [ ] Liked Songs (contextType='liked') не сломан (plays остался, duration отформатирован)
- [ ] GET /auth/charts/trending не 500 при непустых трендах (latent ValidationError устранён)
- [ ] Кэш KEYS.TRENDING старого формата не ломает рендер (album/addedAt просто undefined -> '—')

## Примечания
- frontend — git submodule: коммитить внутри frontend/, затем обновить указатель в родителе
- npm через npm.cmd (PS 5.1 Execution Policy); here-strings за ОДИН вызов; сохранять родные окончания строк
- Файлы: api.ts — UTF-8 BOM + LF; styles.css — CRLF; jsx — LF (проверить по месту)

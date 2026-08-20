# План: Аудио-движок frontend — подключение AudioPlayerContext

## Контекст

CURRENT.md (frontend) шаги 1-5: подключить AudioPlayerProvider, реализовать AudioPlayer.tsx, исправить импорт pausebutton, добавить getAudioTrack в ApiService, подключить musicplayer/miniplayer к AudioPlayerContext.

**Существующее состояние:**
- `AudioPlayerContext.tsx` — ПОЛНОСТЬЮ реализован (useReducer + HTMLAudioElement, queue, play/pause/seek/volume, localStorage). НО `loadTrack` вызывает `audioApi.getAudioStream` который возвращает URL строку (не работает с auth).
- `useAudioPlayer.ts` (hook) — вызывает `audioApi.getAudioTrack` — метод НЕ существует.
- `AudioPlayer.tsx` — пустая заготовка (только импорты + import './AudioPlayer.css' — файл НЕ существует).
- `AudioControls.tsx` — импортирует `pausebutton` (НЕ существует), передаёт PlayButton props isPlaying/onPlayPause — но PlayButton принимает только {id}.
- `ProgressBar.tsx`, `VolumeControl.tsx` — реализованы, но не используются.
- `musicplayer.jsx` — прогресс захардкожен useState(35), прямые компоненты без контекста.
- `miniplayer.jsx` — прогресс захардкожен useState(35), queue захардкожен, прямые компоненты без контекста.
- `PlayButton` — внутренний useState, НЕ controlled.

**Backend API контракт (auth/track.py, prefix /api/v1, требует Bearer):**
- `GET /track/{track_id}/metadata/` → Track {id, title, duration_sec, creator, genre, likes, daily/weekly/monthly/all_time_plays, album_id, creator_id}
- `GET /track/{track_id}/stream/?net_quality=low|medium|high` → StreamingResponse (audio blob, поддерживает Range)
- `PATCH /track/add_plays/?plays=&track_id=&period=` → увеличить прослушивания

**⚠ Проблема авторизации audio stream:** HTMLAudioElement НЕ умеет отправлять Authorization header. Решение: `fetch` с Authorization → `blob` → `URL.createObjectURL(blob)` → `audio.src = blobURL`. Seek работает (blob поддерживает Range локально). Стриминг не будет, но стартовая реализация рабочая.

**Track model:** поле `creator` (str) = artist name. НЕТ `artist`/`cover_url`/`bitrate` — маппим creator→artist.

## Затронутые компоненты
- frontend/src/services/api.ts — getAudioTrack, getAudioStream (blob)
- frontend/src/hooks/useAudioPlayer.ts — исправить
- frontend/src/components/AudioPlayer/AudioPlayer.tsx — реализовать
- frontend/src/components/AudioPlayer/AudioControls.tsx — исправить импорт + props
- frontend/src/components/AudioPlayer/AudioPlayer.css — создать
- frontend/src/components/ui/song-control/playbutton.jsx — controlled mode
- frontend/src/main.jsx — AudioPlayerProvider
- frontend/src/pages/musicplayer.jsx — подключить к контексту
- frontend/src/components/ui/page-components/miniplayer.jsx — подключить к контексту

## Шаги реализации

### 1. api.ts — getAudioTrack + getAudioStream (blob)
- `getAudioStream(trackId, quality='medium')`: fetch `${baseURL}/track/${trackId}/stream/?net_quality=${quality}` с Authorization header → response.blob() → URL.createObjectURL(blob) → return string. Добавить revoke в AudioPlayerContext при unload.
- `getAudioTrack(trackId, quality='medium')`: вызывает getTrackMetadata + getAudioStream → возвращает AudioTrack {id, title, artist: metadata.creator, duration: metadata.duration_sec, url: blobUrl, genre: metadata.genre}.
- Убрать старый getAudioStream (возвращал URL без auth).

### 2. useAudioPlayer.ts — исправить
- `playTrackById(trackId)`: вызвать `audioApi.getAudioTrack(trackId)` → `player.play(track)`. Убрать `player.error =` (нельзя мутировать state).
- `addTrackToQueueById`: то же через getAudioTrack + addToQueue.

### 3. playbutton.jsx — controlled mode
- Опциональные props `isPlaying`, `onPlayPause`. Если переданы — controlled (иконка из isPlaying, клик → onPlayPause). Иначе — внутренний useState (как сейчас). Обратная совместимость.

### 4. AudioControls.tsx — исправить
- Убрать импорт pausebutton (PlayButton уже умеет pause).
- PlayButton: передать isPlaying + onPlayPause (controlled mode).

### 5. AudioPlayer.tsx + AudioPlayer.css — реализовать
- AudioPlayer.tsx: использует useAudioPlayer, рендерит обложку/инфо/AudioControls/ProgressBar/VolumeControl. Это переиспользуемый компонент — НЕ заменяет musicplayer/miniplayer (у них layoutId морфинг).
- AudioPlayer.css: базовые стили.

### 6. main.jsx — AudioPlayerProvider
- Обернуть App в `<AudioPlayerProvider>` внутри AuthProvider.

### 7. musicplayer.jsx — подключить к контексту
- useAudioPlayer(): currentTrack, isPlaying, currentTime, duration, togglePlay, playNext, playPrev, seek, setVolume, toggleMute.
- Прогресс: заменить useState(35) на ProgressBar.tsx (currentTime/duration/seek).
- Инфо: currentTrack?.title, currentTrack?.artist.
- PlayButton: controlled (isPlaying, togglePlay).
- PrevNextButton: onClick playNext/playPrev.
- VolumeButton: заменить на VolumeControl.tsx ИЛИ оставить VolumeButton но подключить к контексту (обёртка).
- Обложка: currentTrack?.cover_url || './images/muse.png' (fallback).
- Сохранить layoutId морфинг (now-playing-card, now-playing-art, now-playing-info).

### 8. miniplayer.jsx — подключить к контексту
- Прогресс: заменить useState(35) на реальные currentTime/duration.
- Queue: из player.queue (маппить в формат {title, sub}).
- Инфо: currentTrack.
- PlayButton: controlled.
- PrevNextButton: playNext/playPrev.
- Сохранить layoutId морфинг.

## Тесты
- [ ] npm run build — без ошибок
- [ ] npm run lint — без новых ошибок
- [ ] Ручная проверка: play/pause/seek/volume работают (нужен запущенный backend с треком)

## Критерии приёмки
- [ ] AudioPlayerProvider подключён в main.jsx
- [ ] getAudioTrack существует в ApiService и возвращает AudioTrack с blob URL
- [ ] AudioPlayer.tsx реализован (не пустая заготовка)
- [ ] AudioControls.tsx не импортирует несуществующий pausebutton
- [ ] PlayButton поддерживает controlled mode
- [ ] musicplayer.jsx: прогресс из контекста, не захардкожен
- [ ] miniplayer.jsx: прогресс и queue из контекста
- [ ] Сборка проходит

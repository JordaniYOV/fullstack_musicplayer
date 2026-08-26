# План: Единый NowPlaying (mini⇄full), фикс seek big player, volume-попап

## Контекст
1. Progress bar в big player не работал: стиль fill-div (.progress-bar) применялся к `<input type="range">` внутри 5px контейнера с overflow:hidden — инпут невидим и некликабелен.
2. Volume: горизонтальный input сбоку, локальный useState(75) не подключён к аудио-контексту, дефолтная стилизация.
3. Mini и full player — два разных компонента (miniplayer.jsx + pages/musicplayer.jsx); при expand элементы исчезали/появлялись (stagger-фейды), spring-анимация.

## Решение
- Новый единый компонент `components/ui/page-components/now-playing.jsx`: два состояния (mini-зона right-column + full-зона overlay), общие layoutId (now-playing-card/art/info) → морф «одного элемента».
- Переход: `{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }` (быстро → плавное замедление в конце); контроллеры БЕЗ fade-фейдов — только layout-коррекция, элементы «приезжают» на места.
- Общий Seekbar (np-seek-mini / np-seek-full): клик-позиция → seek, градиент #7b7fff→#f4f4ff одинаковый в обоих состояниях.
- VolumeButton: вертикальный попап ВВЕРХ, градиентная панель + blur + border, кастомный трек 12px c fill-градиентом снизу вверх, ползунок = logo.svg 16px (трек+2px с каждой стороны), drag через pointer capture, подключён к контексту (volume 0..1).
- sidebar.jsx: toggleMusicPlayer — full→collapse, mini→expand, ничего нет→открыть как страницу; wrapper inset:0 + pointer-events:none (дети несут свои z-index 5/30).
- Удалены: pages/musicplayer.jsx, components/ui/page-components/miniplayer.jsx.

## Шаги реализации
- [x] now-playing.jsx (единый компонент, Seekbar, очередь, морф)
- [x] volumebutton.jsx (вертикальный попап, logo-thumb, контекст)
- [x] sidebar.jsx (toggle, passthrough-wrapper)
- [x] styles.css (np-full-zone, np-seek-*, volume-widget)
- [x] Удаление устаревших файлов
- [x] lint 0 errors / build OK

## Ручной smoke (за пользователем)
- [ ] Seek в big player перематывает и показывает прогресс
- [ ] Volume popup открывается вверх, drag работает, звук меняется
- [ ] Expand/collapse: элементы едут, не мигают; кнопка Now Playing тогглит
- [ ] Открытие плеера при скрытом mini работает как «страница»
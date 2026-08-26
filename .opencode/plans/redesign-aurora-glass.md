# План: Редизайн «Aurora Glass + Bento»

## Контекст
Текущий дизайн — классическая схема (тёмный сайдбар 66px + белая панель `core` + тёмный мини-плеер 500px).
Выглядит обычно. Цель: необычный визуальный язык при сохранении понятных паттернов взаимодействия.

Концепция «Aurora Glass + Bento»:
- Живой aurora-фон: 3–4 размытых цветных пятна (violet #7b7fff, teal #4fd1c5, pink #f472b6), медленно дрейфующих на CSS-анимациях (transform/opacity only, GPU-friendly)
- Glassmorphism: панели — матовое стекло (`backdrop-filter: blur(24px)` + полупрозрачный фон + тонкая светлая рамка)
- Bento-сетка на Home: модульные стеклянные карточки разного размера (hero «Продолжить слушать», Trending, Recent favourites)
- Живые строки треков: hover — номер превращается в Play; активный трек — анимированный эквалайзер (3 полоски) вместо номера
- Now Playing: обложка как вращающаяся виниловая пластинка (CSS rotate, пауза на pause)
- Микро-взаимодействия на spring-анимациях (motion/react уже в проекте)

Альтернативы (отклонены/отложены): Vinyl Analog (скевоморфизм — рискован по читаемости), Neo-brutalism (конфликтует с музыкальной эстетикой).

## Затронутые компоненты
- `frontend/src/styles/styles.css` — основной реворк (сейчас 1722 строки, монолит)
- `frontend/src/styles/tokens.css` — НОВЫЙ: дизайн-токены (CSS-переменные)
- `frontend/src/pages/home.jsx` — bento-раскладка
- `frontend/src/core.jsx` — стеклянный хедер + поиск
- `frontend/src/sidebar.jsx` — индикатор активной страницы
- `frontend/src/components/ui/page-components/toplist.jsx` — карточки треков/артистов/альбомов
- `frontend/src/components/ui/page-components/now-playing.jsx` — винил
- `frontend/src/components/ui/page-components/topartistsphotos.jsx` — стеклянные фото-карточки

## Шаги реализации
1. [ ] `tokens.css`: переменные `--bg`, `--glass`, `--glass-border`, `--accent`, `--accent-2`, `--text`, `--text-dim`, радиусы, тени, blur. Подключить в `main.jsx` перед `styles.css`. Все хардкод-цвета в styles.css перевести на переменные (поиском по hex-кодам: #0B0A1F, #1E203D, #fcfcff, #747586, #7b7fff, #f4f4ff)
2. [ ] Aurora-фон: fixed-слой за `.wrapper`, 3–4 blob'а (border-radius 50%, filter: blur(90px), opacity ~0.5), keyframes дрейфа 30–60s, `prefers-reduced-motion` — отключить
3. [ ] Стекло: `.core` (фон rgba(255,255,255,0.06) + blur), `.mini-player-home`, тултипы, хедер. Проверить читаемость текста (тёмный текст на светлом стекле или светлый на тёмном — выбрать одно, рекомендация: тёмное стекло + светлый текст везде)
4. [ ] Bento Home: CSS Grid `grid-template-areas` — hero (2 кол) / trending (2 кол, высокая) / favourites (1 кол). Карточки — стекло, radius 24, hover — лёгкий подъём + свечение рамки
5. [ ] Строки треков (TopList listType=2): hover — номер → иконка Play (кликабельно, играет трек через существующий `playFromContext`); активный трек — эквалайзер-анимация; glass-hover фон
6. [ ] Винил в NowPlaying: обложка круглая, по центру «отверстие», `animation: spin 8s linear infinite` при `isPlaying`, `animation-play-state: paused` иначе. Сохранить morph mini⇄full (layoutIds не трогать)
7. [ ] Микро-полировка: spring-hover на кнопках (whileHover scale 1.05), stagger-появление карточек (уже есть — усилить), focus-visible стили
8. [ ] Адаптив: bento схлопывается в 1 колонку < 1100px, мини-плеер поведение не менять

## Тесты
- [ ] `npm run dev` — визуальная проверка обеих страниц (Home с мини-плеером и без)
- [ ] Плеер: play/pause, morph mini⇄full, seek, volume — ничего не сломано
- [ ] Навигация по всем 6 страницам, активная страница подсвечивается
- [ ] Производительность: blur-слои не дают jank при скролле (DevTools Performance)
- [ ] `prefers-reduced-motion: reduce` — анимации отключаются

## Критерии приёмки
- [ ] Вся функциональность работает как раньше (воспроизведение, навигация, поиск, morph плеера, кэш DataCacheContext)
- [ ] Единый визуальный язык: стекло + aurora + bento на всех страницах
- [ ] Контраст текста WCAG AA на стеклянных поверхностях
- [ ] Нет горизонтального скролла и прыжков layout'а
- [ ] styles.css не вырос хаотично: токены в tokens.css, новые секции помечены комментариями

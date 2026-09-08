# План: Creator Profile Log in / Create в настройках + creator-кнопка в выезжающей панели

## Контекст
Коммиты сделаны. Осталось закончить Creator Profile:
- В settings (блок Account) для `user.role == 'creator'` нужна кнопка **Log in** → окошко ввода пароля → GET /creator/login?password=...
- Для `user.role == 'user'` — кнопка **Create** → окошко с полями password, bio (опц.), name, type; email берётся из User (AuthContext) → POST /creator/request
- Кнопка Creator Studio в sidebar должна переехать в выезжающую панель `.settings` (hover на profile-пилл): под Settings, над Profile; видна ТОЛЬКО если пользователь залогинен как creator.

Бэкенд уже готов (коммит 0b6f226):
- `GET /creator/login?password=...` (routes/creator/profile.py:20) — проверяет role==creator, authenticate_creator_profile (verify_password против CreatorProfile.hashed_password), create_and_set_tokens, возвращает Token {access_token, token_type}
- `POST /creator/request` — schema CreatorProfileRegister {email, password, name, bio|None, type: artist|band}; 409 если профиль уже есть

## Затронутые компоненты
- frontend/src/pages/settings.jsx — кнопки Log in / Create + открытие модалок
- frontend/src/services/creatorApi.ts — +loginCreator(password)
- frontend/src/components/ui/page-components/creator-login-modal.jsx (НОВЫЙ)
- frontend/src/components/ui/page-components/creator-request-modal.jsx (НОВЫЙ)
- frontend/src/sidebar.jsx — creator-кнопка в панель .settings
- frontend/src/styles/settings.css — стили модалок (glass-стиль проекта)
- frontend/src/styles/styles.css — третий слот в .settings-pill (creator иконка)

## Шаги реализации

### 1. creatorApi.ts
- [ ] `async function loginCreator(password: string): Promise<Token>` → `client.get('/creator/login', { params: { password } })`
- [ ] Экспортировать в creatorApi. Token-тип: { access_token: string; token_type: string }

### 2. Модалка Log in (creator-login-modal.jsx)
- [ ] Overlay (fixed, inset 0, rgba backdrop, z-index 100+) + центрированная glass-карточка (стиль settings-card)
- [ ] Поле password (type=password), кнопки Cancel / Log in, спиннер при загрузке
- [ ] Submit → `creatorApi.loginCreator(password)` → `authService.saveTokens({ access_token, token_type: 'bearer' })` (публичный метод authService, см. services/authService.ts:245)
- [ ] Ошибка (401 "Inccorernt email or password", 403 Forbidden) → показать detail в модалке (extractDetail)
- [ ] Escape/клик по overlay закрывают; автофокус на input

### 3. Модалка Create (creator-request-modal.jsx)
- [ ] Поля: name (default = user.username), type (select artist/band, default artist), bio (textarea, опц.), password (type=password, required), email показан readonly из user.email
- [ ] Submit → `creatorApi.requestCreatorProfile({ email: user.email, password, name, bio: bio || null, type })`
- [ ] Успех → alert/сообщение «Creator request sent! We will notify you after review.», закрыть
- [ ] Ошибка 409 «already have a creator profile» / 422 → показать detail
- [ ] Валидация: password ≥ 8 символов (бэкенд min_length=8... в UserRegister, у CreatorProfileRegister без ограничений — но шлём как есть), name обязателен

### 4. settings.jsx
- [ ] Состояния: showLoginModal, showRequestModal
- [ ] isCreator → кнопка «Log in» (открывает creator-login-modal); hint: 'Log in to your creator profile'
- [ ] !isCreator && user → кнопка «Create» (открывает creator-request-modal); hint: 'Apply to become a creator'
- [ ] !user → без кнопки (hint 'Checking creator status...')
- [ ] Удалить старый handleCreatorRequest + alert-логику, creatorRequesting

### 5. sidebar.jsx — creator-кнопка в .settings-пилл
- [ ] В div.settings между settings-кнопкой и profile-кнопкой добавить при isCreator:
  `<div className="nav-item settings-pill-creator" data-tooltip="Creator Studio" onClick={() => goTo({ showCreator: true }, { mini: true })}><Button logo={ButtonsList.folder2} /></div>`
- [ ] Учесть: панель .settings при hover растёт 50px → 100px; settings-иконка съезжает вверх (translateY(-50px)). Creator-иконка — средний слот; profile остаётся внизу
- [ ] Из существующего navbar-top блок (строки 101–106) creator-кнопку УДАЛИТЬ (переезжает в pill). Если пользователь захочет оставить и там — уточнить, по умолчанию убираем дубль

### 6. styles.css — стили третьего слота
- [ ] .settings:hover height 100px вмещает 3 иконки: settings (верх, -50px), creator (середина), profile (низ). При не-creator creator-слот отсутствует — geometry через flex/absolute не должна ломаться
- [ ] Вариант: сделать .settings display flex column + gap вместо absolute-слотов; либо absolute: creator-иконка bottom:50px, settings bottom:50px translateY при hover... реализовать аккуратно, проверив не-creator кейс (2 иконки как сейчас)
- [ ] CSS: .settings-pill-creator { класс иконки navbar-bottom-folder2 уже стилизован } — добавить в hover-селекторы фильтра/заливки при необходимости (он уже входит в navbar-bottom-folder2 селекторы)

### 7. Стили модалок (settings.css или новый modals.css)
- [ ] .modal-overlay { position: fixed; inset: 0; background: rgba(10,10,20,.55); backdrop-filter: blur(8px); z-index: 100; display: grid; place-items: center; }
- [ ] .modal-card { width: min(420px, 92vw); background: var(--glass-bg); border: 1px solid var(--glass-border); border-radius: 20px; padding: 24px; } — проверить имена CSS-переменных в проекте (styles.css :root)
- [ ] .modal-input / .modal-select / .modal-textarea в стиле settings-range
- [ ] .modal-actions: Cancel (ghost) + Submit (accent)

## Тесты
- [ ] tsc --noEmit → 0 ошибок
- [ ] vite build → OK
- [ ] Ручной сценарий A (creator): settings → Log in → верный пароль → токен обновлён (localStorage token изменился), Creator Studio доступна
- [ ] Ручной сценарий B (creator): неверный пароль → ошибка в модалке, токен не тронут
- [ ] Ручной сценарий C (user): settings → Create → форма → заявка 202, сообщение об успехе
- [ ] Ручной сценарий D: hover на profile-пилл → creator-кнопка видна только у creator; у обычного user панель выглядит как раньше
- [ ] Клик Creator Studio в pill → страница Creator Studio открывается

## Критерии приёмки
- [ ] Кнопка Log in видна только при user.role=='creator', Create — только при role=='user'
- [ ] Log in модалка передаёт пароль в /creator/login и сохраняет новый access_token
- [ ] Create модалка шлёт {email из User, password, bio|None, name, type} в /creator/request
- [ ] Creator-кнопка в выезжающей панели: под Settings, над Profile; отсутствует у не-creator и не залогиненных
- [ ] Дубль creator-кнопки в navbar-top убран
- [ ] Модалки закрываются по Escape/overlay, ошибки бэкенда показываются пользователю

## Открытые вопросы (решены по умолчанию)
- GET /creator/login с query-password оставляем как есть (роут пользователя); потенциально security-улучшение (POST+body) — отдельный ADR, не в этой сессии
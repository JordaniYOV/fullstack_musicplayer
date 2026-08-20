# План: Адаптация auth под httponly cookie + refresh/logout + страница settings

## Контекст
Backend изменён:
- Prefix роутера auth: `/auth` (был без prefix)
- `POST /api/v1/auth/login/access-token` — refresh_token больше НЕ в response, устанавливается в httponly cookie
- `POST /api/v1/auth/refresh` — новый: обновляет access_token (читает cookie, ставит новую)
- `POST /api/v1/auth/logout` — новый: отзывает refresh на бэке, чистит cookie
- Token response: `{ access_token, token_type, expires_in }` (БЕЗ refresh_token)

Frontend нужно:
1. Перестать хранить refresh_token в localStorage (теперь cookie)
2. Отправлять `withCredentials: true` чтобы cookie работали cross-origin
3. Обновить URL на /auth prefix
4. Реализовать logout через POST /auth/logout (не просто очистка localStorage)
5. Добавить кнопку logout на странице settings

## ⚠️ Баг backend (НЕ ТРОГАТЬ, только отметить)
В `login.py`: `set_cookie(key="refresh__token")` (два подчёркивания), но `/refresh` и `/logout` читают `refresh_token` (одно). Несоответствие — cookie не будет прочитана. Frontend делаем исходя из ожидаемого имени `refresh_token`.

## API-контракт (новый)

### Login
- `POST http://127.0.0.1:8000/api/v1/auth/login/access-token`
- Content-Type: application/x-www-form-urlencoded
- Body: `username=<email>&password=<password>`
- withCredentials: true (чтобы cookie установилась)
- Response 200: `{ "access_token": "...", "token_type": "bearer", "expires_in": 900 }` (БЕЗ refresh_token)
- Cookie: `refresh_token` (httponly, path=/auth)

### Refresh
- `POST http://127.0.0.1:8000/api/v1/auth/refresh`
- withCredentials: true (отправить cookie)
- Без body
- Response 200: `{ "access_token": "...", "token_type": "bearer", "expires_in": 900 }`
- Cookie: обновляется

### Logout
- `POST http://127.0.0.1:8000/api/v1/auth/logout`
- withCredentials: true
- Без body
- Response 200: `{ "detail": "Successfully logged out" }`
- Cookie: удаляется

## Затронутые компоненты

### Изменяемые
- `frontend/src/services/authService.ts` — URL /auth, withCredentials, убрать refresh из localStorage, добавить refresh() и logout() методы
- `frontend/src/context/AuthContext.tsx` — logout вызывает POST /auth/logout
- `frontend/src/services/api.ts` — добавить withCredentials: true в axios instance
- `frontend/src/sidebar.jsx` — иконка settings открывает страницу settings
- `frontend/src/core.jsx` — рендер страницы settings

### Новые
- `frontend/src/pages/settings.jsx` — страница settings с кнопкой Logout
- `frontend/src/styles/settings.css` (опционально, или в существующий styles.css)

## Шаги реализации

### Шаг 1: authService.ts — [легкая]
- [ ] Обновить prefix: `/api/v1/auth`
- [ ] axios instance: `withCredentials: true`
- [ ] `login()`: POST `/auth/login/access-token` (form-urlencoded, withCredentials) → сохранять ТОЛЬКО access_token (ключ `token`), НЕ сохранять refresh
- [ ] `refresh()`: POST `/auth/refresh` (withCredentials) → новый access_token → сохранить
- [ ] `logout()`: POST `/auth/logout` (withCredentials) → удалить access_token из localStorage
- [ ] Убрать `REFRESH_TOKEN_KEY`, `getRefreshToken`, `saveTokens` для refresh (оставить только access)
- [ ] `clearTokens()` → только `localStorage.removeItem('token')`

### Шаг 2: api.ts — withCredentials — [легкая]
- [ ] В `ApiService` constructor: `axios.create({ baseURL, timeout, withCredentials: true, headers })`
- [ ] Это нужно чтобы все запросы (включая auth) отправляли cookie

### Шаг 3: AuthContext.tsx — logout через API — [легкая]
- [ ] `logout()`: `await authService.logout()` (POST) → setIsAuthenticated(false)
- [ ] Сделать logout асинхронным (try/catch, даже при ошибке — всё равно разлогинить на фронте)

### Шаг 4: Страница settings — [основная]
- [ ] Создать `frontend/src/pages/settings.jsx`:
  - Заголовок "Settings"
  - Секция "Account" с кнопкой "Log out"
  - Кнопка вызывает `useAuth().logout()`
  - Состояние загрузки (disabled + spinner при logout)
  - Дизайн в стиле Muse (тёмная тема, Rubik)
- [ ] Добавить `showSettings` в навигацию:
  - `sidebar.jsx`: иконка settings → `goTo({ showSettings: true }, { mini: true })`
  - `core.jsx`: добавить settings в titles, activeKey, AnimatePresence рендер
  - `initialPage` в sidebar: добавить `showSettings: false`

### Шаг 5: (опционально, можно позже) Авто-refresh при 401 — [не сейчас]
- [ ] Interceptor в api.ts: при 401 → вызвать authService.refresh() → повторить запрос
- [ ] Пока пропускаем, делаем минимум

## Тесты
- [ ] Логин → access_token в localStorage, refresh в cookie (проверить в DevTools → Application → Cookies)
- [ ] Logout → POST /auth/logout, cookie удалена, access удалён, возврат на auth-страницу
- [ ] Страница settings открывается, кнопка logout работает
- [ ] Существующие функции (навигация, mini/full player) не сломаны
- [ ] npm run build — без ошибок

## Критерии приёмки
- [ ] refresh_token НЕ хранится в localStorage (только cookie)
- [ ] Все auth-запросы отправляют withCredentials
- [ ] URL обновлены на /auth prefix
- [ ] logout вызывает POST /auth/logout (не просто очистка localStorage)
- [ ] Страница settings с кнопкой logout
- [ ] Иконка settings в sidebar открывает страницу settings
- [ ] npm run build — OK

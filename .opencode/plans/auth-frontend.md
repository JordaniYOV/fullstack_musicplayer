# План: Регистрация и авторизация пользователей (Frontend)

## Контекст
Сейчас приложение `frontend/` сразу открывает `<Sidebar/>` без какой-либо авторизации.
Backend уже имеет готовые эндпоинты:
- `POST /api/v1/signup` — регистрация (body: `{email, password, username?}` → `UserPublic`)
- `POST /api/v1/login/access-token` — логин (OAuth2 form-data: `username`=email, `password` → `Token {access_token, refresh_token, token_type, expires_in}`)

Нужно:
1. Создать auth-сервис на frontend для работы с этими эндпоинтами.
2. Сделать верстку единой страницы регистрации/авторизации (один дизайн, переключение режимов).
3. После успешного логина/регистрации форма должна анимированно съехать влево и превратиться в sidebar,
   из sidebar выезжает main-страница, дальше — существующие анимации (mini/full player и т.д.).
4. Токен сохраняется в localStorage (как уже ожидается в `services/api.ts` interceptor).

## API-контракт (backend)

### Регистрация
- **Метод:** `POST /api/v1/signup`
- **Content-Type:** `application/json`
- **Body (`UserRegister`):**
  ```json
  { "email": "user@example.com", "password": "min8chars", "username": "optional" }
  ```
- **Response 200 (`UserPublic`):**
  ```json
  { "id": "uuid", "username": "str", "email": "str", "role": "user" }
  ```
- **Response 400:** `{ "detail": "The user with this email already exists in the system" }`

### Логин
- **Метод:** `POST /api/v1/login/access-token`
- **Content-Type:** `application/x-www-form-urlencoded` (OAuth2PasswordRequestForm)
- **Body (form-data):** `username=<email>&password=<password>`
- **Response 200 (`Token`):**
  ```json
  { "access_token": "...", "refresh_token": "...", "token_type": "bearer", "expires_in": 900 }
  ```
- **Response 400:** `{ "detail": "Inccorernt email or password" }`

## Затронутые компоненты

### Новые файлы
- `frontend/src/services/authService.ts` — методы register(), login(), logout(), хранение токена
- `frontend/src/context/AuthContext.tsx` — AuthProvider, useAuth() (user, isAuthenticated, login, register, logout)
- `frontend/src/pages/auth.jsx` — страница регистрации/авторизации (единый дизайн, toggle режимов)
- `frontend/src/styles/auth.css` — стили страницы auth

### Изменяемые файлы
- `frontend/src/main.jsx` — обернуть в `<AuthProvider>`, условный рендеринг: `<AuthPage/>` vs `<Sidebar/>`
- `frontend/src/services/api.ts` — добавить методы register() и login() в ApiService (или вынести в authService)
- `frontend/src/sidebar.jsx` — добавить кнопку logout (опционально, минимально)

## Шаги реализации

### Шаг 1: Auth-сервис (`services/authService.ts`) — [легкая, js-expert]
- [ ] Создать `authService.ts`:
  - `register(email, password, username?)` → POST `/signup` (JSON)
  - `login(email, password)` → POST `/login/access-token` (form-urlencoded, `username`=email)
  - `saveTokens(token)`, `getAccessToken()`, `getRefreshToken()`, `clearTokens()`
  - `logout()` — очистка localStorage
- [ ] Токены хранить в localStorage: `access_token`, `refresh_token` (ключ `token` уже используется в api.ts interceptor — сохранить совместимость)
- [ ] Использовать существующий `audioApi` instance из `api.ts` (baseURL `http://127.0.0.1:8000`) или создать отдельный

### Шаг 2: Auth-контекст (`context/AuthContext.tsx`) — [легкая, js-expert]
- [ ] `AuthProvider` — проверяет токен в localStorage при инициализации
- [ ] `useAuth()` → `{ user, isAuthenticated, isLoading, error, login, register, logout }`
- [ ] `login(email, password)` → вызывает authService.login → сохраняет токены → выставляет isAuthenticated
- [ ] `register(...)` → вызывает authService.register → автологин после регистрации
- [ ] `logout()` → clearTokens → isAuthenticated=false

### Шаг 3: Верстка страницы auth (`pages/auth.jsx` + `styles/auth.css`) — [основная, js-expert]
- [ ] Единый дизайн для регистрации и авторизации (одна форма, toggle режимов)
- [ ] Поля:
  - Регистрация: email, password, username (опционально)
  - Авторизация: email, password
- [ ] Валидация: email формат, password min 8 символов (соответствие backend UserRegister)
- [ ] Отображение ошибок backend (detail из ответа)
- [ ] Кнопка переключения режимов "Already have an account? / Don't have an account?"
- [ ] Дизайн в стиле Muse (тёмная тема, шрифт Rubik, цвета из существующих styles.css)
- [ ] Состояние загрузки (spinner / disabled button)

### Шаг 4: Анимация перехода auth → app — [основная, js-expert]
- [ ] После успешного логина/регистрации:
  1. Auth-форма анимированно съезжает влево (Motion: x: -100%, opacity: 0)
  2. На её месте появляется sidebar (выезжает слева)
  3. Из sidebar выезжает main-страница (Core)
  4. Дальше — существующие анимации (mini/full player)
- [ ] Реализация через `<AnimatePresence>` в `main.jsx`:
  - `isAuthenticated=false` → `<AuthPage/>` (exit-анимация съезда влево)
  - `isAuthenticated=true` → `<Sidebar/>` (enter-анимация выезда sidebar + main)
- [ ] Использовать `layoutId` или key-based AnimatePresence для плавного перехода
- [ ] Sidebar должен "вырастать" из позиции auth-формы (shared layout или координированная анимация)

### Шаг 5: Интеграция в main.jsx — [легкая, js-expert]
- [ ] Обернуть приложение в `<AuthProvider>`
- [ ] Условный рендеринг:
  ```jsx
  <AuthProvider>
    <App />  // внутри App: useAuth() → AnimatePresence auth vs sidebar
  </AuthProvider>
  ```
- [ ] Создать промежуточный компонент `App` (или логику в main), который выбирает экран

### Шаг 6: Защита роутов / проверка токена — [легкая, js-expert]
- [ ] При загрузке приложения проверять валидность токена (есть в localStorage)
- [ ] Если токен есть → сразу показывать Sidebar (без auth-страницы)
- [ ] Если нет → показывать AuthPage

## Тесты
- [ ] Ручное тестирование: регистрация нового пользователя → автологин → переход в app
- [ ] Логин существующего пользователя → переход в app
- [ ] Ошибка: email уже существует → отображение ошибки
- [ ] Ошибка: неверный пароль → отображение ошибки
- [ ] Валидация: пустые поля, короткий пароль (<8), невалидный email
- [ ] Перезагрузка страницы: токен сохранён → сразу app
- [ ] Logout → возврат на auth-страницу
- [ ] Анимация: плавный переход auth → sidebar → main

## Критерии приёмки
- [ ] Страница регистрации и авторизации имеет единый дизайн (toggle режимов)
- [ ] Регистрация отправляет POST /api/v1/signup с правильным body
- [ ] Логин отправляет POST /api/v1/login/access-token с form-urlencoded
- [ ] После успешного логина токен сохраняется в localStorage
- [ ] После логина auth-форма съезжает влево, sidebar выезжает, main появляется
- [ ] При перезагрузке с валидным токеном — сразу открывается app
- [ ] Ошибки backend отображаются пользователю
- [ ] Валидация на клиенте (email, password min 8)
- [ ] Существующие анимации (mini/full player, навигация) не сломаны
- [ ] Дизайн соответствует стилю Muse (тёмная тема, Rubik)

## Технические заметки
- `api.ts` interceptor уже читает `localStorage.getItem('token')` → нужно сохранять access_token под ключом `token`
- Login использует OAuth2PasswordRequestForm → Content-Type `application/x-www-form-urlencoded`, не JSON
- Backend base URL: `http://127.0.0.1:8000`, префикс `/api/v1`
- Motion (motion/react) уже установлен — использовать для анимаций
- Шрифт Rubik уже подключён в `public/fonts/`

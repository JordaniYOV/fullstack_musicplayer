# План: Проактивное обновление access-токена на фронте (по exp из JWT)

## Контекст
Бэкенд выдаёт access JWT (HS256, payload содержит `exp`) и httponly refresh cookie (path=/auth).
`frontend/src/services/authService.ts` уже умеет: хранить access в localStorage (`token`),
single-flight `refresh()` на POST /auth/refresh, реактивный refresh по 401 + retry.
Проблема: access живёт до истечения, первый запрос после exp падает в 401 и только потом
восстанавливается. Нужен проактивный refresh: читать `exp`, планировать /refresh заранее
(запас ~60 сек), без библиотек.

Важно (мульти-таб): refresh cookie и localStorage общие для всех табов, но бэкенд держит
ОДИН активный refresh token (replay-check). Если два таба одновременно дернут /refresh,
проигравший получит 401. Решение — снапшот-сравнение: перед refresh запомнить текущий
access; при ошибке сравнить с localStorage — если токен уже другой, значит другой таб
обновился, просто перепланировать таймер, НЕ разлогинивать.

## Затронутые компоненты
- frontend/src/services/authService.ts — вся логика (без новых зависимостей)
- frontend/src/context/AuthContext.tsx — запуск мониторинга на старте, реакция на истечение сессии

## Шаги реализации
1. [ ] authService.ts: `decodeJwtExp(token): number | null` — split('.'), base64url-decode
       payload (atob, заменить -_ , добить padding '='), JSON.parse, вернуть exp (сек) или null.
2. [ ] authService.ts: состояние таймера `refreshTimer` + константы
       `REFRESH_MARGIN_MS = 60_000`.
3. [ ] `scheduleProactiveRefresh()`:
       - clearTimeout предыдущего;
       - token = getAccessToken(); нет токена или нет exp → выйти;
       - delayMs = exp*1000 - Date.now() - REFRESH_MARGIN_MS;
       - delayMs <= 0 → вызвать runRefresh() сразу;
       - иначе setTimeout(runRefresh, delayMs).
4. [ ] `runRefresh()` со снапшот-защитой:
       - const before = getAccessToken();
       - try { await refresh(); } catch {
           if (!getAccessToken() || getAccessToken() === before) { clearTokens(); notifySessionExpired(); }
           // иначе: другой таб уже обновился — просто перепланировать
         }
       - после успеха/перепланирования снова scheduleProactiveRefresh().
5. [ ] Централизованно: внутри `saveTokens()` вызывать `scheduleProactiveRefresh()`
       (покрывает login, refresh, retry); внутри `clearTokens()` — отменять таймер.
6. [ ] Мульти-таб синхронизация: `window.addEventListener('storage', ...)` — если ключ
       'token' изменился в другом табе → scheduleProactiveRefresh(). Идемпотентный
       `initSessionMonitoring()` (ставит listener один раз), экспортировать.
7. [ ] Колбэк истечения сессии: `let onSessionExpired: (() => void) | null`,
       сеттер/экспорт; вызывается в notifySessionExpired().
8. [ ] AuthContext.tsx: useEffect на маунте — `authService.initSessionMonitoring()`;
       зарегистрировать `onSessionExpired = () => setIsAuthenticated(false)`.

## Тесты
- [ ] Ручной смоук: на бэке ACCESS_TOKEN_EXPIRE_MINUTES=1, перезапустить; логин →
      в Network видно POST /auth/refresh примерно за 60 сек до exp; новый 'token' в
      localStorage; запросы после ротации идут с новым Bearer.
- [ ] Логаут очищает токен и не оставляет висящих таймеров (нет /refresh после logout).
- [ ] Два таба: второй таб после ротации первым НЕ разлогинивается (storage-событие +
      снапшот-защита).
- [ ] F5 на середине жизни access: после загрузки таймер планируется заново.
- [ ] npm run lint и npm run build без ошибок.

## Критерии приёмки
- [ ] /refresh вызывается проактивно до истечения access, а не только по 401.
- [ ] Реактивный интерцептор 401 остаётся как страховка (не сломан).
- [ ] Истечение refresh-сессии корректно разлогинивает через AuthContext.
- [ ] Нет гонок между табами (одновременный /refresh не выкидывает пользователя).

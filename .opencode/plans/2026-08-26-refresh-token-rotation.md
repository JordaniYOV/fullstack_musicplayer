# План: Ротация refresh-токенов — удаление старого токена из БД

## Контекст
Требуемое поведение: при выпуске нового refresh token старый удаляется из таблицы
RefreshToken, пользователь получает новую пару access+refresh. Факт: старая строка
остаётся в БД, /refresh нестабилен.

### Найденные дефекты
1. **security.py `delete_refresh_token` (гл. причина)**:
   - нет `await session.commit()` — DELETE не персистится сам по себе;
   - `scalar_one_or_none()` бросит `MultipleResultsFound`, если у юзера >1 токена
     (а они накапливаются — см. п.4);
   - `session.delete(None)` упадёт, если строка не найдена;
   - `user_id` приходит **строкой** из JWT (`payload["sub"]`), сравнение с UUID-колонкой
     ненадёжно (asyncpg строг к типам).
2. **login.py `/refresh`:72** — `User = get_user_by_id(session, user_id)` БЕЗ `await`
   (функция async) → `User` = coroutine → `AttributeError` на `User.role.value` → 500.
3. **login.py `/refresh`:65** — `decode_token` бросает `ValueError` (никогда не возвращает
   None) → необработанное исключение → 500 вместо 401 при просроченном/битом токене.
4. **login.py `/login/access-token`** — при каждом логине создаётся новый refresh token,
   старый не удаляется → накопление строк в БД.
5. **login.py `/logout`** — использует тот же сломанный `delete_refresh_token`.
6. Мелочь: `set_refresh_token_cookie(response, refresh_token, expires)` — параметр
   `expires` не используется (max_age берётся из settings).

## Затронутые компоненты
- backend/app/core/security.py — `delete_refresh_token` (переписать), семантика decode
- backend/app/api/routes/open/login.py — `/refresh`, `/login/access-token`, `/logout`
- backend/app/core/services/role_scope.py — без изменений (только get_scopes, файл в порядке)
- backend/app/crud/user.py — без изменений (но /refresh обязан await-ить get_user_by_id)

## Шаги реализации
1. [ ] security.py: переписать `delete_refresh_token(session, user_id: UUID | str)`:
       конвертация `UUID(str(user_id))`; удаление ВСЕХ строк юзера через
       `delete(RefreshToken).where(RefreshToken.user_id == uid)`; `await session.commit()`;
       отсутствие строк — не ошибка
2. [ ] login.py `/refresh`: обернуть `decode_token` в try/except ValueError → 401;
       `user_id = UUID(payload["sub"])`; `User = await get_user_by_id(...)` → 401 если нет;
       удалить старый токен ДО выпуска новых; корректный текст ошибки (не про email/password)
3. [ ] login.py `/login/access-token`: перед `create_refresh_token` удалить существующий
       refresh юзера (политика одной активной сессии)
4. [ ] login.py `/logout`: убедиться, что после фикса п.1 токен реально удаляется
5. [ ] Опционально (безопасность): перед ротацией сверять предъявленный refresh_token
       с сохранённым `token_hash` — защита от replay старой копии JWT
6. [ ] Почистить неиспользуемый параметр `expires` в `set_refresh_token_cookie`

## Тесты
- [ ] pytest: существующие тесты auth (smoke-прогон затронутых файлов)
- [ ] Ручной сценарий: login → в БД 1 токен → /refresh → в БД 1 токен (новый, старый удалён)
      → /logout → 0 токенов
- [ ] Повторные логины не увеличивают число строк
- [ ] /refresh с битым/просроченным токеном → 401, не 500

## Критерии приёмки
- [ ] После /refresh в БД ровно один актуальный refresh token пользователя
- [ ] /logout физически удаляет токен из БД
- [ ] Логины не накапливают токены
- [ ] Ошибки аутентификации /refresh возвращают 401 с внятным detail

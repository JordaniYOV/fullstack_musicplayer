# План: Upload Avatar (профиль пользователя)

## Контекст
Бэкенд-роут `PUT /auth/user/me/avatar` уже реализован: принимает multipart-поле `avatar`
(валидация типа image/png|jpeg и размера <= 5 МБ через pydantic-схему `UploadAvatar`),
байты сохраняются в `User.avatar` + `User.avatar_type` (см. `crud/user.upload_user_avatar`).

Проблема: **нет GET-роута**, чтобы отдать аватар обратно — фронт не может его отобразить.
На фронте аватар в `profile.jsx` — захардкоженная картинка `./images/jake with a coffe mug.png`.

Цель: аватар пользователя в `profile.jsx` оборачивается в кликабельный `motion.div`
(whileHover + onClick), при ховере поверх аватара появляется иконка карандаша,
клик открывает выбор файла -> загрузка на бэк -> обновлённый аватар отображается.

## Затронутые компоненты
- `backend/app/api/routes/auth/user.py` — добавить GET-роут аватара
- `frontend/src/services/authService.ts` — добавить `uploadAvatar()` и `getAvatarUrl()`
- `frontend/src/pages/profile.jsx` — обёртка аватара, ховер-оверлей с карандашом, upload-логика
- `frontend/src/styles/styles.css` — стили оверлея (рядом с `.profile-avatar-container`, строка ~1422)

## Шаги реализации

### Backend (@python-expert)
1. [ ] В `backend/app/api/routes/auth/user.py` добавить:

   ```python
   @router.get("/me/avatar")
   async def get_my_avatar(current_user: CurrentUser):
       if current_user.avatar is None:
           raise HTTPException(status_code=404, detail="Avatar not found")
       return Response(
           content=current_user.avatar,
           media_type=current_user.avatar_type or "image/png",
           headers={"Cache-Control": "no-store"},
       )
   ```

   Импортировать `Response` из `fastapi`. Роут разместить рядом с `PUT /me/avatar`.
   Замечание: в файле есть пути `me/settings` без ведущего слэша (строки 92, 96) —
   их не трогать в рамках этой задачи, но упомянуть как tech debt.

### Frontend (@js-expert)
2. [ ] `frontend/src/services/authService.ts`:
   - `async function uploadAvatar(file: File): Promise<void>` —
     `const fd = new FormData(); fd.append("avatar", file);`
     `await client.put("/user/me/avatar", fd);`
     НЕ выставлять `Content-Type` вручную (axios сам поставит multipart boundary).
     Таймаут клиента 10s — ок.
   - `async function getAvatarUrl(): Promise<string | null>` —
     `client.get("/user/me/avatar", { responseType: "blob" })`, при 404 -> `null`,
     иначе `URL.createObjectURL(blob)`.
   - Экспортировать обе функции в объект `authService`.

3. [ ] `frontend/src/pages/profile.jsx`:
   - state: `avatarUrl` (по умолчанию `./images/jake with a coffe mug.png`), `uploading` (bool).
   - `useEffect`: при маунте вызвать `getAvatarUrl()`, если не null — setState;
     ревокать objectURL при анмаунте/замене.
   - Скрытый `<input type="file" accept="image/png,image/jpeg" ref hidden>`.
   - Обёртка аватара (motion уже импортирован в файле):

     ```jsx
     <motion.div
       className="profile-avatar-container"
       whileHover={{ scale: 1.05 }}
       whileTap={{ scale: 0.97 }}
       onClick={() => fileInputRef.current?.click()}
       style={{ cursor: "pointer" }}
     >
       <img src={avatarUrl} alt="Avatar" />
       <div className="profile-avatar-edit-overlay">
         {/* inline SVG карандаша, path как у lucide pencil */}
       </div>
     </motion.div>
     ```

     Появление карандаша делаем чистым CSS через `:hover` (проще и без лишних ре-рендеров).
   - `onChange` инпута: клиентская валидация (тип png/jpeg, размер <= 5 МБ),
     `setUploading(true)`, `await authService.uploadAvatar(file)`,
     затем `getAvatarUrl()` -> обновить state; ошибки — показать пользователю (alert или тост).
   - Иконка карандаша — inline SVG, без новых зависимостей (lucide-style path).

4. [ ] `frontend/src/styles/styles.css` (после `.profile-avatar-container img`, ~1439):

   ```css
   .profile-avatar-edit-overlay {
       position: absolute; inset: 0; border-radius: 50%;
       background: rgba(0, 0, 0, 0.55);
       display: flex; align-items: center; justify-content: center;
       opacity: 0; transition: opacity 0.2s ease;
       pointer-events: none;
   }
   .profile-avatar-container { position: relative; cursor: pointer; }
   .profile-avatar-container:hover .profile-avatar-edit-overlay { opacity: 1; }
   .profile-avatar-edit-overlay svg { width: 32px; height: 32px; color: #fff; }
   ```

## Тесты
- [ ] Backend: `curl -X PUT .../auth/user/me/avatar -F "avatar=@test.png"` (с Bearer) -> 200 Message; `GET .../me/avatar` -> 200 image/png
- [ ] GET до загрузки -> 404
- [ ] Загрузка >5 МБ / неверного типа -> 422 (валидация UploadAvatar)
- [ ] Frontend: ховер -> карандаш плавно появляется; клик -> диалог выбора файла; выбор png -> аватар обновляется без перезагрузки страницы

## Критерии приёмки
- [ ] Клик на аватар открывает выбор файла
- [ ] При whileHover на аватаре поверх появляется иконка карандаша
- [ ] Выбранный файл уходит на `PUT /auth/user/me/avatar` и сразу отображается
- [ ] После перезагрузки страницы аватар подгружается с бэка (fallback — дефолтная картинка)
- [ ] Невалидный файл (тип/размер) не отправляется, показывается ошибка

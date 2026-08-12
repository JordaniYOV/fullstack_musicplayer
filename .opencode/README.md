# OpenCode Multi-Agent Setup (v3 — чистая версия)

## Установка

1. Скопируйте файлы из этого архива в корень вашего проекта (где папки `backend/` и `frontend/`).

2. Убедитесь, что глобальный skill obsidian-second-brain установлен и настроен. Проверьте:
   ```bash
   opencode --skills
   # или
   cat ~/.config/opencode/opencode.json | grep obsidian
   ```

3. Проверьте названия моделей в `opencode.json`:
   - `openrouter/z-ai/glm-5.2`
   - `openrouter/openai/gpt-5.6-luna`

4. Установите OpenCode (если ещё не установлен):
   ```bash
   curl -fsSL https://opencode.ai/install | bash
   ```

5. Перезапустите OpenCode — плагины установятся автоматически.

## Использование

```bash
opencode
> @orchestrator Проанализируй backend API и спланируй добавление авторизации

# Orchestrator использует команды obsidian-second-brain skill:
# /obsidian-save, /obsidian-find, /obsidian-architect, /obsidian-decision
# Путь к vault skill берёт из СВОЕГО конфига — ничего указывать не нужно.

# После создания плана
> @python-expert Реализуй шаги 1-3 из плана .opencode/plans/auth.md
> @js-expert Добавь форму логина по плану .opencode/plans/auth.md
```

## Почему нет пути к Obsidian

Глобальный skill `obsidian-second-brain` уже содержит путь к vault в своей конфигурации. Orchestrator использует **команды skill'а** (`/obsidian-*`), а не прямой доступ к файлам. Поэтому:
- ❌ Не нужна переменная `OBSIDIAN_VAULT_PATH`
- ❌ Не нужен `external_directory` permission для Obsidian
- ✅ Достаточно разрешить bash-команды `obsidian-*` (если skill использует bash)

## Плагины экономии токенов

| Плагин | Экономия | Описание |
|--------|----------|----------|
| `openslimedit` | 11–45% | Сжимает описания инструментов |
| `opencode-dcp` | 50–70% | Сжимает устаревший контекст |
| `opencode-snip` | 60–90% | Фильтрует вывод bash-команд |

## Важное предупреждение про Luna

GPT-5.6 Luna — лёгкая модель. Для сложного рефакторинга переключайте sub-agent на GLM-5.2 или более мощную модель.

## Структура

```
project-root/
├── backend/
├── frontend/
├── .opencode/
│   └── agents/
│       ├── orchestrator.md   # GLM-5.2: анализ, планирование, Obsidian через skill
│       ├── python-expert.md  # Luna: backend код
│       └── js-expert.md      # Luna: frontend код
├── opencode.json             # Конфиг (агенты + плагины)
├── AGENTS.md                 # Правила проекта
└── .opencodeignore           # Исключения из контекста
```

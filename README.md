# antigravity — сессии хаба на Antigravity (agy) и DeepSeek внутри них

Модуль для [hub by icons8](https://github.com/icons8/hub) — открытого хаба для сессий Claude Code. Без хаба
он не работает: модуль подключается к ядру через точки `launch.env`, `cli` и `doctor`.

Установка на другом хабе (нужны ядро 2.6+, `agy` и вход в аккаунт Antigravity):

```
hub module add https://github.com/sanchopanda/hub-antigravity
hub antigravity setup
hub antigravity doctor
```

Настройки читаются из `HUB_CONFIG`, `HUB_CONFIG_DIR` или системного каталога `~/.config/hub-core`.
На Linux для службы с движком Claude переменную `HUB_CLAUDE` задают в systemd drop-in, затем перечитывают
конфигурацию systemd и перезапускают службу. На хабе с `"host": "codex"` оболочка `bin/codex` переводит
сессии `claude-agy` на протокол agy, остальные вызовы передаёт в `HUB_ANTIGRAVITY_REAL_CODEX` или обычный Codex.
Если у хаба уже есть оболочка Codex, она должна передать вызовы с маршрутом `HUB_MOD_ANTIGRAVITY_ROUTE=1`
в `$HUB_MOD_ANTIGRAVITY_ROOT/codex_bridge.py`. При обновлении модуль переносит установленные записи хука
и MCP в конфигурации agy на актуальную версию.

Спека: `~/.hub-personal/antigravity-research/spec.md`. Версия 0.4.9 — модуль включён в хабе (`HUB_CLAUDE` в службе,
`agy 1.5.18`, `setup` выполнен). Скиллы agy настроены глобально (`~/.gemini/config/skills.json`; без дублей, без мёртвых путей и без связанных рабочих копий проектов; во временной папке данных — тест, стенд — модуль пишет в `<данные>/gemini`, а не в живой `~/.gemini`), исполнители и
мини-хабы идут через мост, их запреты держит хук agy; в верхней полосе страницы хаба работает веб-виджет остатка квоты.

## Ошибки: что видит владелец
Каждая ошибка — одна строка «что случилось — почему — что сделать» (`problems.py`), а не стек и не тишина.
Строка попадает в `hub doctor` и `hub antigravity doctor` / `status` (файл `moddata/antigravity/error.json`), в stderr
процесса модуля (`logs/mod-antigravity.log` ядра) и в результат хода сессии. Случаи: agy не найден; нет входа в
аккаунт; неверный `hub.json` (битый JSON, раздел не объект, неизвестное поле, неверный тип — модуль берёт умолчание);
нет прав на файлы (данные модуля, `~/.gemini/config`, логи); битый `hooks.json`/`skills.json`/`mcp_config.json`
(файл не затирается); необработанное исключение моста или процесса модуля. При обрыве agy (`hung`, `crash`) результат
хода несёт последние 20 строк stderr agy (без ключей) и путь к логу agy: мост запускает agy с `--log-file`
`moddata/antigravity/logs/<беседа>.log` (логи старше 14 дней удаляются).

## Как это устроено
- Модель сессии `claude-agy` (id модели agy — `hub.json` → `antigravity.models`, «default» — agy по умолчанию).
  Только ручной выбор, лестница daybudget и ворота пула poolpass такие сессии не трогают.
  На хабе Codex модель задаётся как `codex/claude-agy`.
- Каталог моделей в фоне строится из `agy models`, кэшируется на 5 минут; команды `state` и `models` читают кэш без ожидания agy. Каталог отдаёт стабильные id
  `claude-agy-<agy-id>`, понятные `displayName` и категории Gemini/Claude/GPT. Это покрывает все модели Gemini,
  Opus/Sonnet 5.5, GPT-OSS и новые модели без правки UI. Модели `*-xhigh` в каталог и селектор
  не попадают (зависают чаще и стоят больше токенов); уже выбранная xhigh-модель работает дальше, усилие xhigh идёт как high.
  Alias `claude-agy-hydrogen` ведёт на
  `gemini-4-hydrogen-high`; служебные `claude-agy`/`Antigravity` в меню моделей не выводятся.
- Селектор модели Antigravity принадлежит модулю (`web/models.js`) и общий для Linux и Mac. В нём показываются
  фактические имена (`Gemini 4 Neon High`, `Claude Opus 5.5 (High)`, `Claude Sonnet 5.5 (High)`), а привязка
  к `agy` ID приходит из snapshot `antigravity_models`.
- Ядро запускает `bin/claude` (`HUB_CLAUDE` в службе хаба). Для обычных сессий — одна проверка и `exec` настоящего
  claude (`bin/real-claude` или `~/.local/bin/claude`). Для `claude-agy` — `bridge.py`: один долгий процесс `agy -p=`
  со stream-json, события agy переводятся в события Claude Code, хуки ядра мост зовёт сам.
- `launch.env` модуля ставит `HUB_MOD_ANTIGRAVITY_ROUTE=1|handoff`, `_MODEL`, `_PYTHON`, `_DATA`.
- Каждый запуск agy (включая каталог моделей и опрос квоты) принадлежит собственной системной сессии. На Linux отдельный процесс-супервизор принимает и очищает потомков даже после отделения в новую сессию или аварии родителя; на macOS очищается группа запуска. Другие сессии хаба не затрагиваются.
- Ограничитель: ≤ `max_sessions` процессов agy (`flock`; в `hub.json` сейчас 5), блок по квоте и входу (`state.json`),
  свои потолки (`caps`), тихие часы (`quiet`). Исполнители на `claude-agy` включены (`antigravity.executors`,
  по умолчанию `true`). Ход сверх `max_sessions` ждёт свободного места и запускается после завершения другого,
  не завершаясь ошибкой. Учёт: `moddata/antigravity/usage.jsonl`. В строке хода есть задержка по этапам, мс:
  `prep_ms` — подготовка моста до записи в agy, `start_ms` — старт нового процесса agy до `init` (есть только
  при `cold: true`), `step_ms` — от записи до первого шага модели, `said_ms` — от сообщения до первого текста ядру.
- Режимы разрешений: `bypassPermissions` → `--dangerously-skip-permissions`; `plan` → `--mode plan`;
  `acceptEdits`/`default` → `--mode accept-edits`; `auto` → `--mode auto`. В headless-режиме (`-p=`) при `accept-edits`
  запись внутри рабочей папки проходит, а команды и запись наружу требуют подтверждения и возвращают `denied_actions`
  (мост переводит это в понятный отказ хода). В `plan` запись блокирует сам режим, а `PreToolUse`-хук держит запреты.
- Запреты ядра (`--disallowedTools`) у agy флага не имеют: `deny.py` переводит их в правила сессии
  (`moddata/antigravity/rules/<uuid>.json`), их держит `PreToolUse`-хук `agy_guard.py` — файлы в папке мини-хаба
  (`write_file`, `write_to_file`, `edit_file`, `replace_file_content`, `multi_replace_file_content`, `sed_file`,
  блокноты и команды записи), `git commit`/`push`, блокноты (`edit_notebook`, `notebook_edit`, `notebook_execution`),
  вопрос владельцу, `pkill`/`killall`/`pgrep`. Что перевести нельзя — сессия идёт в Claude (`route.decide`).
  Постоянно для всех сессий хаба хук запрещает инструменты порождения агентов (`invoke_subagent`, `define_subagent`,
  `browser_subagent`, `run_workflow`, `swarm`, `manage_subagents`), так как подагенты работают с другим
  `conversationId` и обходят правила сессии, `send_message` (достаёт до чужих бесед `agy` по `conversationId`),
  а также запись в сам слой запретов (`rules/`, `~/.gemini/config`).
  Ручной `agy` владельца хук не трогает. Работает и на новой сессии, и после `--resume` (передача от Claude → agy и повторный запуск).
- **Квота по группам моделей (0.4.0).** У agy две группы с отдельными окнами 5 ч и неделя: `gemini` (модели `gemini-*`,
  оркестраторы) и `3p` (`claude-opus-5-5-*`, `claude-sonnet-5-5-*`, `gpt-oss-120b-medium`). Блок (`state.json`,
  `{"blocks": {gemini: …, 3p: …}}`) хранит группу. Ошибка квоты закрывает только группу той модели, на которой пришла
  (мост знает её по id модели хода); вход (`auth`) закрывает обе группы. Старый `state.json` с одним блоком читается как
  блок обеих групп. Перед каждым ходом мост выбирает модель по живой квоте (`quota.pick_model`; данные — кэш
  `quota.json` ≤ 5 мин, иначе один вызов `agy /usage`):
  1. основная модель — id из `antigravity.models` (у `claude-agy` сейчас `gemini-4-hydrogen-high`; для «default» —
     `antigravity.primary_model`, по умолчанию `gemini-4-hydrogen-high`), пока у её группы есть запас — оба окна больше нуля
     и нет действующего блока группы;
  2. иначе — `antigravity.fallback_model` (по умолчанию `claude-sonnet-5-5-high`), если у его группы есть запас;
  3. обе группы пусты — отказ без запуска agy: «Antigravity: квота кончилась в обеих группах (Gemini до 18:13, Claude/GPT до
     18:08)» — ближайшие сбросы по `/usage` или по сроку блока. Нет данных о квоте — модель не меняем.
  Сессии с agy при блоке одной группы лестница daybudget не трогает: `sweep.py` уводит их только когда закрыты обе группы
  (или вход) и возвращает, как только открылась любая. `hub antigravity status` показывает `блок Gemini` и `блок Claude/GPT`
  отдельно (одной строкой, если закрыто всё) и остаток окон из `/usage`; `doctor` — по строке на группу; `unblock` снимает
  все блоки. `owner.notify` о блоке уходит по разу на группу.
  **Смена модели и беседа.** При смене модели между ходами мост закрывает процесс agy (чистый конец stdin) и запускает новый
  с `--conversation <conv>` и новым `--model`: беседа продолжается, а не начинается заново. Проверено живьём на agy 1.5.18
  27.11.2026: беседа, начатая на `claude-sonnet-5-5-high`, продолжилась на `gpt-oss-120b-medium` и на
  `gemini-4-hydrogen-high` — модель помнила факт из первого хода, `conversation_id` не менялся. Новая беседа не нужна.
  **Срок из ошибки.** Живой 429 пишет срок слитно («Resets in 35m32s») — `route.reset_after` читает и такую запись.
- `deepseek_mcp.py` — MCP-сервер `deepseek_ask`; запасной путь без MCP — `bin/deepseek-ask`. Ключ берётся из
  `engines.json` или файла `deepseek-key` в конфигурации хаба с правами `0600`. Деньги — `hub budget --json`,
  потолок инструмента `antigravity.deepseek.day_usd` (0,5 $).
- `sweep.py` — задание расписания: на время блока уводит сессии agy туда, куда ведёт лестница, потом возвращает.
- `handoff.py` — выжимка ходов при смене движка (`agy` → Claude/DeepSeek: оболочка; обратно: мост).
- Для Codex `codex_bridge.py` хранит собственную ветку agy по идентификатору сессии хаба. При переходе с
  Codex открывается отдельная беседа agy, при возвращении на Codex сохраняется его исходная ветка. Режимы
  с интерактивным подтверждением каждого действия и правила проекта `deny/ask` пока не поддержаны:
  адаптер отказывает в запуске. Связные сессии также не запускаются через agy.
- `quota.py` + `web/main.js` + `web/quota.css` — веб-виджет квоты Antigravity в верхней полосе страницы хаба рядом с
  балансом DeepSeek (ключ снимка `antigravity_quota`, слот `topbar`). Фоновый поток опрашивает `agy -p "/usage" --output-format json`
  с кэшем не дольше 5 минут (`moddata/antigravity/quota.json`; те же данные читает выбор модели), показывает окна Gemini и Claude/GPT за 5 часов и неделю
  (процент остатка и время сброса по Москве; при отсутствии времени сброса оно не выводится). Если `agy` не ответил
  или кэш устарел — показывает прочерк `—`, не ошибку. Лимит основного движка хаб показывает отдельно.

## Файлы
`module.json`, `main.py` (`launch.env`, `cli`, `doctor`, `owner.notify` о блоке, опрос квоты), `agycli.py` (`hub antigravity`),
`quota.py`, `web/main.js`, `web/quota.css`, `store.py`, `route.py`, `deny.py`, `translate.py`, `hooks.py`, `bridge.py`,
`handoff.py`, `agy_guard.py`, `deepseek_mcp.py`, `sweep.py`, `setup.py`, `bin/claude`, `bin/deepseek-ask`, `tests/`.

Мост отдаёт незавершённую промежуточную реплику перед вызовом инструмента и просит агента сообщать о существенных шагах. Если agy не передаёт событий не менее минуты, владелец видит сообщение об ожидании, без выдуманного статуса.

## Проверка
- Состояние в живом хабе: `hub antigravity status` и `hub antigravity doctor`.
- Машиночитаемое состояние для оркестратора провайдеров: `hub antigravity state --json` — квота Gemini,
  исчерпание, блокировка, модели, места и их занятость.
- Тесты модуля (гонять здесь со снятыми `ANTHROPIC_*` и `CLAUDE_CODE_OAUTH_TOKEN`):
  `cd ~/.hub-personal/ext/antigravity/tests && env -u ANTHROPIC_AUTH_TOKEN -u ANTHROPIC_API_KEY -u ANTHROPIC_BASE_URL -u CLAUDE_CODE_OAUTH_TOKEN python3 -W ignore -m unittest test_module test_bridge test_shim test_deepseek test_stand test_quota test_groups`
  (на домашнем ПК без ядра хаба падают `test_module`, `test_stand`, манифест в `test_quota` и один тест в `test_deepseek` — их гонять здесь)
- Процесс модуля с ядром: `~/.hub-personal/bin/python3 -W ignore ~/.hub-personal/scratch/modules-back/check_antigravity.py`
- Стенды соседей: `check_daybudget.py`, `check_switch.py`, `check_poolpass.py` там же.

## Состояние, повторная установка и откат
Сейчас модуль включён и работает: `agy` стоит и залогинен, модуль подключён, `hub antigravity setup` выполнен,
`HUB_CLAUDE` прописан в `~/Library/LaunchAgents/com.hub-personal.plist`, модель `claude-agy` → `default`.

Если нужно подключить автоувод сессий при блоке квоты/входа:
```sh
hub schedule add --id antigravity-sweep --every 5m --command "python3 ~/.hub-personal/ext/antigravity/sweep.py"
```

Установка с нуля на чистую машину:
1. Установить `agy` и войти в аккаунт (`agy` в Терминале).
2. `hub module add ~/.hub-personal/ext/antigravity` → `hub antigravity setup` → прописать `antigravity.models` в `hub.json`.
3. Добавить `HUB_CLAUDE=~/.hub-personal/ext/antigravity/bin/claude` в plist службы хаба и перезапустить хаб.

Откат (порядок важен):
1. `hub antigravity sweep --all-back` (или `python3 sweep.py --all-back`) — перевести сессии с `claude-agy*` обратно.
2. Убрать `HUB_CLAUDE` из plist службы и перезапустить хаб.
3. `hub module remove antigravity` и `hub antigravity setup --undo`.

## Допущения «ПРОБА»
Оставшиеся непроверенные живьём места (живая строка ответа при реальном 429/исчерпании квоты и платный вызов `deepseek_ask`): `grep -n ПРОБА *.py` (спека §10).

## Тесты не трогают живые данные
`tests/helpers.py` подменяет `HUB_MOD_ANTIGRAVITY_DATA` и `HUB_STATE_DIR` на временную папку процесса тестов и ставит стража
на `store.data_dir()`: путь в живые данные (`~/.hub-personal/moddata/antigravity` или каталог из окружения запуска) —
красный тест, а не запись. `Sandbox.cleanup()` гасит процессы agy, которые мост запустил в своей сессии, по pid из
журнала фальшивого agy; сам фальшивый agy завершается через 5 минут (страховка).

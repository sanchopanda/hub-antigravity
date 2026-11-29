"""Понятные ошибки модуля antigravity: одна строка «что случилось — почему — что сделать».

Где видна: `hub doctor` и `hub antigravity doctor` / `status` (читают error.json в папке данных модуля), результат хода
(мост пишет ту же строку), stderr процесса (лог ядра logs/mod-antigravity.log). Каждая пойманная ошибка записывается сюда:
в тишине модуль ничего не глотает. Только стандартная библиотека: файл импортируют и мост, и хук, и процесс модуля.
"""
import json
import os
import re
import sys
import time

import store

ERROR_FILE = "error.json"
MAX_LINE = 400


def line(what, why, todo):
    """Одна строка вида «что случилось — почему — что сделать»."""
    why = " ".join(str(why or "причина не названа").split())
    return f"{what} — {why[:200]} — {todo}"[:MAX_LINE]


def module_log():
    """Куда ядро пишет stderr процесса модуля."""
    return os.path.join(store.state_dir(), "logs", "mod-antigravity.log")


class BadConfig(json.JSONDecodeError):
    """Файл настроек agy нельзя прочитать. Подкласс JSONDecodeError (и ValueError): прежние обработчики его ловят;
    текст — одна строка «что — почему — что сделать»."""

    def __init__(self, path, why):
        self.path, self.why = path, str(why)
        self.text = line(f"настройки agy {path} не читаются", self.why,
                         "исправь JSON или удали файл (модуль его не затирает)")
        super().__init__(self.text, "", 0)

    def __str__(self):
        return self.text

    def __reduce__(self):
        return (BadConfig, (self.path, self.why))


def agy_missing(path):
    """agy нет там, где его ищет модуль."""
    return line("Antigravity: agy не установлен", f"{path} не найден или не исполняемый",
                "поставь agy (скрипт установки Google) или задай путь в HUB_MOD_ANTIGRAVITY_AGY; проверка: hub antigravity doctor")


def login_needed(why="agy не вошёл в аккаунт Google"):
    """Нужен вход в аккаунт agy (текст без слов, по которым ядро узнаёт вход Claude)."""
    return line("Antigravity: нужен вход", why, "запусти `agy` в Терминале, войди, затем `hub antigravity unblock`")


def describe(exc, where="модуль"):
    """Строка «что — почему — что сделать» по исключению."""
    if isinstance(exc, BadConfig):
        return str(exc)
    if isinstance(exc, PermissionError):
        target = getattr(exc, "filename", None) or "файл модуля"
        return line(f"нет прав на {target}", exc.strerror or "доступ запрещён",
                    f"проверь владельца и права: ls -ld {target}; затем chmod u+rwX")
    if isinstance(exc, FileNotFoundError):
        target = getattr(exc, "filename", None) or "файл"
        return line(f"не найден {target}", exc.strerror or "файла нет", "восстанови файл или запусти `hub antigravity setup`")
    if isinstance(exc, json.JSONDecodeError):
        return line("битый JSON", f"{exc.msg}, строка {exc.lineno}", "исправь файл и повтори")
    return line(f"Сбой: {where}", f"{type(exc).__name__}: {exc}",
                f"смотри {module_log()} и запусти `hub antigravity doctor`")


# --- файл статуса ------------------------------------------------------------------------------------------------

def _path():
    return os.path.join(store.data_dir(), ERROR_FILE)


def current():
    """{вид: {"line", "at"}} — ошибки, которые модуль видит сейчас."""
    try:
        data = store.read_json(_path())
    except OSError:
        return {}
    out = {}
    for kind, rec in (data if isinstance(data, dict) else {}).items():
        if isinstance(rec, dict) and isinstance(rec.get("line"), str):
            out[kind] = rec
    return out


def record(kind, text, now=None):
    """Записать причину в error.json и в stderr. -> True, если запись новая или изменилась (повтор не засоряет лог)."""
    try:
        have = current()
    except Exception:  # noqa: BLE001 — статус не должен ронять того, кто его пишет
        have = {}
    new = have.get(kind, {}).get("line") != text
    if new:
        print(f"antigravity: {text}", file=sys.stderr, flush=True)
    try:
        have[kind] = {"line": text, "at": time.time() if now is None else now}
        store.write_json(_path(), have)
    except Exception as e:  # noqa: BLE001 — записать некуда (нет прав): строка уже в stderr, это и называем
        print(f"antigravity: {line('не записал error.json', e, 'проверь права на папку данных модуля')}",
              file=sys.stderr, flush=True)
    return new


def clear_prefix(prefix):
    """Убрать все причины вида prefix* (набор причин одного источника меняется целиком)."""
    try:
        have = current()
        left = {k: v for k, v in have.items() if not k.startswith(prefix)}
        if left != have:
            store.write_json(_path(), left)
    except Exception:  # noqa: BLE001 — снять нечего или негде: следующий проход попробует ещё раз
        pass


def sync_set(prefix, issues):
    """Набор причин одного источника (виды prefix0, prefix1…): новые записываются, ушедшие снимаются; без изменений —
    ни записи, ни строки в stderr. -> список строк."""
    have = {k: v["line"] for k, v in current().items() if k.startswith(prefix)}
    if sorted(have.values()) != sorted(issues):
        clear_prefix(prefix)
        for i, text in enumerate(issues):
            record(f"{prefix}{i}", text)
    return issues


def sync_settings_issues():
    """Причины по hub.json -> error.json (виды hub-json.N). -> список строк."""
    return sync_set("hub-json.", settings_issues())


def clear(kind):
    """Причина ушла: убрать её из error.json."""
    try:
        have = current()
        if kind in have:
            have.pop(kind)
            store.write_json(_path(), have)
    except Exception:  # noqa: BLE001 — снять нечего или негде: следующий проход попробует ещё раз
        pass


def report(kind, exc, where="модуль"):
    """Пойманное исключение: строка в error.json и stderr. -> строка."""
    text = describe(exc, where)
    record(kind, text)
    return text


def run_step(kind, fn, where="модуль"):
    """Выполнить шаг цикла: сбой -> report(kind), успех -> причина снимается. -> результат или None."""
    try:
        got = fn()
    except Exception as e:  # noqa: BLE001 — каждый шаг независим; причина записана, не проглочена
        report(kind, e, where)
        return None
    clear(kind)
    return got


# --- проверки настроек и прав --------------------------------------------------------------------------------------

def _type_name(default):
    if isinstance(default, bool):
        return "true/false"
    if isinstance(default, (int, float)):
        return "число"
    if default is None:
        return "строка"
    if isinstance(default, dict):
        return "объект"
    return "строка"


def settings_issues():
    """Строки о hub.json: битый JSON, раздел antigravity не объект, неизвестные поля, поля неверного типа."""
    path = store.hub_json_path()
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return []
    except OSError as e:
        return [describe(e)]
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError as e:
        return [line(f"{path} не читается как JSON", e, "исправь запятую или скобку (python3 -m json.tool); модуль пока берёт умолчания")]
    if not isinstance(data, dict):
        return [line(f"{path}: корень не объект", f"там {type(data).__name__}", "верни {...} (объект)")]
    raw = data.get(store.NAME)
    if raw is None:
        return []
    if not isinstance(raw, dict):
        return [line(f"{path}: раздел antigravity не объект", f"там {type(raw).__name__}",
                     'запиши "antigravity": {...}; модуль пока берёт умолчания')]
    out = []
    for key, value in raw.items():
        if key not in store.DEFAULTS:
            out.append(line(f"в hub.json неизвестное поле antigravity.{key}", "модуль его не знает и пропускает",
                            "проверь опечатку; известные: " + ", ".join(sorted(store.DEFAULTS))))
        elif not store._kind_ok(value, store.DEFAULTS[key]):
            out.append(line(f"в hub.json у antigravity.{key} неверный тип", f"там {type(value).__name__}",
                            f"нужен {_type_name(store.DEFAULTS[key])}; модуль берёт умолчание"))
    models = raw.get("models")
    if isinstance(models, dict):
        for k, v in models.items():
            if v is not None and not isinstance(v, str):
                out.append(line(f"в hub.json у antigravity.models.{k} неверный тип", f"там {type(v).__name__}",
                                'нужна строка (id модели agy, "default" или "")'))
    return out


def access_issues(base=None):
    """Строки о правах: папка данных модуля, папка настроек agy и их файлы, папка логов."""
    import setup as agy_setup   # setup импортирует problems: здесь, а не вверху
    out = []

    def need(path, mode, what):
        if os.path.exists(path) and not os.access(path, mode):
            out.append(line(f"нет прав на {what} {path}", "у процесса модуля нет нужного доступа",
                            f"выдай права: chmod u+rwX {path} (владелец должен быть тем же пользователем, что запускает хаб)"))

    try:
        data = store.data_dir()
    except OSError as e:
        out.append(describe(e))
        data = None
    if data:
        need(data, os.R_OK | os.W_OK | os.X_OK, "папку данных модуля")
        for name in ("state.json", "convs.json", "usage.jsonl", ERROR_FILE):
            need(os.path.join(data, name), os.R_OK | os.W_OK, "файл состояния")
        need(os.path.join(data, "logs"), os.R_OK | os.W_OK | os.X_OK, "папку логов agy")
    cfg = os.path.join(agy_setup.gemini_dir(base), "config")
    need(cfg, os.R_OK | os.W_OK | os.X_OK, "папку настроек agy")
    for kind, path in agy_setup.paths(agy_setup.gemini_dir(base)).items():
        need(path, os.R_OK | os.W_OK, "файл настроек agy")
    return out


def agy_config_issues(base=None):
    """Строки о битых файлах hooks.json / skills.json / mcp_config.json / settings.json agy."""
    import setup as agy_setup
    out = []
    for kind, path in agy_setup.paths(agy_setup.gemini_dir(base)).items():
        try:
            agy_setup.read(path)
        except BadConfig as e:
            out.append(str(e))
        except OSError:
            continue       # права — отдельная строка в access_issues
    return out


# --- маска секретов и хвост stderr ----------------------------------------------------------------------------------

SECRET = re.compile(
    r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=\-]{6,}"
    r"|(\b[A-Za-z0-9_.\-]*(?:key|token|secret|password|passwd|authorization)[A-Za-z0-9_.\-]*\s*[=:]\s*)(?:bearer\s+)?[^\s,;\"']{8,}"
    r"|\b(?:sk-|AIza|ya29\.|ghp_|gho_|xox[bap]-)[A-Za-z0-9._\-]{10,}"
)


def mask(text):
    """Строка без ключей: Bearer …, *KEY/*TOKEN/*SECRET=… и узнаваемые префиксы ключей."""
    def sub(m):
        if m.group(1):
            return m.group(1) + "***"
        if m.group(2):
            return m.group(2) + "***"
        return "***"
    return SECRET.sub(sub, str(text or ""))


def stderr_block(tail, limit=20, width=300):
    """Хвост stderr agy для результата хода: последние строки, без ключей и без слов, по которым ядро узнаёт вход Claude."""
    import route
    rows = [route.CORE_TEXT.sub("…", mask(r.rstrip())[:width]) for r in list(tail or [])[-limit:] if str(r).strip()]
    return "\n".join(rows) if rows else "(stderr agy пуст)"

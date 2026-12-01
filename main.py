"""Модуль antigravity: сессии хаба на Antigravity (agy) и DeepSeek внутри них (спека ~/.hub-personal/antigravity-research/spec.md).

Точки: launch.env (маршрут сессии: ставит переменные оболочке bin/claude), cli (`hub antigravity …`), doctor. Сам модуль
сессии не запускает: их запускает ядро через оболочку (HUB_CLAUDE в службе хаба — это включает владелец, §2.5).
Ещё одна работа в процессе: один раз сообщить владельцу о новом блоке (квота / вход) — owner.notify с dedup_key.
"""
import os
import signal
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("HUB_REPO") or os.getcwd())   # ядро: hub-up даёт HUB_REPO и PYTHONPATH
sys.path.insert(0, HERE)
from core import hubmod  # noqa: E402

import agy_process  # noqa: E402
import agycli as agy_cmd  # noqa: E402
import handoff  # noqa: E402
import problems  # noqa: E402
import quota  # noqa: E402
import setup as agy_setup  # noqa: E402
import store  # noqa: E402

POLL = 15


def default_model():
    """Модель по умолчанию хаба: верхний model или codex.model на хабе Codex."""
    data = store.hub_data()
    codex = data.get("codex") if isinstance(data.get("codex"), dict) else {}
    return data.get("model") or codex.get("model")


def launch(req, cfg=None, default=None):
    """Ответ launch.env: {} — сессия не наша; иначе {env}: маршрут для оболочки bin/claude (§2.4).

    - модель сессии с agy и id модели известен — ROUTE=1, MODEL=<id agy> ("" — agy по умолчанию);
    - модель не agy, сессия поднимается с resume, и после последнего хода Claude были ходы agy — ROUTE=handoff:
      оболочка передаст итог (§6.3);
    - иначе ничего: оболочка сразу exec настоящего claude.
    Сбой здесь не должен ломать чужие сессии: любая ошибка — {}."""
    cfg = cfg or store.settings()
    asked = req.get("model") or default
    base = {"HUB_MOD_ANTIGRAVITY_PYTHON": sys.executable, "HUB_MOD_ANTIGRAVITY_DATA": store.data_dir()}
    if store.is_agy_model(asked, cfg):
        mid = store.agy_model(asked, cfg)
        if mid is None:
            return {}       # id модели не задан: claude откажет понятной ошибкой модели, сессия не уйдёт молча на Sonnet
        # "" ядро вырезает из окружения (modrun: пустая строка удаляет переменную) — по умолчанию agy шлём метку "default"
        env = {**base, "HUB_MOD_ANTIGRAVITY_ROUTE": "1", "HUB_MOD_ANTIGRAVITY_MODEL": mid or "default",
               "HUB_MOD_ANTIGRAVITY_ROOT": HERE,
               "HUB_MOD_ANTIGRAVITY_NAME": str(asked)}
        if req.get("kind") in ("work", "hub"):
            env["HUB_MOD_ANTIGRAVITY_CODEX_WORK"] = "1"
        return {"env": env}
    if req.get("resume") and req.get("session"):
        uuid = next((u for u, rec in store.read_json(store.convs_path()).items()
                     if isinstance(rec, dict) and rec.get("session") == req["session"]), None)
        if uuid and handoff.pending(uuid):
            return {"env": {**base, "HUB_MOD_ANTIGRAVITY_ROUTE": "handoff"}}
    return {}


@hubmod.hook("launch.env")
def launch_env(req):
    try:
        got = launch(req, default=default_model())
    except Exception as e:   # noqa: BLE001 — сбой модуля не должен ронять запуск чужих сессий
        problems.report("launch.env", e, "точка launch.env")
        return {}
    problems.clear("launch.env")
    return got


@hubmod.hook("cli")
def cli(req):
    return agy_cmd.handle(req.get("args"), caller_owner=bool((req.get("caller") or {}).get("owner")))


@hubmod.hook("doctor")
def doctor(req):
    return agy_cmd.doctor()


NOTIFIED = "notified"


def watch_once(now=None):
    """Новый блок группы — один owner.notify на него (dedup_key по времени записи). Возвращает отправленные ключи."""
    sent = []
    for group, rec in store.blocks(now).items():
        key = f"antigravity-{rec['reason']}-{group}:{int(rec.get('at') or 0)}"
        mark = f"{NOTIFIED}.{group}"
        if hubmod.state.get(mark) == key:
            continue
        label = store.GROUP_LABEL.get(group, group)
        hubmod.fact("owner.notify", {"title": f"Antigravity ({label})", "text": rec.get("text") or "блок Antigravity",
                                     "id": f"antigravity-{rec['reason']}-{group}", "topic": "Antigravity", "urgency": "later"},
                    dedup_key=key)
        hubmod.state.set(mark, key)
        sent.append(key)
    return sent


def quota_loop():
    """Отдельный поток опроса `agy /usage` (кэш <= 5 мин), чтобы не тормозить watch_once и хуки модуля."""
    poller = quota.Poller(hubmod.state.set)
    problems.run_step("quota", poller.prime, "опрос квоты agy")
    while True:
        try:
            poller.step()
        except Exception as e:  # noqa: BLE001 — один плохой проход не останавливает опрос
            problems.report("quota", e, "опрос квоты agy")
            time.sleep(quota.REFRESH_FAIL)
            continue
        problems.clear("quota")
        time.sleep(poller.wait_seconds())


def loop_pass():
    """Один проход фонового цикла. Каждый шаг независим: сбой одного называется (error.json, stderr) и не мешает остальным."""
    def catalog():
        cat = {"models": agy_cmd.model_catalog(), "aliases": store.settings().get("models") or {}}
        if hubmod.state.get("antigravity_models") != cat:
            hubmod.state.set("antigravity_models", cat)

    problems.run_step("settings", problems.sync_settings_issues, "проверка hub.json")
    problems.run_step("catalog", catalog, "каталог моделей agy")
    problems.run_step("agy-config", agy_setup.sync_managed_paths, "настройки agy (hooks.json, mcp_config.json)")
    problems.run_step("watch", watch_once, "уведомление о блоке")
    problems.run_step("agy-skills", agy_setup.sync_skills, "скиллы в настройках agy")   # слой хаба или проект изменились
    problems.run_step("access", _access_pass, "проверка прав")
    problems.run_step("logs", store.prune_logs, "чистка логов agy")


def _access_pass():
    problems.sync_set("access.", problems.access_issues())


@hubmod.on_ready
def loop():
    threading.Thread(target=quota_loop, name="antigravity-quota", daemon=True).start()
    while True:
        try:
            loop_pass()
        except Exception as e:  # noqa: BLE001 — сам проход не должен останавливать слежение
            problems.report("loop", e, "цикл модуля")
        time.sleep(POLL)


def crash_exit(e):
    """Процесс модуля не умирает молча: причина — строка в error.json (её читают hub doctor и hub antigravity status),
    stderr (лог ядра) и код 1; ядро после выхода пишет module.error и перезапускает модуль."""
    print(f"antigravity: модуль остановлен — {problems.report('module', e, 'процесс модуля')}", file=sys.stderr, flush=True)
    return 1


if __name__ == "__main__":
    def stop_module(*_):
        agy_process.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop_module)
    try:
        hubmod.run()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 — любое необработанное исключение процесса модуля называется
        sys.exit(crash_exit(exc))

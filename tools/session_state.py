#!/usr/bin/env python3
"""Собирает docs/SESSION_STATE.md и docs/AGENT_CHECKPOINTS.json из Git и контрольных точек агентов.
Запуск: python3 tools/session_state.py ["текущее действие координатора"]"""
import datetime
import json
import pathlib
import subprocess
import sys

root = pathlib.Path(__file__).resolve().parent.parent
def git(*a, cwd=root):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True).stdout.strip()
agents = {}
for n, br in [("01", "agent/01-architecture-security"), ("02", "agent/02-financial-core"), ("03", "agent/03-business-finance"), ("04", "agent/04-frontend"), ("05", "agent/05-ai-audit-qa")]:
    cp = {}
    raw = git("show", f"{br}:docs/checkpoints/agent-{n}.json")
    if raw:
        try: cp = json.loads(raw)
        except Exception: cp = {"error": "контрольная точка не читается"}
    agents[f"AGENT-{n}"] = {"branch": br, "head": git("rev-parse", "--short", br), "head_subject": git("log", "-1", "--format=%s", br),
                           "ahead_of_integration": git("rev-list", "--count", f"HEAD..{br}"), "checkpoint": cp}
(root / "docs/AGENT_CHECKPOINTS.json").write_text(json.dumps({"generated": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"), "integration_head": git("rev-parse", "--short", "HEAD"), "agents": agents}, ensure_ascii=False, indent=1), encoding="utf-8")
rm = json.loads((root / "docs/ROADMAP.json").read_text(encoding="utf-8"))
doing = sys.argv[1] if len(sys.argv) > 1 else rm.get("now", "")
L = ["# Состояние сессии\n", f"Собрано автоматически (`tools/session_state.py`): {datetime.datetime.now(datetime.UTC):%d.%m.%Y %H:%M} UTC.\n",
     f"- **Этап:** {rm['stage']}", f"- **Координатор сейчас:** {doing}", f"- **Интеграционная ветка:** `develop` = рабочая ветка сессии `{git('branch', '--show-current')}`, HEAD `{git('rev-parse', '--short', 'HEAD')}`",
     f"- **Незакоммиченное в интеграционном каталоге:** {len(git('status', '--porcelain').splitlines())} файлов", "",
     "## Агенты\n", "| Агент | Ветка | HEAD | Не слито коммитов | Текущая задача | Последняя завершённая | Следующее действие | Тесты |", "|---|---|---|---|---|---|---|---|"]
for a, v in agents.items():
    c = v["checkpoint"]
    L.append(f"| {a} | `{v['branch']}` | `{v['head']}` | {v['ahead_of_integration']} | {c.get('current_task', '—')} | {c.get('last_completed', '—')} | {c.get('next_action', '—')} | {c.get('test_results', '—')} |")
L += ["", "## Задачи в работе и на проверке\n"] + [f"- {t['id']} · {t['title']} — {rm['statuses'][t['status']]}" for t in rm["tasks"] if t["status"] in ("in_progress", "review")]
L += ["", "## Последние коммиты интеграционной ветки\n", "```", git("log", "--oneline", "-12"), "```", "", "Порядок восстановления — `docs/HANDOVER.md`; ближайшие действия — `docs/NEXT_ACTIONS.md`."]
(root / "docs/SESSION_STATE.md").write_text("\n".join(L) + "\n", encoding="utf-8")
print("session state written")

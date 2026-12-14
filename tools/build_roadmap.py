#!/usr/bin/env python3
"""Центр управления разработкой. Единственный источник — docs/ROADMAP.json.

  python3 tools/build_roadmap.py                      пересобрать ROADMAP.md, ROADMAP.html, MILESTONES.md
  python3 tools/build_roadmap.py set ID key=value ...  изменить задачу и пересобрать
     ключи: status, verified(true/false) — проверено координатором, accepted(true/false) — принято независимо AGENT-05, actual_start, actual_end, tests, blocked_reason, title, commit(+добавить хэш)
"""
import json
import pathlib
import sys

root = pathlib.Path(__file__).resolve().parent.parent / "docs"
src = root / "ROADMAP.json"
data = json.loads(src.read_text(encoding="utf-8"))

if len(sys.argv) > 2 and sys.argv[1] == "set":
    t = next(x for x in data["tasks"] if x["id"] == sys.argv[2])
    for kv in sys.argv[3:]:
        k, v = kv.split("=", 1)
        if k == "commit":
            if v not in t["commits"]: t["commits"].append(v)
        elif k in ("verified", "accepted"): t[k] = v.lower() == "true"
        else: t[k] = v
    src.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

ST = data["statuses"]; tracks = {t["id"]: t for t in data["tasks"] and data["tracks"]}; waves = data["waves"]
tasks = data["tasks"]
def pct(ts):
    ts = list(ts); dn = sum(1 for t in ts if t["status"] == "done" and t.get("verified"))
    return {"done": dn, "total": len(ts), "pct": round(100 * dn / len(ts)) if ts else 0}
code = [t for t in tasks if t["kind"] == "code"]
m = {"platform": pct(code),
     "T1": pct(t for t in code if t["wave"] == "T1"), "T2": pct(t for t in code if t["wave"] == "T2"), "T3": pct(t for t in code if t["wave"] == "T3"),
     "design": pct(t for t in tasks if t["track"] == "DESIGN"),
     "testing": pct(t for t in code if t["track"] == "A5"),
     "pilot": pct(t for t in tasks if t["wave"] == "T1" and t["kind"] in ("code", "gate")),
     "security": pct(t for t in code if "security" in t.get("areas", [])),
     "infra": pct(t for t in code if "infra" in t.get("areas", [])),
     "backup": pct(t for t in code if "backup" in t.get("areas", [])),
     "history": pct(t for t in code if "history" in t.get("areas", [])),
     "T1_accepted": (lambda ts: {"done": sum(1 for t in ts if t["status"] == "done" and t.get("verified") and t.get("accepted")), "total": len(ts), "pct": round(100 * sum(1 for t in ts if t["status"] == "done" and t.get("verified") and t.get("accepted")) / len(ts)) if ts else 0})([t for t in code if t["wave"] == "T1"]),
     "design_integration": pct(t for t in code if t["id"] == "A4-11"),
     "levels": {w: {"total": len([t for t in code if t["wave"] == w]),
                    "implemented": sum(1 for t in code if t["wave"] == w and t["status"] == "done"),
                    "verified": sum(1 for t in code if t["wave"] == w and t["status"] == "done" and t.get("verified")),
                    "accepted": sum(1 for t in code if t["wave"] == w and t["status"] == "done" and t.get("verified") and t.get("accepted"))}
                for w in ("T1", "T2", "T3")},
     "agents": {tr["id"]: pct(t for t in code if t["track"] == tr["id"]) for tr in data["tracks"] if tr["id"] not in ("ORCH", "DESIGN")},
     "counts": {s: sum(1 for t in tasks if t["status"] == s) for s in ST}}
data["metrics"] = m
L = {"platform": "Платформа в целом", "T1": "T1 — разработка (проверено координатором)", "T1_accepted": "T1 — независимая приёмка (не автор задачи)", "T2": "T2", "T3": "T3", "design": "Дизайн (Claude Designer)", "design_integration": "Интеграция дизайна", "testing": "Тестирование", "security": "Безопасность", "infra": "Серверная инфраструктура", "backup": "Резервное копирование", "history": "Импорт истории 2026", "pilot": "Готовность к пилотному запуску"}
f = lambda x: f"{x['pct']} % ({x['done']} из {x['total']})"

md = ["# Дорожная карта IT-HONA FINANCE\n", f"Обновлено: {data['updated']}. Источник: `docs/ROADMAP.json`; интерактивная версия: `docs/ROADMAP.html`.\n",
      f"> {data['note']}\n", f"**Этап:** {data['stage']}  \n**Сейчас:** {data['now']}  \n**Далее:** {data['next']}  \n**Прогноз:** {data['forecast']}\n",
      "## Готовность (по проверенным задачам с кодом)\n", "| Показатель | Готовность |", "|---|---|"]
md += [f"| {L[k]} | {f(m[k])} |" for k in L]
md += ["\nПилот считается по задачам T1 с кодом и приёмочному рубежу GATE-P; T1 — только по задачам с кодом (рубеж не входит), поэтому у пилота на одну задачу больше.\n",
       "## Уровни приёмки\n", "| Волна | Всего задач с кодом | Реализовано | Проверено координатором | Принято независимо (AGENT-05) |", "|---|---|---|---|---|"]
md += [f"| {w} | {v['total']} | {v['implemented']} | {v['verified']} | {v['accepted']} |" for w, v in m["levels"].items()]
md += ["\n| Агент | Готовность |", "|---|---|"]
md += [f"| {tracks[k]['title']} — {tracks[k]['role']} | {f(v)} |" for k, v in m["agents"].items()]
ps = data.get("physical_server", [])
if ps:
    PS = {"done": "выполнено", "partial": "частично", "blocked": "заблокировано", "planned": "впереди"}
    pdn = sum(1 for x in ps if x["state"] == "done")
    m["physical_server"] = {"done": pdn, "total": len(ps), "pct": round(100 * pdn / len(ps))}
    md += [f"\n## PHYSICAL SERVER READINESS — {f(m['physical_server'])}\n", "Засчитывается только «выполнено» с подтверждением; проверки в CI и в контейнере разработки не считаются проверкой сервера компании.\n",
           "| ID | Пункт | Состояние | Подтверждение / что нужно |", "|---|---|---|---|"]
    md += [f"| {x['id']} | {x['title']} | {PS[x['state']]} | {x['evidence']} |" for x in ps]
md += ["\n## Задачи по статусам\n", "| Статус | Задач |", "|---|---|"] + [f"| {ST[s]} | {n} |" for s, n in m["counts"].items()]
bl = [t for t in tasks if t["status"] == "blocked"]
if bl:
    md += ["\n## Заблокировано\n", "| ID | Задача | Причина |", "|---|---|---|"] + [f"| {t['id']} | {t['title']} | {t['blocked_reason'] or '—'} |" for t in bl]
md += ["\n## Критический путь\n", " → ".join(t["id"] for t in tasks if t.get("critical")) + "\n"]
for w in waves:
    ts = [t for t in tasks if t["wave"] == w["id"]]
    md += [f"\n## {w['title']} — {w['dates']}\n", "| ID | Задача | Ответственный | Зависит от | План | Факт | Статус | Проверено | Принято | Тесты | Коммиты |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in ts:
        plan = f"{t['planned_start']}–{t['planned_end']}" if t["planned_start"] else "—"
        fact = f"{t['actual_start']}–{t['actual_end']}" if t["actual_start"] else "—"
        cm = ", ".join(f"[{c[:7]}]({data['repo']}/commit/{c})" for c in t["commits"]) or "—"
        crit = " ⚑" if t.get("critical") else ""
        md.append(f"| {t['id']}{crit} | {t['title']} | {tracks[t['track']]['title']} | {', '.join(t.get('deps', [])) or '—'} | {plan} | {fact} | {ST[t['status']]} | {'да' if t.get('verified') else '—'} | {'да' if t.get('accepted') else '—'} | {t['tests'] or '—'} | {cm} |")
(root / "ROADMAP.md").write_text("\n".join(md) + "\n", encoding="utf-8")

ms = ["# Контрольные точки\n", f"Обновлено: {data['updated']}. Собирается из `docs/ROADMAP.json`.\n", "| Дата | Событие | Состояние |", "|---|---|---|"]
ms += [f"| {x['date']} | {x['title']} | {x.get('state', 'впереди')} |" for x in data["milestones"]]
(root / "MILESTONES.md").write_text("\n".join(ms) + "\n", encoding="utf-8")

tpl = (pathlib.Path(__file__).parent / "roadmap_template.html").read_text(encoding="utf-8")
(root / "ROADMAP.html").write_text(tpl.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")
print("tasks:", len(tasks), "| platform", f(m["platform"]), "| T1", f(m["T1"]))

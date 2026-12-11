#!/usr/bin/env python3
"""Собирает docs/ROADMAP.md и docs/ROADMAP.html из docs/ROADMAP.json (единственный источник)."""
import json, pathlib, html
root = pathlib.Path(__file__).resolve().parent.parent / "docs"
data = json.loads((root / "ROADMAP.json").read_text(encoding="utf-8"))
ST = data["statuses"]; tracks = {t["id"]: t for t in data["tracks"]}; waves = data["waves"]

md = [f"# Дорожная карта IT-HONA FINANCE\n", f"Обновлено: {data['updated']}. Источник: `docs/ROADMAP.json`; интерактивная версия: `docs/ROADMAP.html`.\n",
      f"> {data['note']}\n", "## Волны\n", "| Волна | Содержание | Срок | Задач | Готово |", "|---|---|---|---|---|"]
for w in waves:
    ts = [t for t in data["tasks"] if t["wave"] == w["id"]]
    md.append(f"| **{w['title']}** | {w['summary']} | {w['dates']} | {len(ts)} | {sum(t['status']=='done' for t in ts)} |")
for w in waves:
    md += [f"\n## {w['title']} — {w['dates']}\n", "| ID | Задача | Направление | Зависит от | Статус |", "|---|---|---|---|---|"]
    for t in data["tasks"]:
        if t["wave"] == w["id"]:
            md.append(f"| {t['id']} | {t['title']} | {tracks[t['track']]['title']} | {', '.join(t.get('deps', [])) or '—'} | {ST[t['status']]} |")
md += ["\n## Контрольные точки\n", "| Дата | Событие |", "|---|---|"] + [f"| {m['date']} | {m['title']} |" for m in data["milestones"]]
(root / "ROADMAP.md").write_text("\n".join(md) + "\n", encoding="utf-8")

tpl = (pathlib.Path(__file__).parent / "roadmap_template.html").read_text(encoding="utf-8")
payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
(root / "ROADMAP.html").write_text(tpl.replace("/*__DATA__*/null", payload), encoding="utf-8")
print("tasks:", len(data["tasks"]))

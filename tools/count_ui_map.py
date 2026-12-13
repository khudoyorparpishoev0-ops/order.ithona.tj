#!/usr/bin/env python3
"""Пересчёт страниц и модальных окон docs/UI_PAGE_MAP.md по строкам таблиц.

Запуск: python3 tools/count_ui_map.py [--check]
--check: код выхода 1, если сводка §0.2 или число окон в тексте расходятся с таблицами.
Правила: страница — строка `| P-xxx |` в разделах 1–16; волна — первая ячейка, начинающаяся с T1/T2/T3;
окно — строка `| M-xxx |` в разделе 17, диапазон `M-a…M-b` даёт b−a+1 окон; роль страницы — её код
(CEO/CSH/ACC/ENG/REQ) в столбце «Роли» или слово «все»; в разделе 7 столбца «Роли» нет — только CEO;
страницы «аноним» в счёт ролей не входят.
"""
import re
import sys
from collections import OrderedDict
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "UI_PAGE_MAP.md"
ROLES = ["CEO", "CSH", "ACC", "ENG", "REQ"]


def parse(text):
    sections, modals, section, part = OrderedDict(), [], None, None
    pages = []
    for line in text.splitlines():
        m = re.match(r"^## (\d+)\. (.+)$", line)
        if m:
            n = int(m.group(1))
            part = "pages" if 1 <= n <= 16 else ("modals" if n == 17 else None)
            section = f"{n}. {m.group(2)}"
            if part == "pages":
                sections[section] = {"T1": 0, "T2": 0, "T3": 0}
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if part == "pages" and re.match(r"^P-\d{3}$", cells[0]):
            wave = next((c[:2] for c in cells[2:] if re.match(r"^T[123]\b", c)), None)
            if wave is None:
                raise SystemExit(f"нет волны: {cells[0]}")
            sections[section][wave] += 1
            roles_cell = cells[3] if len(cells) >= 9 else "CEO"
            if "аноним" in roles_cell:
                roles = set()
            elif re.search(r"(^|\W)все(\W|$)", roles_cell):
                roles = set(ROLES)
            else:
                roles = {r for r in ROLES if re.search(rf"\b{r}\b", roles_cell)}
                roles.add("CEO") if not roles else None
            # доступ «по объекту»: роль в ячейке не названа, страница открывается по правам на конкретный объект
            by_object = bool(re.search(r"по правам|по матрице|участники|автор|ответственный", roles_cell))
            pages.append((cells[0], wave, roles, by_object))
        elif part == "modals" and re.match(r"^M-\d{3}", cells[0]):
            r = re.match(r"^M-(\d{3})\s*…\s*M-(\d{3})", cells[0])
            modals.append(int(r.group(2)) - int(r.group(1)) + 1 if r else 1)
    return sections, pages, modals


def main():
    text = DOC.read_text(encoding="utf-8")
    sections, pages, modals = parse(text)
    total = {w: sum(s[w] for s in sections.values()) for w in ("T1", "T2", "T3")}
    print("Раздел | Страниц | T1 | T2 | T3")
    for name, s in sections.items():
        print(f"{name} | {sum(s.values())} | {s['T1']} | {s['T2']} | {s['T3']}")
    print(f"Итого | {len(pages)} | {total['T1']} | {total['T2']} | {total['T3']}")
    print("Роль | Страниц | T1 | T2 | T3  (роль названа явно или «все»)")
    role_rows = {}
    for r in ROLES:
        mine = [p for p in pages if r in p[2]]
        role_rows[r] = [len(mine)] + [sum(1 for p in mine if p[1] == w) for w in ("T1", "T2", "T3")]
        print(f"{r} | " + " | ".join(map(str, role_rows[r])))
    obj = [p[0] for p in pages if p[3]]
    print(f"Страниц с доступом по объекту (не роли): {len(obj)} — {', '.join(obj)}")
    print(f"Модальных окон: строк {len(modals)}, окон {sum(modals)}")
    if "--check" in sys.argv:
        bad = []
        m = re.search(r"\| \*\*Итого\*\* \| \*\*(\d+)\*\* \| \*\*(\d+)\*\* \| \*\*(\d+)\*\* \| \*\*(\d+)\*\* \|", text)
        if not m or [int(x) for x in m.groups()] != [len(pages), total["T1"], total["T2"], total["T3"]]:
            bad.append("итог сводки §0.2")
        for name, s in sections.items():
            num = name.split(".")[0]
            row = re.search(rf"^\| {num}\. [^|]+\| (\d+) \| (\S+) \| (\S+) \| (\S+) \|", text, re.MULTILINE)
            vals = [int(row.group(1))] + [0 if v == "—" else int(v) for v in row.groups()[1:]] if row else None
            if vals != [sum(s.values()), s["T1"], s["T2"], s["T3"]]:
                bad.append(f"строка сводки раздела {num}")
        names = {"CEO": "CEO", "CSH": "CASHIER", "ACC": "ACCOUNTANT", "ENG": "CHIEF_ENGINEER", "REQ": "REQUESTER"}
        for r, vals in role_rows.items():
            if not re.search(rf"^\| {names[r]} \| {vals[0]} \| {vals[1]} \| {vals[2]} \| {vals[3]} \|", text, re.MULTILINE):
                bad.append(f"строка роли {names[r]}")
        if f"отдельных окон **{sum(modals)}**" not in text:
            bad.append("число окон")
        if bad:
            print("РАСХОЖДЕНИЯ: " + "; ".join(bad))
            sys.exit(1)
        print("UI_PAGE_MAP_COUNTS_OK")


if __name__ == "__main__":
    main()

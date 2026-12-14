#!/usr/bin/env python3
"""Сверка карты страниц Claude Code (docs/UI_PAGE_MAP.md) с картой Claude Designer по уникальным ID.

Запуск:
  python3 tools/diff_ui_maps.py --export            # docs/UI_PAGE_MAP.md -> docs/ui_map_ids.json
  python3 tools/diff_ui_maps.py --check             # ui_map_ids.json совпадает с UI_PAGE_MAP.md (код 1 при расхождении)
  python3 tools/diff_ui_maps.py DESIGNER_MAP [--out docs/DESIGN_INTEGRATION_DIFF_RESULT.md]
  python3 tools/diff_ui_maps.py --designer ARCHIVE.zip|DIR [--out FILE]   # весь комплект Designer одной командой

Режим --designer: zip безопасно распаковывается в новый пустой временный каталог (отклоняются абсолютные пути,
«..», ссылки, архивы больше 500 МБ в распакованном виде); из комплекта ничего не запускается и не импортируется —
файлы только читаются как текст. Карта ищется среди .json/.csv/.md, где встречаются ID вида P-xxx/M-xxx;
JSON предпочтительнее Markdown. Список использованных файлов выводится в отчёт.

DESIGNER_MAP — карта Designer в одном из форматов:
  * JSON: список объектов или {"pages": [...], "modals": [...]};
  * CSV: заголовок в первой строке;
  * Markdown: таблицы, первая ячейка строки — ID (P-xxx / M-xxx).
Поля (регистр не важен, допускаются синонимы): id; wave|волна; roles|роли; route|маршрут; api;
title|название; actions|действия|финансовое действие; validation|валидация. Отсутствующее поле не сравнивается
и выводится как «нет данных у Designer».
Скрипт ничего не меняет в требованиях: он только показывает различия для решения.
"""
import csv
import json
import re
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "UI_PAGE_MAP.md"
OUT = ROOT / "docs" / "ui_map_ids.json"
ROLES = ["CEO", "CSH", "ACC", "ENG", "REQ"]
# Маркеры финансовых действий в описании страницы/окна (по канону: деньги, проводки, утверждения).
FIN_WORDS = ["оплат", "выдач", "передач", "утвержд", "сторно", "корректир", "резерв", "закрыт", "поступлен",
             "распредел", "возврат", "обмен", "начислен", "выплат", "удержан", "приёмк", "сверк", "провод"]
SYN = {"id": ["id", "код"], "wave": ["wave", "волна"], "roles": ["roles", "роли"], "route": ["route", "маршрут", "path"],
       "api": ["api"], "title": ["title", "название", "name"],
       "actions": ["actions", "действия", "финансовое действие", "fin_actions"],
       "validation": ["validation", "валидация"]}


def _roles(cell):
    if "аноним" in cell:
        return []
    if re.search(r"(^|\W)все(\W|$)", cell):
        return list(ROLES)
    return [r for r in ROLES if re.search(rf"\b{r}\b", cell)]


def _fin(text):
    t = text.lower()
    return sorted({w for w in FIN_WORDS if w in t})


def _api(cell):
    return sorted(set(re.findall(r"`?((?:GET|POST|PUT|PATCH|DELETE)\s+/[^`,;]+|/[a-z0-9{}_\-/]+)`?", cell)))


def export():
    pages, modals, part, sec, head = [], [], None, None, []
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("| ID |"):  # заголовок таблицы задаёт столбцы (в разных разделах набор разный)
            head = [re.sub(r"\W+$", "", c.strip().split()[0].lower()) for c in line.strip().strip("|").split("|")]
            continue
        m = re.match(r"^## (\d+)\. (.+)$", line)
        if m:
            n = int(m.group(1))
            part = "pages" if 1 <= n <= 16 else ("modals" if n == 17 else None)
            sec = n
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if part == "pages" and re.match(r"^P-\d{3}$", cells[0]):
            wave = next((c[:2] for c in cells[2:] if re.match(r"^T[123]\b", c)), None)
            col = {h: (cells[i] if i < len(cells) else "") for i, h in enumerate(head)}
            route, title, desc = col.get("маршрут", ""), col.get("название", ""), col.get("назначение", "")
            win, api = col.get("окна", ""), col.get("api", "")
            # разделы 7 и 15: столбца «Роли» нет — только CEO (так указано в заголовках разделов)
            roles = col["роли"] if "роли" in col else "CEO"
            r = _roles(roles) or ([] if "аноним" in roles else ["CEO"])
            pages.append({"id": cells[0], "section": sec, "wave": wave, "route": route.strip("`"),
                          "title": title, "roles": r, "roles_raw": roles, "modals": re.findall(r"M-\d{3}", win),
                          "api": _api(api), "fin_actions": _fin(desc)})
        elif part == "modals" and re.match(r"^M-\d{3}", cells[0]):
            rng = re.match(r"^M-(\d{3})\s*…\s*M-(\d{3})", cells[0])
            ids = [f"M-{i:03d}" for i in range(int(rng.group(1)), int(rng.group(2)) + 1)] if rng else [cells[0][:5]]
            title, where, roles, content = (cells + [""] * 5)[1:5]
            for i in ids:
                modals.append({"id": i, "title": title, "called_from": where, "roles": _roles(roles) or ["CEO"],
                               "roles_raw": roles, "fin_actions": _fin(title + " " + content)})
    return {"source": "docs/UI_PAGE_MAP.md", "pages": pages, "modals": modals,
            "totals": {"pages": len(pages), **{w: sum(1 for p in pages if p["wave"] == w) for w in ("T1", "T2", "T3")},
                       "modals": len(modals)}}


def _norm(rec):
    out = {}
    low = {k.strip().lower(): v for k, v in rec.items()}
    for key, names in SYN.items():
        for n in names:
            if n in low and low[n] not in (None, ""):
                out[key] = low[n]
                break
    return out


def load_designer(path):
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        data = json.loads(text)
        rows = data if isinstance(data, list) else (data.get("pages", []) + data.get("modals", []))
    elif p.suffix.lower() == ".csv":
        rows = list(csv.DictReader(text.splitlines()))
    else:
        rows, head = [], None
        for line in text.splitlines():
            if not line.strip().startswith("|"):
                head = None if not line.strip() else head
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if re.match(r"^-+$", cells[0].replace(":", "")):
                continue
            if re.match(r"^[PM]-\d{3}", cells[0]) and head:
                rows.append(dict(zip(head, cells)))
            elif not re.match(r"^[PM]-\d{3}", cells[0]):
                head = cells
    out = {}
    for r in (_norm(x) for x in rows):
        if "id" not in r:
            continue
        rng = re.match(r"^([PM])-(\d{3})\s*(?:…|\.\.\.|–|-)\s*[PM]-(\d{3})", r["id"].strip())
        ids = [f"{rng.group(1)}-{i:03d}" for i in range(int(rng.group(2)), int(rng.group(3)) + 1)] if rng else [r["id"].strip()[:5]]
        for i in ids:  # диапазон «M-052…M-057» описывает каждое окно диапазона
            out[i] = {**r, "id": i}
    return out


MAX_UNPACKED = 500 * 1024 * 1024
ID_RE = re.compile(r"\b[PM]-\d{3}\b")


def safe_unpack(archive):
    """Распаковка zip в новый каталог без выполнения содержимого. Возвращает путь каталога."""
    dest = Path(tempfile.mkdtemp(prefix="designer_kit_"))
    with zipfile.ZipFile(archive) as z:
        total = 0
        for info in z.infolist():
            name = info.filename
            if name.startswith(("/", "\\")) or ".." in Path(name).parts or re.match(r"^[A-Za-z]:", name):
                raise ValueError(f"UNSAFE_PATH {name}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"SYMLINK_REJECTED {name}")
            total += info.file_size
            if total > MAX_UNPACKED:
                raise ValueError("ARCHIVE_TOO_LARGE")
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if dest.resolve() not in target.parents and target != dest.resolve():
                raise ValueError(f"UNSAFE_PATH {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                out.write(src.read())
    return dest


def load_designer_kit(path):
    """Карта Designer из архива или каталога: объединение записей всех файлов карты; JSON важнее Markdown/CSV."""
    p = Path(path)
    root = safe_unpack(p) if p.is_file() and zipfile.is_zipfile(p) else p
    if not root.is_dir():
        raise ValueError(f"NOT_A_KIT {path}")
    cand = []
    for f in sorted(root.rglob("*")):
        if f.is_symlink() or not f.is_file() or f.suffix.lower() not in (".json", ".csv", ".md"):
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if len(set(ID_RE.findall(text))) >= 5:
            cand.append(f)
    order = {".md": 0, ".csv": 1, ".json": 2}
    merged, used = {}, []
    for f in sorted(cand, key=lambda x: order[x.suffix.lower()]):
        try:
            recs = load_designer(f)
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
        if recs:
            merged.update(recs)
            used.append(f"{f.relative_to(root)} ({len(recs)})")
    return merged, used, root


def diff(ours, theirs):
    mine = {x["id"]: x for x in ours["pages"] + ours["modals"]}
    lines = ["# Результат сверки карт (автоматически, tools/diff_ui_maps.py)\n",
             (f"Claude Code: страниц {ours['totals']['pages']} (T1 {ours['totals']['T1']}, T2 {ours['totals']['T2']}, "
              f"T3 {ours['totals']['T3']}), окон {ours['totals']['modals']}. Designer: записей {len(theirs)}.\n")]
    sec = {k: [] for k in ("missing_pages", "missing_modals", "extra", "route", "roles", "wave", "api", "fin", "validation", "title")}
    for i, x in mine.items():
        d = theirs.get(i)
        if d is None:
            sec["missing_pages" if i.startswith("P") else "missing_modals"].append(f"{i} {x['title']}")
            continue
        if "route" in d and "route" in x and d["route"].strip("` ") != x["route"]:
            sec["route"].append(f"{i}: у нас `{x['route']}`, у Designer `{d['route']}`")
        theirs_roles = set(_roles(str(d.get("roles", "")))) or (set() if "аноним" in str(d.get("roles", "")) else {"CEO"})
        if "roles" in d and theirs_roles != set(x["roles"]):
            sec["roles"].append(f"{i}: у нас {','.join(x['roles']) or 'аноним'}, у Designer {d['roles']}")
        if "wave" in d and "wave" in x and str(d["wave"])[:2] != x["wave"]:
            sec["wave"].append(f"{i}: у нас {x['wave']}, у Designer {d['wave']}")
        if "api" in d and "api" in x and set(_api(str(d["api"]))) != set(x["api"]):
            sec["api"].append(f"{i}: у нас {x['api']}, у Designer {d['api']}")
        if "actions" in d and set(_fin(str(d["actions"]))) != set(x["fin_actions"]):
            sec["fin"].append(f"{i}: у нас {x['fin_actions']}, у Designer {_fin(str(d['actions']))}")
        if "validation" in d:
            sec["validation"].append(f"{i}: у Designer «{d['validation']}» — сверить с API_SPECIFICATION вручную")
        if "title" in d and d["title"].split("/")[0].strip().lower() != x["title"].split("/")[0].strip().lower():
            sec["title"].append(f"{i}: у нас «{x['title'].split('/')[0].strip()}», у Designer «{d['title']}»")
    sec["extra"] = [f"{i}" for i in theirs if i not in mine]
    names = {"missing_pages": "Нет у Designer — страницы", "missing_modals": "Нет у Designer — модальные окна",
             "extra": "Есть у Designer, нет у нас", "route": "Различия маршрутов", "roles": "Различия полномочий",
             "wave": "Различия волн", "api": "Различия API", "fin": "Различия финансовых действий",
             "validation": "Валидация (ручная сверка)", "title": "Различия терминологии (названия ru)"}
    for k, v in sec.items():
        lines.append(f"\n## {names[k]} ({len(v)})\n")
        lines += [f"- {s}" for s in v] or ["- нет"]
    return "\n".join(lines) + "\n", sum(len(v) for v in sec.values())


def main(argv):
    if "--export" in argv:
        OUT.write_text(json.dumps(export(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print("UI_MAP_IDS_EXPORTED", export()["totals"])
        return 0
    if "--check" in argv:
        ok = OUT.exists() and json.loads(OUT.read_text(encoding="utf-8")) == json.loads(json.dumps(export(), ensure_ascii=False))
        print("UI_MAP_IDS_OK" if ok else "UI_MAP_IDS_STALE: запустите --export")
        return 0 if ok else 1
    if "--designer" in argv:
        kit = argv[argv.index("--designer") + 1]
        try:
            theirs, used, root = load_designer_kit(kit)
        except (ValueError, zipfile.BadZipFile, OSError) as e:
            print(f"DESIGNER_KIT_REJECTED {e}")
            return 1
        if not theirs:
            print(f"DESIGNER_MAP_NOT_FOUND в {kit}: файлов карты с ID P-xxx/M-xxx нет")
            return 1
        report, n = diff(export(), theirs)
        report += "\n## Источник\n\n" + f"- комплект: `{kit}` (распакован в `{root}`)\n" + "".join(f"- {u}\n" for u in used)
        out = argv[argv.index("--out") + 1] if "--out" in argv else None
        if out:
            Path(out).write_text(report, encoding="utf-8")
        print(report if not out else f"DIFF_WRITTEN {out} differences={n} files={len(used)}")
        return 0
    files = [a for a in argv if not a.startswith("--") and a not in (argv[argv.index("--out") + 1:argv.index("--out") + 2] if "--out" in argv else [])]
    if not files:
        print(__doc__)
        return 2
    report, n = diff(export(), load_designer(files[0]))
    out = argv[argv.index("--out") + 1] if "--out" in argv else None
    if out:
        Path(out).write_text(report, encoding="utf-8")
    print(report if not out else f"DIFF_WRITTEN {out} differences={n}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""Build the kitchen site.

Reads the newest source/Meal Plan YYYY-MM-DD.md and the recipe notes in
source/recipes/, and writes the static site to docs/.

Only the parts picked out here go public: the meal table (not its Notes
column), the dated thaw/prep reminders, the portion notes under each day's
dish, the quick meals, and the recipe notes minus "Private notes". The rest of
the plan is never read. As a safety net every page is checked against
private/redact.txt, and the full public text is written to
private/public-text.txt for review.
"""
import datetime as dt
import hashlib
import html
import json
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "source"
RECIPES = SOURCE / "recipes"
ART = ROOT / "art"
STATIC = ROOT / "static"
OUT = ROOT / "docs"
REDACT = ROOT / "private" / "redact.txt"
REPORT = ROOT / "private" / "public-text.txt"

MEALS = ["Breakfast", "Lunch", "Snack", "Dinner"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
QUICK_SECTIONS = ["Quick plates", "Breakfasts", "Snacks"]
BLANK = {"", "—", "-", "–"}
WHEN = {"night": "Tonight", "lunch": "At lunch", "morning": "This morning", "evening": "This evening"}
TASK_EMOJI = re.compile("[⏫\U0001f53c\U0001f53d\U0001f4c5⏳\U0001f501✅]️?")
WIKI = re.compile(r"\[\[(.+?)\]\]")
BOLD = re.compile(r"\*\*(.+?)\*\*")
TIMER = re.compile(r"(\d+½?)(?:\s*–\s*\d+½?)?\s*min\b")
QTY = re.compile(r"^(~?[\d½¼¾⅓⅔][\d½¼¾⅓⅔.,]*(?:\s*–\s*[\d½¼¾⅓⅔.,]+)?(?:\s*(?:g|kg|ml|l)\b)?)")
TAB = re.compile(r"(?<!\\)\|")

errors = []
warnings = []


def fail(msg):
    errors.append(msg)


def private_lists():
    """Words that must never be published, and 'old => new' replacements."""
    words, swaps = [], []
    if REDACT.exists():
        for line in REDACT.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            if "=>" in line:
                old, _, new = line.partition("=>")
                swaps.append((old.rstrip(" ") if old.strip() else old, new.strip()))
            else:
                words.append(line.strip())
    return words, swaps


PRIVATE_WORDS, REPLACEMENTS = private_lists()


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def short_day(d):
    return f"{DAYS[d.weekday()]} {d.day}"


def long_day(d):
    return f"{d:%A} {d.day} {d:%B}"


def strip_tasks(text):
    return re.sub(r"```tasks.*?```", "", text, flags=re.S)


def clean(text):
    """Drop what never goes public from one line of source text."""
    for old, new in REPLACEMENTS:
        text = text.replace(old, new)
    text = TASK_EMOJI.sub("", text)
    text = re.sub(r"~~.*?~~", "", text)
    text = re.sub(r"(?<![\w*])_[^_\n]+_(?![\w*])", "", text)  # italic change notes
    chunks = []
    for chunk in text.split(" · "):
        parts = re.split(r"(?<=[.!?])\s+", chunk)
        chunk = " ".join(p for p in parts if "refreez" not in p.lower()).strip()
        if chunk:
            chunks.append(chunk)
    return re.sub(r"\s{2,}", " ", " · ".join(chunks)).strip()


def wiki_target(raw):
    target, _, label = raw.partition("|")
    return target.split("#")[0].strip(), (label or target).strip()


# ---------------------------------------------------------------- recipes

class Recipe:
    def __init__(self, path):
        self.name = path.stem
        self.slug = slugify(self.name)
        self.meta = {}
        self.intro = []
        self.sections = []  # [{"title", "groups": [[group, [(num, text)]]]}]
        self.art = None
        self.parse(strip_tasks(path.read_text(encoding="utf-8")))

    def parse(self, text):
        m = re.match(r"---\n(.*?)\n---\n", text, re.S)
        if m:
            for line in m.group(1).splitlines():
                key, _, value = line.partition(":")
                if value.strip():
                    self.meta[key.strip().lower()] = value.strip()
            text = text[m.end():]
        cur = None
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("### "):
                cur = {"title": s[4:].strip(), "groups": [["", []]]}
                self.sections.append(cur)
            elif s.startswith("#### ") and cur:
                cur["groups"].append([s[5:].strip(), []])
            elif re.match(r"#{1,2} ", s):
                continue
            elif cur is None:
                if s:
                    self.intro.append(s)
            elif s:
                m = re.match(r"(?:[-*]|(\d+)\.)\s+(.*)", s)
                cur["groups"][-1][1].append((m.group(1), m.group(2)) if m else (None, s))
        self.sections = [sec for sec in self.sections if not sec["title"].lower().startswith("private")]
        for sec in self.sections:
            sec["groups"] = [g for g in sec["groups"] if g[0] or g[1]]
        for need in ("Ingredients", "Steps"):
            if not self.section(need):
                fail(f"Recipe '{self.name}' has no '### {need}' section")

    def section(self, title):
        return next((s for s in self.sections if s["title"].lower() == title.lower()), None)

    def extras(self):
        return [s for s in self.sections if s["title"].lower() not in ("ingredients", "steps", "missing something?")]


def read_art(recipe):
    path = ART / f"{recipe.slug}.svg"
    if not path.exists():
        fail(f"No header art yet for '{recipe.name}': draw art/{recipe.slug}.svg")
        return
    svg = path.read_text(encoding="utf-8").strip()
    colours = dict(re.findall(r'data-(band2|band|accent|hot)="(#[0-9a-fA-F]{3,8})"', svg.split(">", 1)[0]))
    missing = {"band", "band2", "accent", "hot"} - set(colours)
    if missing:
        fail(f"art/{recipe.slug}.svg is missing data-{', data-'.join(sorted(missing))} colours")
        return
    recipe.art = dict(colours, svg=re.sub(r'\s*data-(band2|band|accent|hot)="[^"]*"', "", svg))


# ---------------------------------------------------------------- plan

class Plan:
    def __init__(self, path):
        self.path = path
        self.start = dt.date.fromisoformat(re.search(r"(\d{4}-\d{2}-\d{2})", path.name).group(1))
        self.days = []        # [{"date", "meals": {meal: raw cell}}]
        self.reminders = {}   # date -> [(when, text)]
        self.portions = {}    # date -> [(recipe name or None, text)]
        self.quick = []       # [{"section", "name", "slug", "meta", "text"}]
        self.notes = {}       # section -> [text] for bold-led lines that aren't items
        self.parse(strip_tasks(path.read_text(encoding="utf-8")))

    def sections(self, text):
        out, cur = [], None
        for line in text.splitlines():
            if line.startswith("## "):
                cur = (line[3:].strip(), [])
                out.append(cur)
            elif cur:
                cur[1].append(line)
        return out

    def date_for(self, day, num):
        for k in range(-7, 14):
            d = self.start + dt.timedelta(days=k)
            if d.day == num and DAYS[d.weekday()] == day:
                return d

    def parse(self, text):
        for title, body in self.sections(text):
            if title.lower() == "at a glance":
                self.parse_table(body)
            elif title.lower().startswith("thaw"):
                self.parse_reminders(body)
            elif title in QUICK_SECTIONS:
                self.parse_quick(title, body)
            else:
                m = re.match(r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\d{1,2}) — (.*)", title)
                if m:
                    self.parse_portions(m, body)
        if not self.days:
            fail("No '## At a glance' table found")

    def parse_table(self, body):
        rows = [l.strip().strip("|") for l in body if l.strip().startswith("|")]
        split = lambda row: [c.strip().replace("\\|", "|") for c in TAB.split(row)]
        header = [c.replace("*", "") for c in split(rows[0])]
        for col in ["Day"] + MEALS:
            if col not in header:
                fail(f"Table has no '{col}' column")
                return
        for i, row in enumerate(rows[2:]):
            cells = split(row)
            date = self.start + dt.timedelta(days=i)
            label = cells[header.index("Day")].replace("*", "").strip()
            if label != short_day(date):
                fail(f"Table row {i + 1} is '{label}', expected '{short_day(date)}'")
            self.days.append({"date": date, "meals": {m: cells[header.index(m)] for m in MEALS}})

    def parse_reminders(self, body):
        for line in body:
            if not line.strip().startswith("- "):
                continue
            m = re.match(r"- (Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\d{1,2})(?: (night|lunch|morning|evening))?:\s*(.+)", line.strip())
            if not m:
                fail(f"Reminder without a date (write e.g. 'Tue 1 night:'): {line.strip()}")
                continue
            date = self.date_for(m.group(1), int(m.group(2)))
            if not date:
                fail(f"Reminder date doesn't fit this week: {line.strip()}")
                continue
            for item in m.group(4).split(" · "):
                item = clean(item)
                if item:
                    self.reminders.setdefault(date, []).append((WHEN.get(m.group(3), ""), item))

    def parse_portions(self, m, body):
        date = self.date_for(m.group(1), int(m.group(2)))
        link = WIKI.search(m.group(3))
        name = wiki_target(link.group(1))[0] if link else None
        for line in body:
            if line.strip().startswith("- "):
                text = clean(line.strip()[2:])
                if text:
                    self.portions.setdefault(date, []).append((name, text))

    def parse_quick(self, section, body):
        # Items are one per line, or several on a line joined by " · **".
        entries = [e.strip() for line in body for e in re.split(r"\s·\s(?=\*\*)", line)]
        for s in entries:
            m = BOLD.match(s)
            if not m:
                continue
            name, rest, meta = m.group(1).strip(), s[m.end():], ""
            if name.endswith(":"):
                name, text = name[:-1].strip(), rest.strip()
            elif ":" in name:
                self.notes.setdefault(section, []).append(s)
                continue
            elif re.match(r"\s\(.*?\):", rest):
                meta, text = re.match(r"\s\((.*?)\):\s*(.*)", rest).groups()
            elif rest.startswith(":"):
                text = rest[1:].strip()
            elif not rest.strip():
                text = ""
            else:
                self.notes.setdefault(section, []).append(s)
                continue
            self.quick.append({"section": section, "name": name, "slug": slugify(name), "meta": clean(meta), "text": text})


# ---------------------------------------------------------------- rendering

class Site:
    def __init__(self, plan, recipes):
        self.plan = plan
        self.recipes = {r.name: r for r in recipes}
        self.quick = {q["name"]: q for q in plan.quick}

    def inline(self, text, root, used=None):
        """One line of Markdown-ish source -> HTML, with recipe and quick-meal links."""
        out = html.escape(clean(text), quote=False)

        def wiki(m):
            target, label = wiki_target(html.unescape(m.group(1)))
            r = self.recipes.get(target)
            if not r:
                return html.escape(label, quote=False)
            if used is not None:
                used.append(("recipe", r))
            return f'<a href="{root}r/{r.slug}.html">{html.escape(label, quote=False)}</a>'

        def bold(m):
            q = self.quick.get(html.unescape(m.group(1)))
            if not q:
                return f"<b>{m.group(1)}</b>"
            if used is not None:
                used.append(("quick", q))
            return f'<a href="{root}quick.html#{q["slug"]}">{m.group(1)}</a>'

        out = WIKI.sub(wiki, out)
        out = BOLD.sub(bold, out)
        return re.sub(r"(?<![\w&/.])#(\d)\b", r'<span class="nth">#\1</span>', out)

    def check_links(self):
        for day in self.plan.days:
            for meal, cell in day["meals"].items():
                where = f"{short_day(day['date'])} {meal.lower()}"
                if cell in BLANK:
                    continue
                names = [wiki_target(m)[0] for m in WIKI.findall(cell)]
                bolds = BOLD.findall(cell)
                for n in names:
                    if n not in self.recipes:
                        fail(f"{where}: no recipe note 'source/recipes/{n}.md'")
                for b in bolds:
                    if b not in self.quick:
                        fail(f"{where}: '**{b}**' isn't in Quick plates, Breakfasts or Snacks")
                if not names and not bolds:
                    warnings.append(f"{where}: '{clean(cell)}' has no recipe or quick meal to link to")

    def uses(self, recipe):
        """Where a recipe shows up this week: [(date, meal, rest-of-cell or via-quick-name)]."""
        out = []
        for day in self.plan.days:
            for meal, cell in day["meals"].items():
                if any(wiki_target(n)[0] == recipe.name for n in WIKI.findall(cell)):
                    rest = WIKI.sub(lambda m: "" if wiki_target(m.group(1))[0] == recipe.name else m.group(0), cell)
                    out.append((day["date"], meal, rest.strip(), None))
                    continue
                for b in BOLD.findall(cell):
                    q = self.quick.get(b)
                    if q and any(wiki_target(n)[0] == recipe.name for n in WIKI.findall(q["text"])):
                        out.append((day["date"], meal, "", b))
        return out


def page(title, body, root, *, current="", colours=None):
    style = ""
    theme = "#2a211b"
    if colours:
        style = ' style="' + ";".join(f"--{k}:{colours[k]}" for k in ("band", "band2", "accent", "hot")) + '"'
        theme = colours["band"]
    nav = "".join(
        f'<a href="{root}{href}"{" aria-current=page" if current == key else ""}>{label}</a>'
        for key, href, label in (("today", "index.html", "Today"), ("week", "week.html", "Week"), ("quick", "quick.html", "Quick"))
    )
    return f"""<!doctype html>
<html lang="en" data-root="{root}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="{theme}">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Kitchen">
<title>{html.escape(title)}</title>
<link rel="manifest" href="{root}manifest.webmanifest">
<link rel="icon" href="{root}icon-192.png">
<link rel="apple-touch-icon" href="{root}apple-touch-icon.png">
<link rel="stylesheet" href="{root}site.css">
<script src="{root}site.js" defer></script>
</head>
<body{style}>
<nav class="top"><div class="wrap"><a class="brand" href="{root}index.html">Kitchen</a>{nav}</div></nav>
{body}
</body>
</html>
"""


def li_list(items):
    return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"


def build_today(site):
    plan = site.plan
    days = plan.days
    sections = []
    for day in days:
        d = day["date"]
        cards = []
        for meal in MEALS:
            raw = day["meals"][meal]
            used = []
            what = '<span class="none">Nothing planned</span>' if raw in BLANK else site.inline(raw, "", used)
            aside = ""
            if meal == "Snack":
                aside = "".join(f'<p class="aside">{site.inline(n, "")}</p>' for n in plan.notes.get("Snacks", []))
            rec = next((x for kind, x in used if kind == "recipe"), None)
            thumb = f'<img class="thumb" src="art/{rec.slug}.svg" alt="" style="--tb:{rec.art["band"]}">' if rec and rec.art else ""
            one = " one" if len(used) == 1 else ""
            cards.append(f'<article class="meal{one}"><div class="mbody"><h3>{meal}</h3><div class="what">{what}</div>{aside}</div>{thumb}</article>')
        boxes = []
        todo = [(f'<span class="when">{w}</span> ' if w else "") + site.inline(t, "") for w, t in plan.reminders.get(d, [])]
        if todo:
            boxes.append(f'<section class="box"><h3>Do today</h3>{li_list(todo)}</section>')
        portions = plan.portions.get(d, [])
        if portions:
            name = next((n for n, _ in portions if n), None)
            head = f'Portions: <a href="r/{site.recipes[name].slug}.html">{html.escape(name)}</a>' if name in site.recipes else "Portions &amp; leftovers"
            boxes.append(f'<section class="box"><h3>{head}</h3>{li_list(site.inline(t, "") for _, t in portions)}</section>')
        sections.append(
            f'<section class="day" id="d-{d.isoformat()}" data-date="{d.isoformat()}" data-label="{long_day(d)}" data-short="{short_day(d)}">'
            f'<h2 class="dayname">{long_day(d)}</h2><div class="meals">{"".join(cards)}</div>'
            f'{"<div class=todo>" + "".join(boxes) + "</div>" if boxes else ""}</section>'
        )
    span = f"{short_day(days[0]['date'])} {days[0]['date']:%b} – {short_day(days[-1]['date'])} {days[-1]['date']:%b}"
    body = f"""<header class="band hero"><div class="wrap">
<p class="eyebrow" id="rel">This week</p>
<h1 id="dlabel">{span}</h1>
<p class="notice" id="notice" hidden></p>
<div class="dayswitch" hidden><button type="button" id="prev"></button><button type="button" id="next"></button></div>
</div></header>
<main class="band"><div class="wrap" data-today>{"".join(sections)}</div></main>"""
    return page("Today", body, "", current="today")


def build_week(site):
    days = site.plan.days
    cards = []
    for day in days:
        d = day["date"]
        rows = "".join(
            f'<dt>{m}</dt><dd>{"—" if day["meals"][m] in BLANK else site.inline(day["meals"][m], "")}</dd>' for m in MEALS
        )
        cards.append(f'<article class="wday" data-date="{d.isoformat()}"><h2><a href="index.html#{d.isoformat()}">{short_day(d)}</a></h2><dl>{rows}</dl></article>')
    span = f"{short_day(days[0]['date'])} {days[0]['date']:%b} – {short_day(days[-1]['date'])} {days[-1]['date']:%b}"
    body = f"""<header class="band hero"><div class="wrap"><p class="eyebrow">The week</p><h1>{span}</h1></div></header>
<main class="band"><div class="wrap week" data-week>{"".join(cards)}</div></main>"""
    return page("Week", body, "", current="week")


def build_quick(site):
    parts = []
    for section in QUICK_SECTIONS:
        items = [q for q in site.plan.quick if q["section"] == section]
        if not items:
            continue
        notes = "".join(f'<p class="lead">{site.inline(n, "")}</p>' for n in site.plan.notes.get(section, []))
        cards = "".join(
            f'<article class="qitem" id="{q["slug"]}"><h3>{html.escape(q["name"])}</h3>'
            f'{"<p class=qmeta>" + html.escape(q["meta"]) + "</p>" if q["meta"] else ""}'
            f'<p class="how">{site.inline(q["text"], "")}</p></article>'
            for q in items
        )
        parts.append(f'<section class="qsec"><h2>{section}</h2>{notes}<div class="qgrid">{cards}</div></section>')
    body = f"""<header class="band hero"><div class="wrap"><p class="eyebrow">No recipe page needed</p><h1>Quick meals</h1>
<p class="sub">Breakfasts, snacks and simple plates for this week.</p></div></header>
<main class="band"><div class="wrap">{"".join(parts)}</div></main>"""
    return page("Quick meals", body, "", current="quick")


def ingredient(text, site):
    html_text = site.inline(text, "../")
    return QTY.sub(r'<span class="q">\1</span>', html_text, count=1)


def build_recipe(r, site):
    key = f"kitchen:{site.plan.start.isoformat()}:{r.slug}"
    ing_html = []
    for gi, (group, items) in enumerate(r.section("Ingredients")["groups"]):
        rows = "".join(
            f'<li><label class="row"><input type="checkbox" id="i-{gi}-{ii}"><span class="txt">{ingredient(t, site)}</span></label></li>'
            for ii, (_, t) in enumerate(items)
        )
        ing_html.append((f"<h3>{html.escape(group)}</h3>" if group else "") + f'<ul class="check ing">{rows}</ul>')
    step_html = []
    count = 0
    for group, items in r.section("Steps")["groups"]:
        rows = []
        for num, t in items:
            count += 1
            num = num or str(count)
            timer = ""
            m = TIMER.search(t)
            if m:
                mins = float(m.group(1).replace("½", ".5"))
                label = f"Step {num}" + (f" · {group}" if group else "")
                shown = m.group(1)
                timer = f'<button type="button" class="t" data-min="{mins:g}" data-label="{html.escape(label)}">⏱ {shown} min</button>'
            rows.append(
                f'<li><label class="row"><input type="checkbox" id="s-{count}"><span class="txt"><span class="num">{num}</span>'
                f'{site.inline(t, "../")}</span></label>{timer}</li>'
            )
        step_html.append((f"<h3>{html.escape(group)}</h3>" if group else "") + f'<ol class="check steps">{"".join(rows)}</ol>')
    swaps = r.section("Missing something?")
    swap_html = ""
    if swaps:
        items = [site.inline(t, "../") for _, its in swaps["groups"] for _, t in its]
        swap_html = f'<div class="swap"><h3>Missing something?</h3>{li_list(items)}</div>'

    later = []
    uses = site.uses(r)
    if uses:
        lines = []
        for date, meal, rest, via in uses:
            what = f"in the {site.inline('**' + via + '**', '../')}" if via else site.inline(rest, "../")
            lines.append(f"<b>{short_day(date)} · {meal.lower()}</b>{' ' + what if what else ''}")
        later.append(f"<div><h3>This week</h3>{li_list(lines)}</div>")
    # The day's own dish, plus any note there that links to this recipe.
    portions = [
        t for ts in site.plan.portions.values() for n, t in ts
        if n == r.name or any(wiki_target(x)[0] == r.name for x in WIKI.findall(t))
    ]
    if portions:
        later.append(f"<div><h3>Where the portions go</h3>{li_list(site.inline(t, '../') for t in portions)}</div>")
    for sec in r.extras():
        items = [site.inline(t, "../") for _, its in sec["groups"] for _, t in its]
        later.append(f"<div><h3>{html.escape(sec['title'])}</h3>{li_list(items)}</div>")

    meta = "".join(
        f"<span><b>{label}</b> {html.escape(clean(r.meta[k]))}</span>"
        for k, label in (("serves", "Serves"), ("time", "Time"), ("protein", "Protein"))
        if r.meta.get(k)
    )
    intro = " ".join(clean(i) for i in r.intro)
    body = f"""<header class="band hero rhead"><div class="wrap head">
<div><p class="eyebrow">Recipe</p><h1>{html.escape(r.name)}</h1>
{f'<p class="sub">{site.inline(intro, "../")}</p>' if intro else ""}
<div class="meta">{meta}</div>
<button type="button" class="wake" id="wake" aria-pressed="false"><span class="dot"></span><span class="wl">Keep screen on</span></button></div>
<div class="art">{r.art["svg"]}</div>
</div></header>
<main class="band"><div class="wrap recipe" data-store="{key}">
<section class="ingredients"><h2>Ingredients</h2><p class="note">Tick things off as you pull them out.</p>{"".join(ing_html)}{swap_html}</section>
<section class="method"><h2>Steps</h2><p class="note">Tap a step to tick it off, tap a time to start a timer.</p>{"".join(step_html)}
<button type="button" class="reset" id="reset">Clear all ticks</button></section>
</div></main>
{f'<section class="band later" id="this-week"><div class="wrap">{"".join(later)}</div></section>' if later else ""}
<div class="timers" id="timers" role="status" aria-live="polite" hidden></div>"""
    return page(r.name, body, "../", colours=r.art)


# ---------------------------------------------------------------- checks

class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.out = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "svg"):
            self.skip += 1
        for k, v in attrs:
            if k in ("alt", "title", "aria-label", "content") and v and not self.skip:
                self.out.append(v)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "svg"):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.out.append(data.strip())


def public_text(html_text):
    p = TextOnly()
    p.feed(html_text)
    return p.out


def check_public(pages):
    terms = PRIVATE_WORDS
    report = []
    for name, content in pages.items():
        lines = public_text(content)
        report.append(f"=== {name}\n" + "\n".join(lines))
        text = "\n".join(lines)
        for term in terms:
            if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I):
                fail(f"{name}: private word '{term}' would be published")
        for clock in re.findall(r"\b\d{1,2}:\d{2}\b", text):
            fail(f"{name}: clock time '{clock}' would be published")
        for bad in ("refreez", "[[", "~~", "```"):
            if bad in text.lower():
                fail(f"{name}: '{bad}' would be published")
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text("\n\n".join(report) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- main

def main():
    plans = sorted(SOURCE.glob("Meal Plan *.md"))
    if not plans:
        sys.exit("No 'Meal Plan YYYY-MM-DD.md' in source/")
    plan = Plan(plans[-1])
    recipes = [Recipe(p) for p in sorted(RECIPES.glob("*.md"))]
    for r in recipes:
        read_art(r)
    site = Site(plan, recipes)
    site.check_links()
    if errors:
        sys.exit("Build stopped:\n  " + "\n  ".join(errors))

    pages = {
        "index.html": build_today(site),
        "week.html": build_week(site),
        "quick.html": build_quick(site),
    }
    for r in recipes:
        pages[f"r/{r.slug}.html"] = build_recipe(r, site)
    check_public(pages)
    if errors:
        sys.exit("Build stopped:\n  " + "\n  ".join(errors))

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "r").mkdir(parents=True)
    for name, content in pages.items():
        (OUT / name).write_text(content, encoding="utf-8")
    for item in STATIC.iterdir():
        if item.name in ("sw.js", ".DS_Store"):
            continue
        (shutil.copytree if item.is_dir() else shutil.copy2)(item, OUT / item.name)
    shutil.copytree(ART, OUT / "art", ignore=shutil.ignore_patterns(".DS_Store"))
    (OUT / ".nojekyll").write_text("")
    (OUT / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    (OUT / "manifest.webmanifest").write_text(json.dumps({
        "name": "Kitchen", "short_name": "Kitchen", "start_url": "./", "scope": "./", "display": "standalone",
        "background_color": "#fbf8f2", "theme_color": "#2a211b",
        "icons": [
            {"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }, indent=2) + "\n")

    files = sorted(p for p in OUT.rglob("*") if p.is_file() and p.name not in (".nojekyll", "robots.txt"))
    digest = hashlib.sha256()
    for p in files:
        digest.update(p.relative_to(OUT).as_posix().encode() + p.read_bytes())
    version = f"{plan.start.isoformat()}-{digest.hexdigest()[:8]}"
    precache = ["./"] + [p.relative_to(OUT).as_posix() for p in files]
    sw = (STATIC / "sw.js").read_text(encoding="utf-8")
    sw = sw.replace("__VERSION__", version).replace("__PRECACHE__", json.dumps(precache))
    (OUT / "sw.js").write_text(sw, encoding="utf-8")

    linked = sum(1 for d in plan.days for c in d["meals"].values() if c not in BLANK)
    print(f"Built {plan.path.name} → docs/  (service worker {version})")
    print(f"  {len(pages)} pages, {len(recipes)} recipes, {linked} meals linked, all checks passed")
    for w in warnings:
        print(f"  Not linked: {w}")
    print(f"  Public text for review: {REPORT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

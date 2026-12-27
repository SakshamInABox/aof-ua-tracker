#!/usr/bin/env python3
"""Validate data/tools/*.txt and build the files the site serves.

Usage:
  python3 scripts/build.py           # validate, then write data/user-agents.{json,csv,txt}, exact.txt, regex.txt, regex-any.txt,
                                     # heuristics.txt, new-7d.{json,txt} and changes.json
  python3 scripts/build.py --check   # validate only (used by CI on pull requests)
  python3 scripts/build.py --site _site   # also assemble the deployable site in _site/

The --site build fills index.html with the list as plain HTML (for search engines
and no-JS readers), writes a page per tool (tools/<id>/), and adds Dataset
structured data, feed.xml (RSS), sitemap.xml and robots.txt.

The added and modified dates, new-7d.* and changes.json come from the Git history
of data/tools/, so the build needs a full clone (not a shallow one).

Standard library only. See CONTRIBUTING.md for the file format.
"""
import collections
import csv
import datetime
import email.utils
import hashlib
import html
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TOOLS_DIR = DATA / "tools"
SITE_URL = "https://aof.s4.nz/"
REPO_URL = "https://github.com/SakshamInABox/aof-ua-tracker"
GEN_LABEL = {"hardcoded": "Hard-coded", "dynamic": "Dynamic", "unknown": "Unknown"}

GENERATION = {
    "dynamic": "Chosen at run time by the agent, the operator, a random pool or a counter. Treat the string as one sample and prefer the regex.",
    "hardcoded": "Default written in the tool's source code. Sent unless someone overrides it.",
    "unknown": "Reported in the wild without a confirmed origin.",
}
CONFIDENCE = {"high", "medium", "low"}
SEEN_IN = {
    "waf": "WAF or CDN logs",
    "web": "Web traffic",
    "app": "Application logs",
    "cloud": "Cloud audit logs",
    "identity": "Sign-in logs",
    "honeypot": "Honeypots and sensors",
    "files": "Attacker files",
    "report": "Threat report, log not named",
    "community": "Community submission",
    "code": "Source code",
}
NEW_DAYS = 7
# A version in a regex: a slash, then 1\.0, 2, v1\.2\.3 or 0\.1\.1-rc\.2, as escape_regex writes it.
VERSION = re.compile(r"(\\?/)v?\d+(?:\\\.\w+|-?(?:alpha|beta|rc)\w*)*(?![\w/])")
BROWSER_TOKEN = re.compile(r"(?:Mozilla|AppleWebKit|Chrome|Safari|Version|Firefox|Gecko)$", re.I)
SECTIONS = {"tool": {"id", "name", "url", "notes"},
            "ua": {"ua", "example", "regex", "generation", "confidence", "first_seen", "seen_in", "source", "source_url", "notes", "heuristic", "any_version"}}
REQUIRED = {"tool": {"id", "name"}, "ua": {"ua", "generation"}}
TOOL_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
REGEX_SPECIAL = set("\\.^$*+?()[]{}|/")

errors = []


def err(path, line, msg):
    errors.append(f"{path.relative_to(ROOT)}:{line}: {msg}")


def parse(path, text=None, err=err):
    """Return a list of (section, fields, line_no) from an INI-like file."""
    blocks, cur = [], None
    if text is None:
        text = path.read_text(encoding="utf-8")
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.fullmatch(r"\[(\w+)\]\s*", line)
        if m:
            if m.group(1) not in SECTIONS:
                err(path, n, f"unknown section [{m.group(1)}]")
            cur = (m.group(1), {}, n)
            blocks.append(cur)
            continue
        if cur is None:
            err(path, n, "field before any [section]")
            continue
        key, sep, val = line.partition(":")
        key = key.strip()
        if not sep:
            err(path, n, f"expected 'key: value', got {line!r}")
            continue
        val = val[1:] if val.startswith(" ") else val
        if key != "ua":
            val = val.strip()
        if key not in SECTIONS.get(cur[0], set()):
            err(path, n, f"unknown field '{key}' in [{cur[0]}]")
        elif key in cur[1]:
            err(path, n, f"field '{key}' given twice")
        else:
            cur[1][key] = val
    for sec, fields, n in blocks:
        for req in REQUIRED.get(sec, ()):
            if not fields.get(req):
                err(path, n, f"[{sec}] is missing required field '{req}'")
    return blocks


def escape_regex(s):
    return "".join("\\" + c if c in REGEX_SPECIAL else c for c in s)


def any_version(regex):
    """The same regex with every tool version opened up and case ignored. Browser versions stay as they are."""
    def loosen(m):
        if BROWSER_TOKEN.search(regex[:m.start()]):
            return m[0]
        return m[1] + (r"\d[\w.-]*" if "-" in m[0] else r"\d[\w.]*")
    return "(?i)" + VERSION.sub(loosen, regex)


def is_distinctive(ua, tool, name):
    """True if the UA names its tool, so matching any version of it is unlikely to hit unrelated software."""
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    return any(len(w) >= 5 and w in squash(ua) for w in (squash(tool), squash(name)))


def split_wildcard(ua):
    """Split on unescaped '*'. Returns (literal parts, is_wildcard, display string)."""
    parts, buf, i = [], "", 0
    while i < len(ua):
        if ua[i] == "\\" and i + 1 < len(ua) and ua[i + 1] == "*":
            buf += "*"
            i += 2
            continue
        if ua[i] == "*":
            parts.append(buf)
            buf = ""
        else:
            buf += ua[i]
        i += 1
    parts.append(buf)
    return parts, len(parts) > 1


def build_entry(path, fields, n, tool_ids):
    ua_raw = fields["ua"]
    if ua_raw != ua_raw.strip():
        err(path, n, "ua has leading or trailing whitespace")
    parts, wildcard = split_wildcard(ua_raw)
    ua = "*".join(parts) if wildcard else parts[0]
    auto = "^" + ".*".join(escape_regex(p) for p in parts) + "$"
    regex = fields.get("regex") or auto
    try:
        rx = re.compile(regex)
    except re.error as e:
        err(path, n, f"regex does not compile: {e}")
        rx = None
    gen = fields.get("generation", "")
    if gen not in GENERATION:
        err(path, n, f"generation must be one of {sorted(GENERATION)}, got {gen!r}")
    conf = fields.get("confidence", "")
    if conf and conf not in CONFIDENCE:
        err(path, n, f"confidence must be one of {sorted(CONFIDENCE)}, got {conf!r}")
    fs = fields.get("first_seen", "")
    if fs and not DATE.match(fs):
        err(path, n, f"first_seen must be YYYY-MM-DD, got {fs!r}")
    seen_in = [v.strip() for v in fields.get("seen_in", "").split(",") if v.strip()]
    for v in seen_in:
        if v not in SEEN_IN:
            err(path, n, f"seen_in must use {', '.join(SEEN_IN)}; got {v!r}")
    heur = fields.get("heuristic", "no").lower()
    if heur not in ("yes", "no"):
        err(path, n, f"heuristic must be yes or no, got {heur!r}")
    if heur == "yes" and not fields.get("regex"):
        err(path, n, "a heuristic entry needs an explicit regex")
    loose = fields.get("any_version", "")
    if loose not in ("", "yes", "no"):
        err(path, n, f"any_version must be yes or no, got {loose!r}")
    example = fields.get("example", "")
    if example and not wildcard and not fields.get("regex"):
        err(path, n, "example is only for wildcard or regex entries; put a literal UA in ua")
    if rx and example and not rx.search(example):
        err(path, n, f"example {example!r} does not match the regex {regex!r}")
    if rx and not wildcard and not fields.get("regex") and not rx.search(ua):
        err(path, n, "internal: literal ua does not match its own regex")
    if re.search(r"https?://", fields.get("notes", ""), re.I):
        err(path, n, "defang URLs in notes (hxxps://example[.]com)")
    for k in ("source_url",):
        if fields.get(k) and not re.match(r"^https?://", fields[k]):
            err(path, n, f"{k} must start with http:// or https://")
    return {
        "id": "",
        "tool": "",
        "ua": ua,
        "wildcard": wildcard,
        "example": example,
        "regex": regex,
        "regex_any": loose,      # replaced in main(), which knows the tool name
        "regex_explicit": bool(fields.get("regex")),
        "heuristic": heur == "yes",
        "generation": gen,
        "confidence": conf,
        "first_seen": fs,
        "seen_in": seen_in,
        "source": fields.get("source", ""),
        "source_url": fields.get("source_url", ""),
        "notes": fields.get("notes", ""),
    }


def entry_id(tool, ua):
    """An ID that depends only on the tool and the UA, so it never moves to another entry."""
    return f"{tool}-{hashlib.sha256(f'{tool}|{ua}'.encode()).hexdigest()[:10]}"


def git(*args, stdin=None):
    return subprocess.run(["git", "-C", str(ROOT), *args], input=stdin, capture_output=True, check=True).stdout


def utc_day(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date().isoformat()


def entry_fields(tool, text):
    """{entry id: fields} for one version of a data file."""
    out = {}
    for sec, fields, _ in parse(pathlib.PurePath(tool), text, err=lambda *a: None):
        if sec == "ua" and fields.get("ua"):
            parts, _ = split_wildcard(fields["ua"])
            out[entry_id(tool, "*".join(parts))] = fields
    return out


def read_history():
    """Replay data/tools/ along the main line. Returns [(day, {entry id: fields})], oldest first."""
    if git("rev-parse", "--is-shallow-repository").strip() == b"true":
        sys.exit("This is a shallow clone, so the added and modified dates would be wrong. Run: git fetch --unshallow")
    versions, cache = [], {}
    for line in git("log", "--first-parent", "--reverse", "--format=%H %ct", "--", "data/tools").decode().splitlines():
        commit, ts = line.split()
        snapshot = {}
        for row in git("ls-tree", "-z", commit, "data/tools/").decode().split("\0"):
            if not row.endswith(".txt"):
                continue
            blob, path = row.split()[2], row.split("\t")[1]
            key = (blob, path)
            if key not in cache:
                cache[key] = entry_fields(pathlib.PurePath(path).stem, git("cat-file", "blob", blob).decode())
            snapshot.update(cache[key])
        versions.append((utc_day(int(ts)), snapshot))
    working = {}
    for path in sorted(TOOLS_DIR.glob("*.txt")):
        working.update(entry_fields(path.stem, path.read_text(encoding="utf-8")))
    if not versions or working != versions[-1][1]:
        versions.append((datetime.datetime.now(datetime.timezone.utc).date().isoformat(), working))
    return versions


def add_dates(uas):
    """Set added and modified on each entry. Returns the change log, newest day first."""
    added, modified, edits, prev = {}, {}, {}, {}
    for day, snapshot in read_history():
        for eid, fields in snapshot.items():
            old = prev.get(eid)
            if old is None:
                added[eid] = modified[eid] = day
                edits = {k: v for k, v in edits.items() if k[1] != eid}
                continue
            changed = {k for k in {*old, *fields} if old.get(k) != fields.get(k)}
            changed -= {"seen_in", "any_version"} - set(old)      # filling these in for the first time is not an edit
            if changed:
                modified[eid] = day
                edits.setdefault((day, eid), set()).update(changed)
        prev = snapshot
    days = {}
    for u in uas:
        u["added"], u["modified"] = added[u["id"]], modified[u["id"]]
        days.setdefault(u["added"], {"added": [], "edited": []})["added"].append(brief(u))
    by_id = {u["id"]: u for u in uas}
    for (day, eid), fields in edits.items():
        if eid in by_id and day != added[eid]:
            days.setdefault(day, {"added": [], "edited": []})["edited"].append({**brief(by_id[eid]), "fields": sorted(fields)})
    return [{"date": d, **days[d]} for d in sorted(days, reverse=True)]


def brief(u):
    return {"id": u["id"], "tool": u["tool"], "ua": u["ua"]}


def ua_html(u):
    parts = u["ua"].split("*") if u["wildcard"] else [u["ua"]]
    return '<span class="star">*</span>'.join(html.escape(p) for p in parts)


def render_rows(out, tool=None):
    """Plain HTML rows matching the table the page script draws (heuristics stay hidden). A tool's page gets the details too."""
    names = {t["id"]: t["name"] for t in out["tools"]}
    e = lambda v: html.escape(str(v), quote=True)
    rows = []
    for u in out["user_agents"]:
        if u["heuristic"] or (tool and u["tool"] != tool):
            continue
        ua = ua_html(u)
        g = u["generation"] if u["generation"] in GEN_LABEL else "unknown"
        gen = f'<span class="dot {g}"></span>{GEN_LABEL[g]}' + ('<span class="wc">wildcard</span>' if u["wildcard"] else "")
        src = u["source_url"]
        act = (f'<a href="{e(src)}" target="_blank" rel="noopener noreferrer">View source ↗</a>' if src
               else '<span class="disabled">No public source</span>')
        rows.append(f'<tr class="row"><td class="ua">{ua}</td><td class="tool"><a href="tools/{u["tool"]}/">{e(names.get(u["tool"], u["tool"]))}</a></td>'
                    f'<td class="gen">{gen}</td><td class="act"><span class="acts">{act}</span></td></tr>')
        if tool:
            seen_in = ", ".join(out["meta"]["seen_in_values"][k] for k in u["seen_in"])
            facts = [("Example", u["example"], "wide mono"), ("Confidence", u["confidence"].capitalize(), ""),
                     ("First reported", u["first_seen"], ""), ("Seen in", seen_in, "seen"), ("Notes", u["notes"], "notes")]
            rows.append('<tr class="detail"><td colspan="4"><div class="code"><div class="head"><b>Regex</b></div>'
                        f'<code>{e(u["regex"])}</code></div><dl>'
                        + "".join(f'<div class="{c}"><dt>{k}</dt><dd>{e(v)}</dd></div>' for k, v, c in facts if v) + "</dl></td></tr>")
    return "\n".join(rows)


def json_ld(out):
    m = out["meta"]
    data = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "AOF User-Agent Tracker",
        "description": ("User-Agent strings used by agentic offensive frameworks (AOF) and AI pentest agents such as "
                        "ARTEX and RedAmon, tagged as hard-coded, dynamically generated or unknown, with a regex for each "
                        "entry. For threat hunting in proxy, WAF, CDN and cloud audit logs."),
        "url": SITE_URL,
        "sameAs": REPO_URL,
        "keywords": ["user agent", "IOC", "threat intelligence", "agentic offensive framework", "AI pentest agent",
                     "ARTEX", "RedAmon", "threat hunting"],
        "license": "https://opensource.org/licenses/MIT",
        "isAccessibleForFree": True,
        "dateModified": m["updated"],
        "variableMeasured": ["tool", "user agent", "regex", "generation", "confidence", "first seen", "source"],
        "creator": {"@type": "Person", "name": "SakshamInABox", "url": "https://github.com/SakshamInABox"},
        "distribution": [
            {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": SITE_URL + "data/user-agents.json"},
            {"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": SITE_URL + "data/user-agents.csv"},
            {"@type": "DataDownload", "encodingFormat": "text/plain", "contentUrl": SITE_URL + "data/user-agents.txt"},
        ],
    }
    body = json.dumps(data, indent=1, ensure_ascii=False).replace("</", "<\\/")
    return f'<script type="application/ld+json">\n{body}\n</script>'


def rss(out, changes):
    """One post per finished UTC day that added user agents, so a post never changes after it is published."""
    names = {t["id"]: t["name"] for t in out["tools"]}
    heuristics = {u["id"] for u in out["user_agents"] if u["heuristic"]}
    e = html.escape
    today = datetime.datetime.now(datetime.timezone.utc).date()
    items = []
    for c in changes:
        day = datetime.date.fromisoformat(c["date"])
        new = [u for u in c["added"] if u["id"] not in heuristics]
        if day >= today or not new:
            continue
        per_tool = collections.Counter(names[u["tool"]] for u in new).most_common()
        summary = ", ".join(f"{name} ({n})" for name, n in per_tool)
        body = f"<p>{e(summary)}</p><ul>" + "".join(f"<li><code>{e(u['ua'])}</code></li>" for u in new) + "</ul>"
        published = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(), datetime.timezone.utc)
        items.append(f"""  <item>
    <title>{day.day} {day:%b %Y}: {len(new)} new user agent{"" if len(new) == 1 else "s"}</title>
    <link>{SITE_URL}</link>
    <guid isPermaLink="false">{SITE_URL}#{day}</guid>
    <pubDate>{email.utils.format_datetime(published)}</pubDate>
    <description>{e(body)}</description>
  </item>
""")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
  <title>AOF User-Agent Tracker</title>
  <link>{SITE_URL}</link>
  <description>New User-Agent strings of agentic offensive frameworks and AI pentest agents.</description>
  <language>en</language>
  <atom:link href="{SITE_URL}feed.xml" rel="self" type="application/rss+xml"/>
{"".join(items[:30])}</channel>
</rss>
"""


def tool_page(out, tool, index):
    """One tool's page: index.html with its own title, intro and rows. The page script sees data-tool and keeps to that tool."""
    e = lambda v: html.escape(str(v), quote=True)
    name, url = e(tool["name"]), f"{SITE_URL}tools/{tool['id']}/"
    uas = [u for u in out["user_agents"] if u["tool"] == tool["id"] and not u["heuristic"]]
    count = len(uas)
    stats = [("User agents", count), ("Hard-coded", f'{sum(u["generation"] == "hardcoded" for u in uas)} of {count}'),
             ("First reported", min((u["first_seen"] for u in uas if u["first_seen"]), default="Unknown")),
             ("Latest addition", max(u["added"] for u in uas))]
    if tool["notes"]:
        intro = e(tool["notes"].rstrip(".") + ".")
    else:
        intro = (f"We haven't found much public information about {name} yet. Know this tool? "
                 f'<a href="{REPO_URL}/edit/main/data/tools/{tool["id"]}.txt">Open a pull request</a> to add a description.')
    about = e(f"{count} User-Agent string{'' if count == 1 else 's'} linked to {tool['name']}, with a regex, notes and source for each. "
              "For threat hunting in proxy, WAF, CDN and cloud audit logs.")
    crumbs = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "All user agents", "item": SITE_URL},
        {"@type": "ListItem", "position": 2, "name": tool["name"], "item": url}]}
    page = index
    for pattern, new in [
        (r'<html lang="en">', f'<html lang="en" data-tool="{tool["id"]}">'),
        (r"(?<=<title>).*?(?=</title>)", f"{name} User-Agents: strings and regexes | AOF User-Agent Tracker"),
        (r'(?<=<meta name="description" content=").*?(?=">)', about),
        (r'(?<=<link rel="canonical" href=").*?(?=">)', url),
        (r'(?<=<meta property="og:title" content=").*?(?=">)', f"{name} User-Agents"),
        (r'(?<=<meta property="og:description" content=").*?(?=">)', about),
        (r'(?<=<meta property="og:url" content=").*?(?=">)', url),
        (r"<!--JSONLD-->", '<script type="application/ld+json">' + json.dumps(crumbs, ensure_ascii=False).replace("</", "<\\/") + "</script>"),
        (r"  <header>", f'  <p class="crumb"><a href="../../">All user agents</a> / {name}</p>\n  <header>'),
        (r"(?<=<h1>).*?(?=</h1>)", f"{name} user agents"),
        (r'(?<=<p class="lede">).*?(?=</p>)', intro),
        (r'  <div class="tabs">', '  <dl class="stats">' + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in stats) + '</dl>\n  <div class="tabs">'),
        (r'(?<=href=")(?=feed\.xml"|data/)', "../../"),
        (r"<!--ROWS-->.*?<!--/ROWS-->", render_rows(out, tool["id"])),
    ]:
        page, hits = re.subn(pattern, lambda _: new, page, flags=re.S)
        if not hits:
            sys.exit(f"index.html no longer contains {pattern}, which the tool pages need")
    return page


def build_site(out, changes, dest):
    dest = pathlib.Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(DATA, dest / "data")
    page = (ROOT / "index.html").read_text(encoding="utf-8")
    page = index = page.replace("<!--UPDATED-->", "Updated " + out["meta"]["updated"], 1)
    page = re.sub(r"<!--ROWS-->.*?<!--/ROWS-->", lambda _: render_rows(out), page, count=1, flags=re.S)
    page = page.replace("<!--JSONLD-->", json_ld(out), 1)
    (dest / "index.html").write_text(page, encoding="utf-8")
    urls = [(SITE_URL, out["meta"]["updated"])]
    for tool in out["tools"]:
        uas = [u for u in out["user_agents"] if u["tool"] == tool["id"] and not u["heuristic"]]
        if not uas:
            continue
        folder = dest / "tools" / tool["id"]
        folder.mkdir(parents=True)
        (folder / "index.html").write_text(tool_page(out, tool, index), encoding="utf-8")
        urls.append((f"{SITE_URL}tools/{tool['id']}/", max(u["modified"] for u in uas)))
    for extra in ("og.png",):
        if (ROOT / extra).exists():
            shutil.copy(ROOT / extra, dest / extra)
    (dest / "feed.xml").write_text(rss(out, changes), encoding="utf-8")
    (dest / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}sitemap.xml\n", encoding="utf-8")
    (dest / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{loc}</loc><lastmod>{day}</lastmod></url>\n" for loc, day in urls)
        + '</urlset>\n', encoding="utf-8")
    print(f"Site written to {dest}")


def write_json(name, data):
    (DATA / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(check_only, site=None):
    tools, uas, seen = [], [], {}
    files = sorted(TOOLS_DIR.glob("*.txt"))
    if not files:
        errors.append("no files in data/tools/")
    for path in files:
        blocks = parse(path)
        tool_blocks = [b for b in blocks if b[0] == "tool"]
        if len(tool_blocks) != 1:
            err(path, 1, f"needs exactly one [tool] section, found {len(tool_blocks)}")
            continue
        t = tool_blocks[0][1]
        if t.get("id") != path.stem:
            err(path, tool_blocks[0][2], f"tool id {t.get('id')!r} must match the file name {path.stem!r}")
        if not TOOL_ID.match(path.stem):
            err(path, 1, "file name must be lowercase letters, digits and dashes")
        tools.append({"id": path.stem, "name": t.get("name", path.stem), "url": t.get("url", ""), "notes": t.get("notes", "")})
        for sec, fields, n in blocks:
            if sec != "ua" or not fields.get("ua"):
                continue
            e = build_entry(path, fields, n, None)
            e["tool"] = path.stem
            key = (path.stem, e["ua"])
            if key in seen:
                err(path, n, f"duplicate ua {e['ua']!r} (also at line {seen[key]})")
            seen[key] = n
            loose = e["regex_any"] or ("yes" if is_distinctive(e["ua"], path.stem, t.get("name", "")) else "no")
            e["regex_any"] = any_version(e["regex"]) if loose == "yes" and not e["heuristic"] else ""
            e["id"] = entry_id(path.stem, e["ua"])
            uas.append(e)
    tool_ids = {t["id"] for t in tools}
    if errors:
        print(f"{len(errors)} problem(s) found:", file=sys.stderr)
        for e in errors:
            print("  " + e, file=sys.stderr)
        return 1

    counts = {g: sum(u["generation"] == g for u in uas) for g in GENERATION}
    counts["wildcard"] = sum(u["wildcard"] for u in uas)
    counts["heuristic"] = sum(u["heuristic"] for u in uas)
    print(f"OK: {len(uas)} user agents across {len(tools)} tools. {counts}")
    if check_only:
        return 0

    tools.sort(key=lambda t: t["name"].lower())
    order = {t["id"]: i for i, t in enumerate(tools)}
    uas.sort(key=lambda u: (order[u["tool"]], u["ua"].lower()))
    changes = add_dates(uas)
    out = {
        "meta": {
            "schema_version": 3,
            "updated": max(u["modified"] for u in uas),
            "generation_values": GENERATION,
            "seen_in_values": SEEN_IN,
            "counts": counts,
            "sources_note": "Compiled from public reporting and public source code. first_seen is the date of first public report, not first observed use.",
        },
        "tools": tools,
        "user_agents": uas,
    }
    write_json("user-agents.json", out)
    cols = ["tool", "ua", "wildcard", "heuristic", "example", "regex", "generation", "confidence", "first_seen", "source", "source_url", "notes",
            "id", "seen_in", "added", "modified", "regex_any"]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(cols)
    for u in uas:
        w.writerow([str(u[c]).lower() if isinstance(u[c], bool) else ", ".join(u[c]) if isinstance(u[c], list) else u[c] for c in cols])
    (DATA / "user-agents.csv").write_text(buf.getvalue(), encoding="utf-8")
    main_list = [u for u in uas if not u["heuristic"]]
    (DATA / "user-agents.txt").write_text("".join(u["ua"] + "\n" for u in main_list), encoding="utf-8")
    (DATA / "exact.txt").write_text("".join(u["ua"] + "\n" for u in main_list if not u["wildcard"]), encoding="utf-8")
    (DATA / "regex.txt").write_text("".join(u["regex"] + "\n" for u in main_list), encoding="utf-8")
    (DATA / "regex-any.txt").write_text("".join(r + "\n" for r in dict.fromkeys(u["regex_any"] for u in main_list if u["regex_any"])), encoding="utf-8")
    (DATA / "heuristics.txt").write_text("".join(u["regex"] + "\n" for u in uas if u["heuristic"]), encoding="utf-8")
    today = datetime.datetime.now(datetime.timezone.utc).date()
    since = (today - datetime.timedelta(days=NEW_DAYS)).isoformat()
    new = [u for u in uas if u["added"] >= since]
    write_json("new-7d.json", {"meta": {"schema_version": 3, "generated": today.isoformat(), "since": since, "count": len(new)},
                               "user_agents": new})
    (DATA / "new-7d.txt").write_text("".join(u["ua"] + "\n" for u in new if not u["heuristic"]), encoding="utf-8")
    write_json("changes.json", {"meta": {"schema_version": 3, "updated": out["meta"]["updated"]}, "changes": changes})
    if site:
        build_site(out, changes, site)
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    site = args[args.index("--site") + 1] if "--site" in args and args.index("--site") + 1 < len(args) else None
    if "--site" in args and not site:
        sys.exit("--site needs an output folder, e.g. --site _site")
    sys.exit(main("--check" in args, site))

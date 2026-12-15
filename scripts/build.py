#!/usr/bin/env python3
"""Validate data/tools/*.txt and build the files the site serves.

Usage:
  python3 scripts/build.py           # validate, then write data/user-agents.{json,csv,txt}, exact.txt, regex.txt, heuristics.txt
  python3 scripts/build.py --check   # validate only (used by CI on pull requests)
  python3 scripts/build.py --site _site   # also assemble the deployable site in _site/

The --site build fills index.html with the list as plain HTML (for search engines
and no-JS readers), adds Dataset structured data, sitemap.xml and robots.txt.

Standard library only. See CONTRIBUTING.md for the file format.
"""
import csv
import datetime
import html
import io
import json
import pathlib
import re
import shutil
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
SECTIONS = {"tool": {"id", "name", "url", "notes"},
            "ua": {"ua", "example", "regex", "generation", "confidence", "first_seen", "source", "source_url", "notes", "heuristic"}}
REQUIRED = {"tool": {"id", "name"}, "ua": {"ua", "generation"}}
TOOL_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
REGEX_SPECIAL = set("\\.^$*+?()[]{}|/")

errors = []


def err(path, line, msg):
    errors.append(f"{path.relative_to(ROOT)}:{line}: {msg}")


def parse(path):
    """Return a list of (section, fields, line_no) from an INI-like file."""
    blocks, cur = [], None
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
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
    heur = fields.get("heuristic", "no").lower()
    if heur not in ("yes", "no"):
        err(path, n, f"heuristic must be yes or no, got {heur!r}")
    if heur == "yes" and not fields.get("regex"):
        err(path, n, "a heuristic entry needs an explicit regex")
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
        "regex_explicit": bool(fields.get("regex")),
        "heuristic": heur == "yes",
        "generation": gen,
        "confidence": conf,
        "first_seen": fs,
        "source": fields.get("source", ""),
        "source_url": fields.get("source_url", ""),
        "notes": fields.get("notes", ""),
    }


def slug(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")[:60] or "ua"


def render_rows(out):
    """Plain HTML rows matching the table the page script draws (heuristics stay hidden)."""
    names = {t["id"]: t["name"] for t in out["tools"]}
    e = lambda v: html.escape(str(v), quote=True)
    rows = []
    for u in out["user_agents"]:
        if u["heuristic"]:
            continue
        ua = '<span class="star">*</span>'.join(e(p) for p in u["ua"].split("*")) if u["wildcard"] else e(u["ua"])
        g = u["generation"] if u["generation"] in GEN_LABEL else "unknown"
        gen = f'<span class="dot {g}"></span>{GEN_LABEL[g]}' + ('<span class="wc">wildcard</span>' if u["wildcard"] else "")
        src = u["source_url"]
        act = (f'<a href="{e(src)}" target="_blank" rel="noopener noreferrer">View source ↗</a>' if src
               else '<span class="disabled">No source</span>')
        rows.append(f'<tr class="row"><td class="ua">{ua}</td><td class="tool">{e(names.get(u["tool"], u["tool"]))}</td>'
                    f'<td class="gen">{gen}</td><td class="act"><span class="acts">{act}</span></td></tr>')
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


def build_site(out, dest):
    dest = pathlib.Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(DATA, dest / "data")
    page = (ROOT / "index.html").read_text(encoding="utf-8")
    page = re.sub(r"<!--ROWS-->.*?<!--/ROWS-->", lambda _: render_rows(out), page, count=1, flags=re.S)
    page = page.replace("<!--JSONLD-->", json_ld(out), 1)
    page = page.replace("<!--UPDATED-->", " · updated " + out["meta"]["updated"], 1)
    (dest / "index.html").write_text(page, encoding="utf-8")
    for extra in ("og.png",):
        if (ROOT / extra).exists():
            shutil.copy(ROOT / extra, dest / extra)
    (dest / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}sitemap.xml\n", encoding="utf-8")
    (dest / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f'  <url><loc>{SITE_URL}</loc><lastmod>{out["meta"]["updated"]}</lastmod></url>\n'
        '</urlset>\n', encoding="utf-8")
    print(f"Site written to {dest}")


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
            base = f"{path.stem}-{slug(e['ua'])}"
            eid, i = base, 2
            while any(u["id"] == eid for u in uas):
                eid, i = f"{base}-{i}", i + 1
            e["id"] = eid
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
    out = {
        "meta": {
            "schema_version": 2,
            "updated": datetime.date.today().isoformat(),
            "generation_values": GENERATION,
            "counts": counts,
            "sources_note": "Compiled from public reporting and public source code. first_seen is the date of first public report, not first observed use.",
        },
        "tools": tools,
        "user_agents": uas,
    }
    (DATA / "user-agents.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    cols = ["tool", "ua", "wildcard", "heuristic", "example", "regex", "generation", "confidence", "first_seen", "source", "source_url", "notes"]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(cols)
    for u in uas:
        w.writerow([str(u[c]).lower() if isinstance(u[c], bool) else u[c] for c in cols])
    (DATA / "user-agents.csv").write_text(buf.getvalue(), encoding="utf-8")
    main_list = [u for u in uas if not u["heuristic"]]
    (DATA / "user-agents.txt").write_text("".join(u["ua"] + "\n" for u in main_list), encoding="utf-8")
    (DATA / "exact.txt").write_text("".join(u["ua"] + "\n" for u in main_list if not u["wildcard"]), encoding="utf-8")
    (DATA / "regex.txt").write_text("".join(u["regex"] + "\n" for u in main_list), encoding="utf-8")
    (DATA / "heuristics.txt").write_text("".join(u["regex"] + "\n" for u in uas if u["heuristic"]), encoding="utf-8")
    if site:
        build_site(out, site)
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    site = args[args.index("--site") + 1] if "--site" in args and args.index("--site") + 1 < len(args) else None
    if "--site" in args and not site:
        sys.exit("--site needs an output folder, e.g. --site _site")
    sys.exit(main("--check" in args, site))

# AOF User-Agent Tracker

**Website: [aof.s4.nz](https://aof.s4.nz/)**

A website that lists the User-Agent strings known to be used by AOF (agentic offensive framework) tools such as ARTEX and RedAmon, so defenders can look them up in proxy, WAF, CDN and cloud audit logs.

**What is an AOF?** An agentic offensive framework is a tool in which an AI agent plans and carries out offensive security work, such as recon, exploitation and post-exploitation, with little or no human input at each step. Examples include ARTEX, RedAmon and NeuroSploit.

**AOF tooling generally creates its User-Agent dynamically.** Many of these tools build or rotate the UA at run time, or let the operator or the AI agent set it, so an exact-match blocklist will miss traffic. Some tools ship with a hard-coded default UA, which is sent unless someone overrides it and is more reliable to match on. Treat this list as a hunting aid, not a complete blocklist.

## Tags

Every entry has one type:

| Tag | Meaning |
| --- | --- |
| Dynamically generated (`dynamic`) | Chosen at run time by the agent, the operator, a random pool or a counter. The string is one sample: prefer the regex. |
| Hard-coded default (`hardcoded`) | Default written in the tool's source code. Sent unless someone overrides it. |
| Unknown (`unknown`) | Reported in the wild without a confirmed origin. |

Entries with a variable part, such as a version number or a task counter, are also tagged **Wildcard**. The variable part is written as `*` (for example `NeuroSploit/*`), and the entry carries a real `example` and a `regex`. Every entry, wildcard or not, has a regex.

## Using the site

- Search across strings, tools and notes, or paste a full User-Agent to see which entries match it through their regex.
- Filter by tool, by generation tag, and by exact or wildcard. An opened entry says where the UA was seen.
- Copy one UA or its regex, or copy everything in the current view: all UAs, exact UAs only, or regexes, one per line.
- The page shows the first 100 matches, with a button to show more or all. Search, filters, copy and export always cover every match.
- An opened entry can switch its regex between Exact and Any version, which still matches when the tool changes its version number.
- The Check logs tab finds listed user agents, and other versions of them, in pasted log lines or a dropped file. It reads any text log that contains the full User-Agent, including Apache, nginx, IIS, CloudFront, CloudTrail, AWS WAF, JSON, CSV, CEF, tab-separated and key=value logs, and runs entirely in the browser.
- Click a tool's name for its own page, such as [RedAmon](https://aof.s4.nz/tools/redamon/), with every user agent, regex, note and source in plain view.
- Export the current view as TXT, regex TXT, CSV or JSON.
- Filters are kept in the URL, so a filtered view can be shared as a link.
- Heuristics (broad patterns such as the ARTEX intent-ID suffix) are hidden and left out of copies and exports unless **Include heuristics** is on. They have their own copy and export, and `data/heuristics.txt`.

The full dataset is also published at `data/user-agents.json`, `data/user-agents.csv`, `data/user-agents.txt` (all UAs), `data/exact.txt` (exact UAs only), `data/regex.txt` and `data/heuristics.txt`.

## Feed

These addresses stay the same, and existing fields are never renamed or removed.

| File | Contents |
| --- | --- |
| `data/user-agents.json` | Everything, with an `id`, `added` and `modified` date for each entry |
| `data/new-7d.json`, `data/new-7d.txt` | Entries added in the last 7 days |
| `data/changes.json` | Additions and edits by day, newest first |
| `feed.xml` | RSS: one post per day that has additions, published when that day ends (UTC) |

- An `id` belongs to one tool and one UA string, and never moves to another entry.
- `added` and `modified` are UTC dates taken from the Git history of `data/tools/`. `meta.updated` is the last day the data changed.
- An entry that is removed disappears from `data/user-agents.json`. Compare IDs with your copy to find removals.
- `regex` matches the UA exactly as listed. `regex_any` (also in `data/regex-any.txt`) ignores the version number and upper or lower case, so it still matches after the tool is updated. It starts with `(?i)`; in JavaScript, remove that and use the `i` flag. It is empty when the name is too generic to match loosely.
- `seen_in` says where each UA was reported, as named by its source. `code` means it was read in the tool's source code, and `report` means the source does not name a log.

## Repository layout

```
index.html                 The main page: HTML, CSS and JS inline, no dependencies
tool.html                  Template for the page each tool gets, filled in by the build
data/tools/<tool-id>.txt   Source data: one plain text file per tool (edit these)
scripts/build.py           Validates the data and generates data/user-agents.* (Python 3, standard library only)
                           --site _site also writes the deployable page with the list as plain HTML, a page per tool, feed.xml, sitemap.xml and robots.txt
tests/                     Tests for the build and the page, run before every deploy
og.png                     Link preview image
.github/workflows/site.yml Validates pull requests; builds and deploys GitHub Pages on main
CONTRIBUTING.md            How to add or correct a user agent
```

Files under `data/` other than `tools/` are generated by the build and are not committed.

## Run locally

```sh
python3 scripts/build.py --site _site   # validate, generate the data files and assemble the site
python3 -m unittest discover tests   # tests for the build
node --test tests/page.test.js   # tests for the page (needs Playwright)
python3 -m http.server 8000 -d _site    # then open http://localhost:8000
```

`python3 scripts/build.py --check` validates without writing anything.

## Deploy

GitHub Pages, deployed by GitHub Actions. In the repository, open **Settings → Pages** and set **Source** to **GitHub Actions**. Every push to `main` then validates the data, builds it and deploys the site.

## Contributing

Additions and corrections are welcome through pull requests. Each tool is one plain text file, so most changes are a few lines. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Sources

Compiled from public reporting and public source code. Each entry links to its source. Much of the initial data comes from [ThreatDefence/agentic-attack-detections](https://github.com/ThreatDefence/agentic-attack-detections) (MIT); its notice is reproduced in [LICENSE](LICENSE). `first_seen` is the date of first public report, not first observed use.

## License

[MIT](LICENSE). Portions of the data are derived from ThreatDefence/agentic-attack-detections, also MIT.

# Contributing

Thanks for helping. This list is only useful if it is accurate, so every addition needs a public source.

## Before you add an entry

- **Public sources only.** Link to public reporting, a public advisory or public source code. Do not submit anything from private incident data, client engagements or restricted (TLP:AMBER or TLP:RED) sharing.
- **No personal or victim data.** Do not include victim names, domains, IP addresses, email addresses, account IDs or log excerpts. Defang any URL or IP that appears in `notes` (for example `hxxps://example[.]com`, `192.0.2[.]1`). The `ua`, `example` and `regex` fields stay literal, because people match on them.
- **Indicators only.** Do not add generic browser strings or legitimate clients (for example a cloud SDK, curl or an AI coding assistant), even if they were seen alongside an AOF tool.

## How to add a user agent

1. Find the tool's file in `data/tools/`, for example `data/tools/redamon.txt`. For a new tool, create `data/tools/<tool-id>.txt`. The id is lowercase letters, digits and dashes, and must match the file name.
2. Add a `[ua]` section at the end of the file.
3. Run `python3 scripts/build.py --check`. It must print `OK`.
4. Open a pull request. CI runs the same check.

## File format

Plain text. Lines starting with `#` are comments. Each file has one `[tool]` section, then one `[ua]` section per user agent. Each field is `key: value` on a single line.

```ini
[tool]
id: neurosploit
name: NeuroSploit
url: https://github.com/example/neurosploit
notes: What the tool is, then what that means for its user agents. Shown at the top of its page. Leave it out if little is known, and the page asks for help instead.

[ua]
ua: NeuroSploit/*
example: NeuroSploit/4.4.3
regex: ^NeuroSploit/[0-9.]+$
generation: hardcoded
confidence: high
first_seen: 2026-11-24
source: Review of the NeuroSploit source code
source_url: https://github.com/example/neurosploit/blob/<commit>/src/http.rs#L42
notes: Default UA of its HTTP client; the version follows the release.
```

### `[ua]` fields

| Field | Required | Meaning |
| --- | --- | --- |
| `ua` | yes | The User-Agent exactly as sent. Use `*` for a part that varies (a version, counter or random value); that makes it a **wildcard** entry. Write `\*` for a literal star. |
| `generation` | yes | `hardcoded`, `dynamic` or `unknown`. See below. |
| `example` | for wildcards | One real, observed or documented value of a wildcard UA. It must match the regex. |
| `regex` | no | A regex for matching. If left out, one is generated from `ua` (`^...$`, with `*` as `.*`). Give your own when you know the variable part more precisely, such as `\d+` for a counter. It must work in both JavaScript and Python, so do not use inline flags such as `(?i)`. |
| `confidence` | no | `high`, `medium` or `low`. |
| `first_seen` | no | Date of first public report, `YYYY-MM-DD`. |
| `seen_in` | recommended | Where the source says the UA was seen: `waf`, `web`, `app`, `cloud`, `identity`, `honeypot`, `files` (malware samples or attacker scripts), `report` (a report that does not name the log), `community` (submitted here, not published) or `code` (read in the source code). Separate several with commas. Only use what the source states. |
| `source` | recommended | Who reported it, or what code it comes from. |
| `source_url` | recommended | Link to the report or to the line of source code (pin a commit where you can). |
| `notes` | no | Context: when it is sent, how to override it, which logs show it. Defang URLs and IPs. |
| `any_version` | no | Whether to publish a second regex that ignores the version and letter case. Left out, it is `yes` when the UA contains the tool's name and `no` otherwise. Set `yes` for a distinctive name such as a renamed fork, or `no` for a name other software might use. |
| `heuristic` | no | `yes` for a broad pattern that is useful for hunting but can match unrelated traffic. It is hidden by default and left out of the main copy and export lists, and needs an explicit `regex`. |

### Choosing `generation`

- `hardcoded`: the tool's code sets this UA by default. Overridable defaults still count.
- `dynamic`: chosen at run time by the AI agent, the operator, a random pool or a counter. List what was observed, and add a wildcard or regex if there is a pattern.
- `unknown`: seen in the wild and attributed to the tool, but nobody has shown where the string comes from.

### `[tool]` fields

`id` and `name` are required. `url` and `notes` are optional.

## Corrections and removals

Open a pull request that edits the entry, and say why in the description, with a source. To report a false positive without a fix, open an issue.

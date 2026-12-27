"""Tests for scripts/build.py. Run: python3 -m unittest discover tests

Most tests build a small throwaway repository with its own history. RealData builds
a copy of this repository. Standard library only; the JavaScript regex check needs node.
"""
import csv
import datetime
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = datetime.datetime.now(datetime.timezone.utc).date()


def ago(days):
    return (TODAY - datetime.timedelta(days=days)).isoformat()


def ua(value, **fields):
    fields = {"generation": "hardcoded", "confidence": "high", **fields}
    return "\n".join(["[ua]", f"ua: {value}", *(f"{k}: {v}" for k, v in fields.items())]) + "\n"


class Repo:
    """A throwaway repository holding build.py and whatever data files a test writes."""

    def __init__(self, case, source=None):
        """case is a test, or a test class when the whole class shares one repository."""
        self.dir = pathlib.Path(tempfile.mkdtemp())
        cleanup = case.addClassCleanup if isinstance(case, type) else case.addCleanup
        cleanup(shutil.rmtree, self.dir)
        if source:
            subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(source), str(self.dir)], check=True)
            shutil.rmtree(self.dir / "data" / "tools")
            shutil.copytree(source / "data" / "tools", self.dir / "data" / "tools")
        else:
            self.git("init", "-q", "-b", "main")
            (self.dir / "scripts").mkdir()
            (self.dir / "data" / "tools").mkdir(parents=True)
        for name in ("scripts/build.py", "index.html"):
            shutil.copy(ROOT / name, self.dir / name)

    def git(self, *args, day=None):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        for who in ("AUTHOR", "COMMITTER"):
            env.update({f"GIT_{who}_NAME": "Test", f"GIT_{who}_EMAIL": "test@example.com"})
            if day:
                env[f"GIT_{who}_DATE"] = f"{day}T12:00:00+0000"
        subprocess.run(["git", "-C", str(self.dir), *args], env=env, check=True, capture_output=True)

    def write(self, *entries, tool="demo", comment=""):
        text = f"{comment}[tool]\nid: {tool}\nname: {tool.title()}\n\n" + "\n".join(entries)
        (self.dir / "data" / "tools" / f"{tool}.txt").write_text(text, encoding="utf-8")

    def commit(self, day):
        self.git("add", "-A", "data/tools")
        self.git("commit", "-q", "--allow-empty", "-m", "data", day=day)

    def run(self, *args):
        return subprocess.run([sys.executable, str(self.dir / "scripts" / "build.py"), *args], capture_output=True, text=True)

    def build(self):
        r = self.run("--site", str(self.dir / "_site"))
        if r.returncode:
            raise AssertionError(r.stderr or r.stdout)
        return self

    def text(self, name):
        return (self.dir / "_site" / name).read_text(encoding="utf-8")

    def json(self, name):
        return json.loads(self.text("data/" + name))

    def entries(self):
        return {u["ua"]: u for u in self.json("user-agents.json")["user_agents"]}

    def feed(self):
        return ET.fromstring(self.text("feed.xml")).findall("./channel/item")


class Ids(unittest.TestCase):
    def test_formula_is_pinned(self):
        """People store these IDs. If this fails, the change would break every one of them."""
        r = Repo(self)
        r.write(ua("Demo/1.0"))
        r.commit(ago(1))
        self.assertEqual(r.build().entries()["Demo/1.0"]["id"], "demo-873f9d16b1")

    def test_adding_and_reordering_keeps_ids(self):
        r = Repo(self)
        r.write(ua("ARTEX"), ua("artex"), ua("Artex"))
        r.commit(ago(1))
        before = {k: u["id"] for k, u in r.build().entries().items()}
        r.write(ua("aRTEX"), ua("Artex"), ua("ARTEX"), ua("Other/1"), ua("artex"))
        after = {k: u["id"] for k, u in r.build().entries().items()}
        self.assertEqual(before, {k: after[k] for k in before})
        self.assertEqual(len(set(after.values())), 5)


class Dates(unittest.TestCase):
    def test_add_edit_and_cosmetic_commits(self):
        r = Repo(self)
        r.write(ua("A/1"), ua("B/1"))
        r.commit(ago(30))
        r.write(ua("A/1", notes="Changed"), ua("B/1"), ua("C/1"))
        r.commit(ago(20))
        r.write(ua("C/1"), ua("B/1"), ua("A/1", notes="Changed"), comment="# moved around\n")
        r.commit(ago(10))
        e = r.build().entries()
        self.assertEqual((e["A/1"]["added"], e["A/1"]["modified"]), (ago(30), ago(20)))
        self.assertEqual((e["B/1"]["added"], e["B/1"]["modified"]), (ago(30), ago(30)))
        self.assertEqual((e["C/1"]["added"], e["C/1"]["modified"]), (ago(20), ago(20)))
        self.assertEqual(r.json("user-agents.json")["meta"]["updated"], ago(20))
        log = r.json("changes.json")["changes"]
        self.assertEqual([d["date"] for d in log], [ago(20), ago(30)])
        self.assertEqual([u["ua"] for u in log[0]["added"]], ["C/1"])
        self.assertEqual([(u["ua"], u["fields"]) for u in log[0]["edited"]], [("A/1", ["notes"])])

    def test_filling_in_seen_in_is_not_an_edit_but_changing_it_is(self):
        r = Repo(self)
        r.write(ua("A/1"))
        r.commit(ago(30))
        r.write(ua("A/1", seen_in="code"))
        r.commit(ago(20))
        self.assertEqual(r.build().entries()["A/1"]["modified"], ago(30))
        r.write(ua("A/1", seen_in="waf, code"))
        r.commit(ago(10))
        self.assertEqual(r.build().entries()["A/1"]["modified"], ago(10))

    def test_removed_entries_are_not_listed_anywhere(self):
        r = Repo(self)
        r.write(ua("Keep/1"), ua("Removed/1"))
        r.commit(ago(3))
        r.write(ua("Keep/1"))
        r.commit(ago(2))
        r.build()
        for f in (r.dir / "_site").rglob("*"):
            if f.is_file():
                self.assertNotIn("Removed/1", f.read_text(encoding="utf-8"), f.name)

    def test_branch_work_is_dated_when_it_reaches_main(self):
        r = Repo(self)
        r.write(ua("A/1"))
        r.commit(ago(30))
        r.git("checkout", "-q", "-b", "side")
        r.write(ua("A/1"), ua("B/1"))
        r.commit(ago(20))
        r.git("checkout", "-q", "main")
        r.git("merge", "-q", "--no-ff", "-m", "merge", "side", day=ago(5))
        self.assertEqual(r.build().entries()["B/1"]["added"], ago(5))

    def test_new_list_covers_seven_days(self):
        r = Repo(self)
        r.write(ua("Old/1"))
        r.commit(ago(8))
        r.write(ua("Old/1"), ua("New/1"))
        r.commit(ago(7))
        r.build()
        self.assertEqual([u["ua"] for u in r.json("new-7d.json")["user_agents"]], ["New/1"])
        self.assertEqual(r.text("data/new-7d.txt"), "New/1\n")

    def test_shallow_clone_is_refused(self):
        r = Repo(self)
        r.write(ua("A/1"))
        r.commit(ago(3))
        r.write(ua("A/1"), ua("B/1"))
        r.commit(ago(2))
        shallow = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, shallow)
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{r.dir}", str(shallow)], check=True, capture_output=True)
        shutil.copytree(r.dir / "scripts", shallow / "scripts")
        p = subprocess.run([sys.executable, str(shallow / "scripts" / "build.py")], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("shallow", p.stderr)


class AnyVersion(unittest.TestCase):
    CASES = {      # UA: (strings it should also match, strings it must not match)
        "Mozilla/5.0 (compatible; Demo/4.7)": (["Mozilla/5.0 (compatible; Demo/4.8)", "mozilla/5.0 (compatible; DEMO/12.0.1)"],
                                               ["Mozilla/5.0 (compatible; Googlebot/2.1)", "Mozilla/4.0 (compatible; Demo/4.7)", "Demo/4.8"]),
        "Demo/1": (["demo/2", "Demo/3.1b"], ["Demo/", "Demo/1 extra", "MyDemo/1"]),
        "Demo/0.1.1-rc.2 (+https://example.com/x/1)": (["demo/0.2.0 (+https://example.com/x/1)"], ["Demo/0.2.0"]),
        "Demo-probe": (["DEMO-PROBE"], ["Demo-probe/1.0"]),
    }

    def test_matches_other_versions_but_nothing_else(self):
        r = Repo(self)
        r.write(*(ua(k, any_version="yes") for k in self.CASES))
        r.commit(ago(1))
        entries = r.build().entries()
        for k, (hits, misses) in self.CASES.items():
            rx = re.compile(entries[k]["regex_any"])
            for s in [k, *hits]:
                self.assertTrue(rx.search(s), (k, s))
            for s in misses:
                self.assertFalse(rx.search(s), (k, s))

    def test_generic_names_stay_exact_unless_asked(self):
        r = Repo(self)
        r.write(ua("norma/0.4"), ua("Forked/1.0", any_version="yes"), ua("demo/1.0", any_version="no"),
                ua("*demo*", example="demo", regex="demo", heuristic="yes"))
        r.commit(ago(1))
        self.assertEqual({k: bool(v["regex_any"]) for k, v in r.build().entries().items()},
                         {"norma/0.4": False, "Forked/1.0": True, "demo/1.0": False, "*demo*": False})


class Rss(unittest.TestCase):
    def test_one_post_per_finished_day_with_additions(self):
        r = Repo(self)
        r.write(ua("A/1"))
        r.commit(ago(5))
        r.write(ua("A/1", notes="Edited only"))
        r.commit(ago(4))
        r.write(ua("A/1", notes="Edited only"), ua("<B> & 'C'/1"), ua("D/1"))
        r.commit(ago(1))
        r.write(ua("A/1", notes="Edited only"), ua("<B> & 'C'/1"), ua("D/1"), ua("Today/1"))
        r.commit(TODAY.isoformat())
        items = r.build().feed()
        self.assertEqual([re.sub(r".*: ", "", i.findtext("title")) for i in items], ["2 new user agents", "1 new user agent"])
        self.assertEqual(len({i.findtext("guid") for i in items}), 2)
        self.assertIn("&lt;B&gt; &amp; &#x27;C&#x27;/1", items[0].findtext("description"))
        self.assertNotIn("Today/1", r.text("feed.xml"))

    def test_heuristics_stay_out(self):
        r = Repo(self)
        r.write(ua("*probe*", example="a-probe", regex="probe", heuristic="yes"))
        r.commit(ago(2))
        self.assertEqual(r.build().feed(), [])


class ToolPages(unittest.TestCase):
    def test_text_is_escaped_and_heuristics_stay_out(self):
        r = Repo(self)
        r.write(ua('Demo<b>/1.0 "x"', notes="Uses <script>alert(1)</script> & more"),
                ua("Broad*", regex="Broad", heuristic="yes"))
        r.write(ua("Wide*", regex="Wide", heuristic="yes"), tool="other")
        r.commit(ago(3))
        page = r.build().text("tools/demo/index.html")
        self.assertIn("Demo&lt;b&gt;/1.0", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp; more", page)
        self.assertNotIn("<script>alert", page)
        self.assertIn("/edit/main/data/tools/demo.txt", page, "a tool without a description asks for one")
        self.assertNotIn("Broad*", page)
        self.assertFalse((r.dir / "_site/tools/other").exists(), "a tool with only heuristics gets no page")


class Validation(unittest.TestCase):
    def check(self, *entries):
        r = Repo(self)
        r.write(*entries)
        return r.run("--check")

    def test_mistakes_are_rejected(self):
        for name, entry in {
            "unknown seen_in": ua("A/1", seen_in="firewall"),
            "example that misses its regex": ua("A/*", example="B/1", regex="^A/"),
            "broken regex": ua("A/*", example="A/1", regex="^A/("),
            "live link in notes": ua("A/1", notes="see https://example.com"),
            "unknown field": ua("A/1", colour="red"),
            "duplicate": ua("A/1") + ua("A/1"),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.check(entry).returncode, 1)

    def test_seen_in_is_optional(self):
        self.assertEqual(self.check(ua("A/1")).returncode, 0)


class RealData(unittest.TestCase):
    """The published files, built from this repository's data and history."""

    @classmethod
    def setUpClass(cls):
        cls.repo = Repo(cls, ROOT).build()
        cls.uas = cls.repo.json("user-agents.json")["user_agents"]
        cls.main = [u for u in cls.uas if not u["heuristic"]]

    def lines(self, name):
        return self.repo.text("data/" + name).splitlines()

    def test_text_files_match_the_json(self):
        self.assertEqual(self.lines("user-agents.txt"), [u["ua"] for u in self.main])
        self.assertEqual(self.lines("exact.txt"), [u["ua"] for u in self.main if not u["wildcard"]])
        self.assertEqual(self.lines("regex.txt"), [u["regex"] for u in self.main])
        self.assertEqual(self.lines("regex-any.txt"), list(dict.fromkeys(u["regex_any"] for u in self.main if u["regex_any"])))
        self.assertEqual(self.lines("heuristics.txt"), [u["regex"] for u in self.uas if u["heuristic"]])

    def test_csv_matches_the_json(self):
        with open(self.repo.dir / "_site/data/user-agents.csv", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        as_text = lambda v: str(v).lower() if isinstance(v, bool) else ", ".join(v) if isinstance(v, list) else v
        self.assertEqual(rows, [{k: as_text(u[k]) for k in rows[0]} for u in self.uas])

    def test_feed_files_match_the_json(self):
        by_id = {u["id"]: u for u in self.uas}
        new = self.repo.json("new-7d.json")
        self.assertEqual(new["user_agents"], [u for u in self.uas if u["added"] >= new["meta"]["since"]])
        self.assertEqual(self.lines("new-7d.txt"), [u["ua"] for u in new["user_agents"] if not u["heuristic"]])
        log = self.repo.json("changes.json")["changes"]
        self.assertEqual(sorted(u["id"] for d in log for u in d["added"]), sorted(by_id))
        for day in log:
            for u in day["added"]:
                self.assertEqual(by_id[u["id"]]["added"], day["date"])
            for u in day["edited"]:
                self.assertLessEqual(day["date"], by_id[u["id"]]["modified"])
        posted = sum(int(re.search(r": (\d+) new", i.findtext("title"))[1]) for i in self.repo.feed())
        finished = [u for u in self.main if u["added"] < TODAY.isoformat()]
        if len({u["added"] for u in finished}) <= 30:      # the RSS feed keeps the latest 30 posts
            self.assertEqual(posted, len(finished))

    def test_page_html_lists_every_entry(self):
        self.assertEqual(self.repo.text("index.html").count('<tr class="row">'), len(self.main))

    def test_every_tool_has_a_page_with_all_its_entries(self):
        pages = {p.parent.name: p.read_text(encoding="utf-8") for p in (self.repo.dir / "_site/tools").glob("*/index.html")}
        self.assertEqual(set(pages), {u["tool"] for u in self.main})
        notes = {t["id"]: t["notes"] for t in self.repo.json("user-agents.json")["tools"]}
        for tool, page in pages.items():
            uas = [u for u in self.main if u["tool"] == tool]
            self.assertEqual(page.count('<tr class="row">'), len(uas), tool)
            self.assertIn(f'<link rel="canonical" href="https://aof.s4.nz/tools/{tool}/">', page)
            self.assertEqual("/edit/main/data/tools/" in page, not notes[tool], tool)
            hard = sum(u["generation"] == "hardcoded" for u in uas)
            self.assertIn(f"<dt>Hard-coded</dt><dd>{hard} of {len(uas)}</dd>", page)
            for u in uas:
                self.assertIn(f"<code>{html.escape(u['regex'])}</code>", page)
                self.assertIn(html.escape(u["notes"]), page)
        listed = re.findall(r"<loc>https://aof\.s4\.nz/(.*?)</loc>", self.repo.text("sitemap.xml"))
        self.assertEqual(sorted(listed), sorted(["", *(f"tools/{t}/" for t in pages)]))

    def test_ids_are_unique_and_dates_are_in_order(self):
        self.assertEqual(len({u["id"] for u in self.uas}), len(self.uas))
        for u in self.uas:
            self.assertLessEqual(u["added"], u["modified"], u["ua"])
            self.assertLessEqual(u["modified"], TODAY.isoformat(), u["ua"])

    def test_every_regex_matches_its_own_user_agent(self):
        """In Python, and in JavaScript because the page uses the same regexes."""
        cases = [[u[k], u["example"] or u["ua"]] for u in self.uas for k in ("regex", "regex_any")
                 if u[k] and (u["example"] or not u["wildcard"])]
        cases += [[rx, s.swapcase()] for rx, s in cases if rx.startswith("(?i)")]
        self.assertEqual([c for c in cases if not re.search(*c)], [])
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed, so only Python was checked")
        script = "const c=JSON.parse(require('fs').readFileSync(0));console.log(JSON.stringify(c.filter(([r,s])=>!(r.startsWith('(?i)')?new RegExp(r.slice(4),'i'):new RegExp(r)).test(s))))"
        out = subprocess.run([node, "-e", script], input=json.dumps(cases), capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [])

    def test_ordinary_clients_never_match(self):
        ordinary = [
            "Mozilla/5.0", "Mozilla/5.0 (compatible)", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "curl/8.5.0", "Wget/1.21.4",
            "python-requests/2.31.0", "Go-http-client/1.1", "okhttp/4.12.0", "kube-probe/1.29", "git/2.43.0",
            "aws-cli/2.15.0 Python/3.11.6", "sqlmap/1.8#stable (https://sqlmap.org)", "codex_cli_rs/0.40.0", "claude-code/2.0.1",
        ]
        hits = [(s, u["ua"], k) for u in self.main for k in ("regex", "regex_any") if u[k] for s in ordinary if re.search(u[k], s)]
        self.assertEqual(hits, [])

    def test_a_normal_daily_addition_builds(self):
        """The daily search pushes straight to main, so an ordinary new entry must never be blocked."""
        r = Repo(self, ROOT)
        path = r.dir / "data/tools/redamon.txt"
        path.write_text(path.read_text(encoding="utf-8").rstrip() + "\n\n" + ua(
            "RedAmon-UnitTest/*", example="RedAmon-UnitTest/9.1", regex=r"^RedAmon-UnitTest/[0-9.]+$", first_seen=ago(1),
            source="Test", source_url="https://example.com/x", notes="Test entry"), encoding="utf-8")
        r.commit(TODAY.isoformat())
        after = r.build().entries()
        self.assertEqual(after["RedAmon-UnitTest/*"]["added"], TODAY.isoformat())
        self.assertEqual({k: v["id"] for k, v in after.items() if k != "RedAmon-UnitTest/*"}, {u["ua"]: u["id"] for u in self.uas})


if __name__ == "__main__":
    unittest.main()

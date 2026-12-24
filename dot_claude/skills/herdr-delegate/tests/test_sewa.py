import fcntl
import json
import os
import pty
import random
import re
import select
import socket
import sqlite3
import stat
import struct
import subprocess
import tempfile
import termios
import threading
import time
import unicodedata
import unittest
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))


def installed(folder, name):
    """chezmoi の元のフォルダでは、実行するファイルの名前に executable_ が付く。"""
    source = os.path.join(folder, "executable_" + name)
    return source if os.path.exists(source) else os.path.join(folder, name)


CMD = installed(os.path.join(HERE, "..", "bin"), "sewa")


def pr(n, **kw):
    p = dict(number=n, state="OPEN", isDraft=False, headRefOid="a" * 40, headRefName="b%d" % n, baseRefName="main",
             mergeable="MERGEABLE", reviewDecision=None, ci="SUCCESS")
    p.update(kw)
    ci = p.pop("ci")
    p["reviewThreads"] = {"nodes": [{"isResolved": False}] * p.pop("threads", 0)}
    p["commits"] = {"nodes": [{"commit": {"statusCheckRollup": {"state": ci}}}]}
    return p


class Case(unittest.TestCase):
    ONE_ACCOUNT = """case "$1 $2" in
"auth status") echo '{"hosts": {"github.com": [{"login": "me", "active": true}]}}'; exit;;
"auth token") echo t; exit;; esac
"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.env = dict(os.environ, COS_HOME=self.dir + "/cos", PATH=self.dir + ":" + os.environ["PATH"], HERDR_PANE_ID="cos-pane")
        self.env.pop("HERDR_SOCKET_PATH", None)  # 本物の herdr のフォーカスを動かさない。
        self.fake("gh", self.ONE_ACCOUNT + 'cat "%s/gh.json"' % self.dir)
        self.fake("herdr", 'case "$1" in agent) cat "%s/agents.json";; *) echo "$@" >> "%s/notify";; esac' % (self.dir, self.dir))
        self.codex(5, 37)
        self.agents({"p1": "working"})
        self.run_("new", "job", "repo=o/r", "pane=p1", "prs=1,2")

    def fake(self, name, body):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def codex(self, current, weekly):
        limits = {"primary": {"usedPercent": current, "resetsAt": int(time.time()) + 3600},
                  "secondary": {"usedPercent": weekly, "resetsAt": int(time.time()) + 86400}}
        with open(self.dir + "/codex.json", "w") as f:
            f.write(json.dumps({"id": 2, "result": {"rateLimits": limits}}) + "\n")
        self.fake("codex", 'read a; echo \'{"id": 1, "result": {}}\'; read b; read c; cat "%s/codex.json"' % self.dir)

    def claude(self, name, age=0, sure=True, **windows):
        os.makedirs(self.dir + "/cos/usage", exist_ok=True)
        with open("%s/cos/usage/%s.json" % (self.dir, name), "w") as f:
            data = {k: v and {"used_percentage": v[0], "resets_at": int(time.time()) + v[1]} for k, v in windows.items()}
            json.dump(data if age is None else dict(data, at=int(time.time()) - age, sure=sure), f)

    def agents(self, m):
        with open(self.dir + "/agents.json", "w") as f:
            json.dump({"result": {"agents": [{"pane_id": k, "agent_status": v} for k, v in m.items()]}}, f)

    def prs(self, *ps):
        with open(self.dir + "/gh.json", "w") as f:
            json.dump({"data": {"repository": {"pr%d" % p["number"]: p for p in ps}}}, f)

    def run_(self, *args, pane=None, code=0):
        env = dict(self.env, HERDR_PANE_ID=pane) if pane else self.env
        p = subprocess.run([CMD] + list(args), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout) if p.stdout else p.stderr

    def task(self):
        return self.run_("list")["tasks"][0]


class Writes(Case):
    def test_waiting_requires_needs_and_working_clears_it(self):
        self.run_("set", "job", "state=waiting", code=1)
        self.run_("set", "job", "needs=you: x", code=1)
        self.run_("set", "job", "state=waiting", 'needs=you: a "b" = c: d')
        self.assertEqual(self.run_("get", "job")["needs"], 'you: a "b" = c: d')
        self.run_("set", "job", "state=working")
        self.assertNotIn("needs", self.run_("get", "job"))

    def test_state_change_drops_old_needs(self):
        self.run_("set", "job", "state=waiting", "needs=ci: 1")
        self.run_("set", "job", "state=review")
        self.assertNotIn("needs", self.run_("get", "job"))
        self.run_("set", "job", "state=waiting", code=1)
        self.run_("set", "job", "state=hold", "needs=A: 返事")
        self.run_("set", "job", "state=hold", "note=x")
        self.assertEqual(self.run_("get", "job")["needs"], "A: 返事")

    def test_late_write_does_not_reopen_closed(self):
        self.run_("set", "job", "state=closed")
        self.run_("set", "job", "state=working", pane="p1", code=1)
        self.assertEqual(self.run_("get", "job")["state"], "closed")
        self.run_("resume", "job", "pane=p2")
        self.assertEqual(self.run_("get", "job")["state"], "working")

    def test_rejects_bad_input_and_duplicate(self):
        for args in (["set", "job", "state=done"], ["set", "job", "foo=1"], ["set", "job", "prs=x"],
                     ["set", "none", "note=1"], ["new", "job", "repo=o/r"]):
            self.run_(*args, code=1)

    def test_only_worker_question_notifies(self):
        self.run_("set", "job", "state=waiting", "needs=you: by cos")
        self.run_("set", "job", "state=waiting", "needs=ci: 1", pane="p1")
        self.assertFalse(os.path.exists(self.dir + "/notify"))
        self.run_("set", "job", "state=waiting", "needs=you: 承認", pane="p1")
        self.run_("set", "job", "state=waiting", "needs=you: 承認", pane="p1")
        with open(self.dir + "/notify") as f:
            self.assertEqual(len(f.readlines()), 1)

    def test_concurrent_writers_keep_every_change_and_history(self):
        rnd = random.Random(1)
        jobs = [("note", "n%d" % i) for i in range(20)] + [("branch", "b%d" % i) for i in range(20)]
        rnd.shuffle(jobs)
        with ThreadPoolExecutor(10) as ex:
            list(ex.map(lambda j: self.run_("set", "job", "%s=%s" % j, pane="p1"), jobs))
        row = self.run_("get", "job")
        changes = self.run_("changes", "--offline")["changes"]
        for field in ("note", "branch"):
            lines = [c.split(": ", 1)[1].split(" → ") for c in changes if "] %s:" % field in c]
            self.assertEqual(len(lines), 20)
            self.assertEqual([x[1] for x in lines[:-1]], [x[0] for x in lines[1:]])
            self.assertEqual(lines[-1][1], row[field])


class Reads(Case):
    def test_flags(self):
        self.prs(pr(1, state="MERGED"), pr(2, baseRefName="b1", ci="FAILURE", mergeable="CONFLICTING", threads=2))
        flags = " ".join(self.task()["flags"])
        for word in ("CI 失敗: #2", "コンフリクト: #2", "未解決のコメント: #2", "base のまま: #2"):
            self.assertIn(word, flags)
        self.prs(pr(1, state="MERGED"), pr(2, state="MERGED"))
        self.assertIn("片付け", " ".join(self.task()["flags"]))

    def test_agent_flags(self):
        self.prs(pr(1), pr(2))
        for status, args, word in (("idle", ["state=working"], "止まっている"), ("blocked", ["state=working"], "ダイアログ"),
                                   ("working", ["state=waiting", "needs=you: x"], "you のまま")):
            self.agents({"p1": status})
            self.run_("set", "job", *args)
            self.assertIn(word, " ".join(self.task()["flags"]))
        self.agents({})
        self.assertIn("agent がいない", " ".join(self.task()["flags"]))

    def test_you_comes_first(self):
        self.prs(pr(1), pr(2))
        self.run_("set", "job", "state=waiting", "needs=you: 承認")
        self.run_("new", "later", "repo=o/r", "pane=p1")
        self.assertEqual(self.task()["YOU"], "承認")

    def test_github_changes_are_reported_once(self):
        self.prs(pr(1), pr(2))
        self.run_("changes")
        self.prs(pr(1, headRefOid="c" * 40), pr(2))
        self.task()
        self.assertEqual(len(self.run_("changes", "--peek")["changes"]), 1)
        got = self.run_("changes")
        self.assertIn("#1 head: aaaaaaa → ccccccc", got["changes"][0])
        self.assertEqual(self.run_("changes")["changes"], [])
        self.assertEqual(len(self.run_("changes", "--since", str(got["since"]))["changes"]), 1)

    def test_github_failure_is_visible(self):
        self.fake("gh", "echo boom >&2; exit 1")
        self.assertIn("boom", self.run_("list")["errors"][0])


FAKE_GH = """#!/usr/bin/python3
import json, os, re, sys
d = os.path.dirname(os.path.abspath(__file__))
c = json.load(open(d + "/world.json"))
args = sys.argv[1:]
login = next((k for k in c["sees"] if os.environ.get("GH_TOKEN") == "SECRET-" + k), c["active"])
with open(d + "/calls", "a") as f:
    f.write(json.dumps({"args": args, "login": login}) + "\\n")
if args[:2] == ["auth", "status"]:
    print(json.dumps({"hosts": {"github.com": [{"login": k, "active": k == c["active"]} for k in c["sees"]]}}))
elif args[:2] == ["auth", "token"]:
    user = args[args.index("--user") + 1]
    if user not in c["sees"]:
        sys.exit("no oauth token found for " + user)
    print("SECRET-" + user)
elif args[0] == "api":
    if login in c["fail"]:
        sys.exit("%s %s" % (c["fail"][login], os.environ.get("GH_TOKEN")))
    repo = "/".join(re.findall('(?:owner|name): "([^"]+)"', args[-1])[:2])
    numbers = re.findall("number: (\\\\d+)", args[-1])
    errors = []
    if repo not in c["sees"][login]:
        data, errors = None, [{"type": "NOT_FOUND", "path": ["repository"], "message": "Could not resolve to a Repository"}]
    else:
        data = {"pr" + n: c["prs"].get(n) for n in numbers}
        errors = [{"type": "NOT_FOUND", "path": ["repository", "pr" + n], "message": "Could not resolve to a PullRequest"}
                  for n in numbers if n not in c["prs"]]
    print(json.dumps({"data": {"repository": data}, "errors": errors}))
    if errors:
        sys.exit("gh: " + errors[0]["message"])
else:
    sys.exit("unexpected")
"""


class Accounts(Case):
    def setUp(self):
        super().setUp()
        self.run_("new", "two", "repo=x/y", "pane=p1", "prs=7")
        with open(self.dir + "/gh", "w") as f:
            f.write(FAKE_GH)
        self.world()

    def world(self, active="a", sees=None, fail=None, prs=(1, 2, 7)):
        with open(self.dir + "/world.json", "w") as f:
            json.dump({"active": active, "sees": sees or {"a": ["x/y"], "b": ["o/r"]}, "fail": fail or {},
                       "prs": {str(n): pr(n) for n in prs}}, f)

    def calls(self):
        path = self.dir + "/calls"
        found = [json.loads(x) for x in open(path)] if os.path.exists(path) else []
        if found:
            os.remove(path)
        return found

    def asked(self):
        return [c["login"] for c in self.calls() if c["args"][0] == "api"]

    def seen(self):
        got = self.run_("list")
        return {t["task"] for t in got["tasks"] if isinstance(t["pr"], dict)}, got.get("errors", [])

    def test_both_repositories_whichever_is_active(self):
        for active in ("a", "b"):
            self.world(active)
            self.assertEqual(self.seen(), ({"job", "two"}, []))
            self.assertNotIn("errors", self.run_("changes"))
            text = subprocess.run([CMD, "ui", "--once"], env=self.env, stdout=subprocess.PIPE, universal_newlines=True).stdout
            self.assertEqual(text.count("CI 成功"), 2)
        self.assertFalse([c for c in self.calls() if "switch" in c["args"]])

    def test_remembers_account(self):
        self.seen()
        self.calls()
        self.seen()
        calls = self.calls()
        self.assertEqual(sorted(c["login"] for c in calls if c["args"][0] == "api"), ["a", "b"])
        self.assertFalse([c for c in calls if c["args"][:2] == ["auth", "status"]])

    def test_ui_remembers_without_writing(self):
        with open(self.dir + "/cos/status.db", "rb") as f:
            before = f.read()
        master, slave = pty.openpty()
        p = subprocess.Popen([CMD, "ui", "--github", "0.3"], env=self.env, stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        self.addCleanup(lambda: (p.kill(), p.wait(), os.close(master)))
        end, found = time.time() + 15, []
        while time.time() < end and len([c for c in found if c["args"][0] == "api"]) < 9:
            if select.select([master], [], [], 0.1)[0]:
                os.read(master, 65536)
            found = [json.loads(x) for x in open(self.dir + "/calls") if x.endswith("\n")] if os.path.exists(self.dir + "/calls") else []
        self.assertGreaterEqual(len([c for c in found if c["args"][0] == "api"]), 9)
        self.assertLessEqual(len([c for c in found if c["args"][:2] == ["auth", "status"]]), 2)
        with open(self.dir + "/cos/status.db", "rb") as f:
            self.assertEqual(f.read(), before)

    def test_ui_works_before_table_exists(self):
        db = sqlite3.connect(self.dir + "/cos/status.db")
        db.execute("DROP TABLE gh_accounts")
        db.close()
        text = subprocess.run([CMD, "ui", "--once"], env=self.env, stdout=subprocess.PIPE, universal_newlines=True).stdout
        self.assertEqual(text.count("CI 成功"), 2)

    def test_chooses_again_when_hidden_or_logged_out(self):
        self.seen()
        self.world(sees={"a": ["x/y", "o/r"], "b": []})
        self.assertEqual(self.seen(), ({"job", "two"}, []))
        self.world("b", sees={"b": ["x/y", "o/r"]})
        self.assertEqual(self.seen(), ({"job", "two"}, []))
        self.calls()
        self.seen()
        self.assertEqual(self.asked(), ["b", "b"])

    def test_invisible_everywhere_is_an_error_and_keeps_other(self):
        self.world(sees={"a": ["x/y"], "b": []})
        seen, errors = self.seen()
        self.assertEqual(seen, {"two"})
        self.assertEqual(errors, ["github o/r: gh: Could not resolve to a Repository"])

    def test_other_failure_is_not_taken_as_invisible(self):
        self.seen()
        self.calls()
        self.world(sees={"a": ["x/y", "o/r"], "b": ["o/r"]}, fail={"b": "network down"})
        seen, errors = self.seen()
        self.assertEqual(seen, {"two"})
        self.assertIn("network down", errors[0])
        self.assertEqual(sorted(self.asked()), ["a", "b"])
        self.world()
        self.seen()
        self.assertEqual(sorted(self.asked()), ["a", "b"])

    def test_failure_while_choosing_is_reported_and_not_remembered(self):
        self.world(fail={"b": "network down"})
        seen, errors = self.seen()
        self.assertEqual(seen, {"two"})
        self.assertIn("network down", errors[0])
        self.assertNotIn("Could not resolve", errors[0])
        self.world()
        self.assertEqual(self.seen(), ({"job", "two"}, []))

    def test_missing_pr_is_not_taken_as_invisible_repository(self):
        self.seen()
        self.calls()
        self.world(sees={"a": ["x/y", "o/r"], "b": ["o/r"]}, prs=(1, 7))
        self.assertIn("PullRequest", self.seen()[1][0])
        self.assertEqual(sorted(self.asked()), ["a", "b"])

    def test_token_is_only_in_child_environment(self):
        text = json.dumps(self.run_("list"))
        self.world(fail={"a": "boom", "b": "boom"})
        text += json.dumps(self.run_("list")) + json.dumps(self.run_("changes"))
        ui = subprocess.run([CMD, "ui", "--once"], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True).stdout
        self.assertIn("boom", ui)
        self.assertIn("boom", text)
        text += ui + json.dumps([c["args"] for c in self.calls()])
        for root, _, names in os.walk(self.dir + "/cos"):
            for name in names:
                with open(os.path.join(root, name), "rb") as f:
                    text += f.read().decode("latin-1")
        self.assertNotIn("SECRET", text)


class Worker(Case):
    def job(self):
        return self.run_("get", "job")

    def notices(self):
        try:
            with open(self.dir + "/notify") as f:
                return f.readlines()
        except FileNotFoundError:
            return []

    def test_ask_and_back(self):
        self.run_("ask", 'a "b" = c', pane="p1")
        self.assertEqual((self.job()["state"], self.job()["needs"]), ("waiting", 'you: a "b" = c'))
        self.assertEqual(len(self.notices()), 1)
        self.assertIn('job: a "b" = c', self.notices()[0])
        self.run_("back", pane="p1")
        self.assertEqual(self.job()["state"], "working")
        self.assertNotIn("needs", self.job())

    def test_ci_and_codex_wait_without_notice(self):
        for who in ("ci", "codex"):
            self.run_(who, "結果", pane="p1")
            self.assertEqual((self.job()["state"], self.job()["needs"]), ("waiting", who + ": 結果"))
        self.assertEqual(self.notices(), [])

    def test_prefix_is_not_doubled_and_empty_is_rejected(self):
        self.run_("ask", "you: 承認", pane="p1")
        self.assertEqual(self.job()["needs"], "you: 承認")
        for args in (["ask", " "], ["ci", "ci:"], ["done", " "], ["pr", ","], ["pr", "x"]):
            self.run_(*args, pane="p1", code=1)

    def test_pr_adds_to_registered(self):
        self.run_("pr", "#3", "2", pane="p1")
        self.assertEqual(self.job()["prs"], "1,2,3")

    def test_concurrent_pr_keeps_all(self):
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(lambda n: self.run_("pr", str(n), pane="p1"), range(10, 26)))
        self.assertEqual({int(n) for n in self.job()["prs"].split(",")}, {1, 2} | set(range(10, 26)))

    def test_done(self):
        self.run_("done", "全部通った", pane="p1")
        job = self.job()
        self.assertEqual((job["state"], job["needs"], job["result"]), ("review", "you: PR のレビュー", "全部通った"))
        self.run_("done", "ok", "--you", "UI を見る", pane="p1")
        self.assertEqual(self.job()["needs"], "you: UI を見る")

    def test_done_without_pr_needs_you(self):
        self.run_("new", "nopr", "repo=o/r", "pane=p5")
        self.assertIn("PR", self.run_("done", "ok", pane="p5", code=1))
        self.run_("done", "ok", "--you", "見る", pane="p5")

    def test_does_not_guess_task(self):
        before = self.job()
        self.assertIn("p9", self.run_("ask", "x", pane="p9", code=1))
        del self.env["HERDR_PANE_ID"]
        self.assertIn("HERDR_PANE_ID", self.run_("ask", "x", code=1))
        self.run_("new", "other", "repo=o/r", "pane=p1")
        err = self.run_("back", pane="p1", code=1)
        self.assertIn("job, other", err)
        self.assertEqual(self.job(), before)
        self.run_("ask", "x", "--task", "job", pane="p1")
        self.assertEqual(self.job()["needs"], "you: x")

    def test_closed_task_is_not_changed(self):
        self.run_("set", "job", "state=closed")
        self.assertIn("resume", self.run_("back", pane="p1", code=1))
        self.assertIn("resume", self.run_("back", "--task", "job", pane="p1", code=1))
        self.run_("new", "next", "repo=o/r", "pane=p1")
        self.run_("ask", "x", pane="p1")
        self.assertEqual(self.run_("get", "next")["needs"], "you: x")


def width(text):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


class Ui(Case):
    def once(self, columns=100, code=0, args=()):
        p = subprocess.run([CMD, "ui", "--once"] + list(args), env=dict(self.env, COLUMNS=str(columns)), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, code, p.stderr)
        return p.stdout

    def open(self, *args, columns=100, rows=60):
        master, slave = pty.openpty()
        self.size(master, columns, rows)
        p = subprocess.Popen([CMD, "ui"] + list(args), env=self.env, stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        self.addCleanup(lambda: (p.kill(), p.wait(), os.close(master)))
        self.out = ""
        return p, master

    def size(self, fd, columns, rows):
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))

    def until(self, fd, test):
        end = time.time() + 15
        while time.time() < end:
            if select.select([fd], [], [], 0.2)[0]:
                self.out += os.read(fd, 65536).decode("utf-8", "ignore")
            page = re.sub(r"\x1b\[[?0-9;]*[A-Za-z]", "", self.out.rpartition("\x1b[J")[0].rpartition("\x1b[H")[2])
            if test(page):
                return page
        self.fail(page)

    def test_order_and_contents(self):
        self.prs(pr(1, reviewDecision="APPROVED"), pr(2, ci="FAILURE"))
        for name, args in (("held", ["state=hold", "needs=A: 返事"]), ("rev", ["state=review"]),
                           ("wai", ["state=waiting", "needs=ci: 完了"])):
            self.run_("new", name, "repo=o/r", "pane=p1", *args)
        self.run_("new", "asks", "repo=o/r", "pane=p7", "prs=1", "state=review", "needs=you: 見て")
        text = self.once()
        order = [text.index(x) for x in ("asks", "job", "wai", "rev", "held")]
        self.assertEqual(order, sorted(order))
        for word in ("あなた: 見て", "pane p7", "https://github.com/o/r/pull/1", "CI 成功 1/2", "承認 1/2", "CI 失敗: #2", "A: 返事"):
            self.assertIn(word, text)

    def test_pr_without_ci_is_not_shown_as_failing(self):
        self.prs(pr(1, ci=None), pr(2, ci=None))
        self.assertIn("CI なし", self.once())
        self.prs(pr(1, ci=None), pr(2))
        self.assertIn("CI 成功 1/1", self.once())

    def usage(self, columns=120):
        """見出し、current、weekly の3行。"""
        found = self.once(columns).splitlines()
        i = next(i for i, x in enumerate(found) if x.startswith("current"))
        return found[i - 1:i + 2]

    def test_usage_side_by_side(self):
        self.prs(pr(1), pr(2))
        self.claude("a", five_hour=(42.4, 3600), seven_day=(81, 86400))
        head, current, weekly = self.usage(75)
        self.assertRegex(head, r"^ +Claude.* Codex")
        self.assertRegex(current, r"^current +█{4}░{6} +42% .*  [█░]{10} +5%")
        self.assertRegex(weekly, r"^weekly +█{8}░{2} +81% .*  █{4}░{6} +37%")

    def test_usage_columns_do_not_move_with_age_or_values(self):
        self.prs(pr(1), pr(2))
        for columns in (120, 60, 50, 36, 26):
            starts, ends = set(), set()
            for age, used in ((0, 5), (600, 42), (7200, 100), (200000, 0)):
                self.claude("a", age, five_hour=(used, 3600), seven_day=(used, 400000))
                head, *values = self.usage(columns)
                starts.add(width(head[:head.index("Codex")]))
                for line in values:
                    ends.add(tuple(width(line[:m.start()]) for m in re.finditer("%", line)))
                    bars = [width(line[:m.start()]) for m in re.finditer("[█░]+", line)]
                    starts.update(bars[1:])
            self.assertEqual((len(starts), len(ends)), (1, 1), columns)

    def test_usage_follows_last_received_even_if_lower(self):
        """先に受け取った 92% の後、同じ枠のまま 2% に下がった場合。"""
        self.prs(pr(1), pr(2))
        self.claude("new", 60, five_hour=(12, 9000), seven_day=(2, 86400))
        self.claude("night", 36000, five_hour=None, seven_day=(92, 86400))
        head, current, weekly = self.usage()
        self.assertRegex(current, r"^current +\S+ +12%")
        self.assertRegex(weekly, r"^weekly +\S+ +2%")
        self.assertIn("Claude（1分前）", head)

    def test_usage_age_is_marked_when_not_certain(self):
        self.prs(pr(1), pr(2))
        self.claude("a", None, five_hour=(12, 9000), seven_day=(92, 86400))
        self.assertIn("Claude（時刻不明）", self.usage()[0])
        self.claude("b", 7200, sure=False, five_hour=(12, 9000), seven_day=(2, 86400))
        head, _, weekly = self.usage()
        self.assertIn("Claude（約2時間前）", head)
        self.assertRegex(weekly, r"^weekly +\S+ +2%")

    def test_usage_skips_broken_record(self):
        self.prs(pr(1), pr(2))
        self.claude("a", five_hour=(12, 9000), seven_day=(2, 86400))
        for name, text in (("x", "{"), ("y", "[]"), ("z", '{"at": "?", "seven_day": {}}'), ("m", '{"at": null, "absent": true}')):
            with open("%s/cos/usage/%s.json" % (self.dir, name), "w") as f:
                f.write(text)
        self.assertRegex(self.usage()[2], r"^weekly +\S+ +2%")

    def test_usage_after_reset_is_not_shown_as_used(self):
        self.prs(pr(1), pr(2))
        self.claude("a", five_hour=(90, -60), seven_day=(40, 86400))
        _, current, weekly = self.usage()
        self.assertRegex(current, r"^current +リセット済み .* 5%")
        self.assertRegex(weekly, r"^weekly +\S+ +40%")

    def test_usage_failure_does_not_hide_tasks(self):
        self.prs(pr(1), pr(2))
        self.fake("codex", "exit 1")
        text = self.once()
        self.assertRegex(text, r"Codex: 取得に失敗")
        self.assertIn("まだ記録していない", text)
        self.assertIn("CI 成功 2/2", text)

    def test_never_writes(self):
        self.prs(pr(1), pr(2))
        self.run_("changes")
        self.prs(pr(1, headRefOid="c" * 40), pr(2))
        with open(self.dir + "/cos/status.db", "rb") as f:
            before = f.read()
        self.once()
        with open(self.dir + "/cos/status.db", "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(len(self.run_("changes")["changes"]), 1)

    def test_no_tasks_fits_narrow_width(self):
        self.run_("set", "job", "state=closed")
        text = self.once(12)
        self.assertIn("進行中の依", text)
        self.assertLessEqual(max(map(width, text.splitlines())), 12)

    def test_missing_db_is_reported_and_not_created(self):
        self.env["COS_HOME"] = self.dir + "/none"
        self.assertIn("取得に失敗", self.once(code=1))
        self.assertFalse(os.path.exists(self.dir + "/none"))

    def test_fits_narrow_width_and_drops_control_characters(self):
        self.prs(pr(1), pr(2, ci="FAILURE"))
        self.run_("set", "job", "state=waiting", "needs=you: とても長い\x1b[31m 依頼の内容\nの mixed text を確認する")
        self.claude("a", five_hour=(42, 3600), seven_day=(81, 86400))
        for columns in (12, 24, 40, 200):
            text = self.once(columns)
            self.assertNotIn("\x1b", text)
            self.assertLessEqual(max(map(width, text.splitlines())), columns)

    def test_keeps_last_content_when_github_fails(self):
        self.prs(pr(1), pr(2))
        _, fd = self.open("--interval", "0.2", "--github", "0.2")
        self.until(fd, lambda p: "CI 成功 2/2" in p)
        self.fake("gh", "echo boom >&2; exit 1")
        page = self.until(fd, lambda p: "boom" in p)
        self.assertIn("CI 成功 2/2", page)
        self.assertRegex(page, r"取得に失敗。\d\d:\d\d")

    def test_github_is_asked_less_often_than_db(self):
        self.prs(pr(1), pr(2))
        self.fake("gh", self.ONE_ACCOUNT + 'echo x >> "%s/calls"; cat "%s/gh.json"' % (self.dir, self.dir))
        _, fd = self.open("--interval", "0.2")
        self.until(fd, lambda p: "CI 成功 2/2" in p)
        self.run_("set", "job", "state=waiting", "needs=you: 新しい質問")
        self.until(fd, lambda p: "新しい質問" in p)
        with open(self.dir + "/calls") as f:
            self.assertEqual(len(f.readlines()), 1)

    def test_resize_scroll_and_quit(self):
        self.prs(pr(1), pr(2))
        p, fd = self.open()
        self.until(fd, lambda t: "CI 成功" in t)
        self.size(fd, 20, 6)
        page = self.until(fd, lambda t: len(t.split("\r\n")) == 6 and "┌" in t)
        self.assertLessEqual(max(map(width, page.split("\r\n"))), 20)
        os.write(fd, b"\x1b[6~")
        self.until(fd, lambda t: "┌" not in t and "│" in t)
        os.write(fd, b"q")
        self.assertEqual(p.wait(5), 0)


class FakeHerdr:
    """pane.focus の頼みを控え、known にない pane は、ない と答える。"""

    def __init__(self, path, known):
        self.asked, self.known = [], known
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.server.accept()
            except OSError:
                return
            with c, c.makefile() as f:
                m = json.loads(f.readline())
                self.asked.append((m["method"], m["params"]["pane_id"]))
                ok = m["params"]["pane_id"] in self.known
                c.sendall((json.dumps({"id": m["id"], "result": {}} if ok else
                                      {"id": m["id"], "error": {"code": "pane_not_found", "message": "x"}}) + "\n").encode())


class Picking(Ui):
    """選択、詳細、カテゴリーの移動、pane への移動。"""

    def setUp(self):
        super().setUp()
        self.prs(pr(1), pr(2, ci="FAILURE"))
        for name, args in (("ask1", ["state=review", "needs=you: 見て"]), ("rev1", ["state=review"]), ("rev2", ["state=review"]),
                           ("held", ["state=hold"])):
            self.run_("new", name, "repo=o/r", "pane=" + name, *args)
        # 同じ秒に作ると並びが決まらないので、更新の時刻をずらす。
        db = sqlite3.connect(self.dir + "/cos/status.db")
        db.execute("UPDATE tasks SET updated_at = '2026-01-01T00:00:00+0900' WHERE task = 'rev1'")
        db.commit()
        db.close()
        # 画面の順: ask1（あなた）, job（作業中）, rev2, rev1（レビュー）, held（保留）
        self.herdr = FakeHerdr(self.dir + "/sock", {"p1"})
        self.addCleanup(self.herdr.server.close)
        self.env["HERDR_SOCKET_PATH"] = self.dir + "/sock"

    def picked(self, page):
        """枠の中の依頼の名前。枠がちょうど1つのときだけ返す。"""
        rows = page.split("\r\n")
        tops = [i for i, x in enumerate(rows) if x.startswith("┌")]
        return rows[tops[0] + 1].strip("│ ").split()[0] if len(tops) == 1 and rows[tops[0] + 1].startswith("│") else None

    def press(self, fd, keys, want):
        os.write(fd, keys.encode())
        return self.until(fd, lambda t: self.picked(t) == want)

    def start(self, *args, **kw):
        p, fd = self.open(*args, **kw)
        self.until(fd, lambda t: self.picked(t) == "ask1" and "CI 失敗" in t)
        return p, fd

    def test_moves_one_by_one_and_stops_at_ends(self):
        _, fd = self.start()
        for keys, want in (("j", "job"), ("\x1b[B", "rev2"), ("\x1bOB", "rev1"), ("k", "rev2"), ("\x1b[A", "job"),
                           ("kkkk", "ask1"), ("jjjjjjjj", "held")):
            self.press(fd, keys, want)

    def test_tab_goes_to_head_of_each_category(self):
        _, fd = self.start()
        for keys, want in (("\t", "job"), ("\t", "rev2"), ("j", "rev1"), ("\t", "held"), ("\t", "ask1"), ("\x1b[Z", "held"), ("\x1b[Z", "rev2")):
            self.press(fd, keys, want)

    def test_frame_does_not_move_lines(self):
        _, fd = self.start()
        at = lambda t: [i for i, x in enumerate(t.split("\r\n")) if "held" in x]
        before = at(self.until(fd, lambda t: self.picked(t) == "ask1"))
        self.assertEqual(at(self.press(fd, "jj", "rev2")), before)

    def test_scrolls_to_selection(self):
        for columns, rows in ((100, 12), (24, 10)):
            _, fd = self.open(columns=columns, rows=rows)
            self.until(fd, lambda t: self.picked(t) == "ask1")
            for want in ("job", "rev2", "rev1", "held"):
                page = self.press(fd, "j", want)
                self.assertLessEqual(max(map(width, page.split("\r\n"))), columns)
            self.press(fd, "kkkk", "ask1")

    def test_keeps_selection_when_order_changes(self):
        _, fd = self.start("--interval", "0.2")
        self.press(fd, "jj", "rev2")
        self.run_("set", "rev2", "state=waiting", "needs=you: 急ぎ")
        self.until(fd, lambda t: "急ぎ" in t and self.picked(t) == "rev2")
        self.run_("set", "rev2", "state=closed")
        self.until(fd, lambda t: "rev2" not in t and self.picked(t))

    def test_space_toggles_details(self):
        self.run_("set", "job", "note=覚え書き", "branch=feat/x", "worktree=/w/t", "result=一行目\n二行目")
        _, fd = self.start()
        page = self.press(fd, "j", "job")
        self.assertNotIn("覚え書き", page)
        os.write(fd, b" ")
        page = self.until(fd, lambda t: "覚え書き" in t)
        for word in ("feat/x", "/w/t", "一行目", "二行目", "#1: open · b1 → main · CI 成功", "#2: open · b2 → main · CI 失敗", "[cos] note: - → 覚え書き"):
            self.assertIn(word, page)
        os.write(fd, b" ")
        self.until(fd, lambda t: "覚え書き" not in t and self.picked(t) == "job")

    def test_details_use_wide_width(self):
        text = "x" * 150
        self.run_("set", "ask1", "note=" + text)
        for columns, shown in ((100, False), (240, True)):
            _, fd = self.open(columns=columns, rows=60)
            self.until(fd, lambda t: self.picked(t) == "ask1")
            os.write(fd, b" ")
            page = self.until(fd, lambda t: "最近の変化" in t)
            self.assertEqual("→ " + text in page, shown)

    def test_details_give_spare_width_to_long_old_value(self):
        text = "x" * 150
        self.run_("set", "ask1", "note=" + text)
        self.run_("set", "ask1", "note=y")
        _, fd = self.open(columns=240, rows=60)
        self.until(fd, lambda t: self.picked(t) == "ask1")
        os.write(fd, b" ")
        self.until(fd, lambda t: "note: " + text + " → y" in t)

    def test_details_open_quickly_with_long_value(self):
        self.run_("set", "ask1", "note=" + "x" * 20000)
        self.run_("set", "ask1", "note=y")
        _, fd = self.start()
        began = time.time()
        os.write(fd, b" ")
        self.until(fd, lambda t: "最近の変化" in t)
        self.assertLess(time.time() - began, 3)

    def test_details_fit_narrow_width(self):
        self.run_("set", "ask1", "note=" + "長い説明 mixed text " * 9)
        _, fd = self.open(columns=24, rows=50)
        self.until(fd, lambda t: self.picked(t) == "ask1")
        os.write(fd, b" ")
        page = self.until(fd, lambda t: "メモ" in t)
        self.assertLessEqual(max(map(width, page.split("\r\n"))), 24)

    def test_enter_goes_to_pane(self):
        p, fd = self.start()
        self.press(fd, "j", "job")
        os.write(fd, b"\r")
        end = time.time() + 5
        while not self.herdr.asked and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.herdr.asked, [("pane.focus", "p1")])
        self.press(fd, "j", "rev2")
        self.assertIsNone(p.poll())

    def test_popup_closes_only_after_moving(self):
        p, fd = self.start("--popup")
        os.write(fd, b"\r")
        self.until(fd, lambda t: "pane ask1 は閉じられている" in t)
        self.assertIsNone(p.poll())
        self.press(fd, "j", "job")
        os.write(fd, b"\r")
        self.assertEqual(p.wait(5), 0)
        self.assertEqual(self.herdr.asked[-1], ("pane.focus", "p1"))

    def test_enter_without_pane_or_herdr_gives_reason(self):
        self.run_("set", "ask1", "pane=")
        del self.env["HERDR_SOCKET_PATH"]
        _, fd = self.start()
        os.write(fd, b"\r")
        self.until(fd, lambda t: "pane が記録されていない" in t)
        self.press(fd, "j", "job")
        os.write(fd, b"\r")
        self.until(fd, lambda t: "herdr の中で開いていない" in t)
        self.assertEqual(self.herdr.asked, [])

    def test_esc_quits_but_split_arrow_does_not(self):
        p, fd = self.start()
        os.write(fd, b"\x1b")
        time.sleep(0.01)
        self.press(fd, "[B", "job")
        os.write(fd, b"\x1b[")
        time.sleep(0.2)
        self.press(fd, "B", "rev2")
        os.write(fd, b"\x1b")
        self.assertEqual(p.wait(5), 0)

    def test_esc_followed_by_other_key_quits(self):
        p, fd = self.start()
        os.write(fd, b"\x1bq")
        self.assertEqual(p.wait(5), 0)

    def test_details_drop_control_characters(self):
        self.run_("new", "odd", "repo=o\x1b[2J/r", "pane=p\x1b[3J", "prs=1", "state=waiting", "needs=you: 見て", "note=n\x1b[4J")
        _, fd = self.open()
        if self.picked(self.until(fd, lambda t: self.picked(t))) != "odd":
            self.press(fd, "j", "odd")
        os.write(fd, b" ")
        self.until(fd, lambda t: "最近の変化" in t)
        for code in ("\x1b[2J", "\x1b[3J", "\x1b[4J"):
            self.assertNotIn(code, self.out)


# Ui のテストは Ui と Dopa で流す。
for name in [n for n in dir(Ui) if n.startswith("test_")]:
    setattr(Picking, name, None)


class Names(Case):
    def out(self, cmd, *args):
        return subprocess.run([cmd] + list(args), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True).stdout

    def test_no_subcommand_is_status(self):
        self.prs(pr(1), pr(2))
        for args in ([], ["--once"], ["status"], ["status", "--once"], ["ui", "--once"]):
            self.assertIn("CI 成功 2/2", self.out(CMD, *args), args)
        self.assertIn("SCORE", self.out(CMD, "--dopa"))
        self.assertIn("usage: sewa", self.out(CMD, "--help"))

    def test_old_name_works(self):
        old = self.dir + "/cos-status"
        os.symlink(os.path.abspath(CMD), old)
        self.assertEqual(json.loads(self.out(old, "get", "job"))["task"], "job")
        self.assertTrue(self.out(old, "get", "none").startswith("cos-status: "))


STATUSLINE = os.environ.get("STATUSLINE") or installed(os.path.join(HERE, "..", "..", ".."), "statusline.sh")


@unittest.skipUnless(os.path.exists(STATUSLINE), "statusline がない")
class Statusline(Ui):
    """statusline に実際の入力を渡し、画面に出る値を確かめる。"""

    def setUp(self):
        super().setUp()
        self.prs(pr(1), pr(2))
        self.now = int(time.time())
        self.week = self.now + 86400

    def line(self, session, weekly=None, current=None, answered=None, ttl="1h", **extra):
        """answered は、最後の応答が何秒前か。None なら起動してから応答がない。"""
        data = dict({"session_id": session, "cwd": "/tmp", "model": {"display_name": "Opus"},
                     "context_window": {"used_percentage": 12.7}}, **extra)
        if weekly is not None:
            data["rate_limits"] = {"seven_day": {"used_percentage": weekly, "resets_at": self.week}}
            if current is not None:
                data["rate_limits"]["five_hour"] = {"used_percentage": current, "resets_at": self.now + 9000}
        if answered is not None:
            data["prompt_cache"] = {"ttl": ttl, "expires_at": self.now - answered + {"1h": 3600, "5m": 300}[ttl]}
        p = subprocess.run(["sh", STATUSLINE], input=json.dumps(data), env=self.env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertIn("ctx 12%", p.stdout)

    def shown(self):
        head, _, weekly = self.usage()
        return re.search("Claude（(.*?)）", head).group(1), int(re.search(r"(\d+)%", weekly).group(1))

    def test_idle_sessions_do_not_bring_back_old_values(self):
        """止まっているセッションが、古い値を後から書く順。"""
        day = 86400
        self.line("first", 90, 14, answered=300)
        for session, weekly, answered in (("idle1", 28, 5 * day), ("idle2", 65, day), ("idle3", 64, day + 9000)):
            self.line(session, weekly, answered=answered)
            self.assertEqual(self.shown(), ("5分前", 90))
        self.line("second", 91, 15, answered=240)
        self.assertEqual(self.shown(), ("4分前", 91))
        self.line("third", 2, 12, answered=120)
        self.assertEqual(self.shown(), ("2分前", 2))
        self.line("second", 91, answered=240)
        self.line("first", 90, answered=300)
        self.assertEqual(self.shown(), ("2分前", 2))

    def test_same_value_from_new_answer_is_newer(self):
        self.line("a", 2, answered=600)
        self.line("a", 2, answered=600)
        self.assertEqual(self.shown(), ("10分前", 2))
        self.line("a", 2, answered=120, ttl="5m")
        self.assertEqual(self.shown(), ("2分前", 2))

    def test_value_fetched_at_start_is_new_but_not_certain(self):
        self.line("old", 92, answered=600)
        self.line("fresh")
        self.line("fresh", 2, 14)
        self.assertEqual(self.shown(), ("約1分以内", 2))

    def test_resumed_session(self):
        self.line("a", 92, answered=7200)
        self.line("b", 50, answered=600)
        self.line("a")
        self.assertEqual(self.shown(), ("10分前", 50))
        self.line("a", 92, 14)
        self.assertEqual(self.shown(), ("約1分以内", 92))

    def test_idle_rerun_does_not_move_uncertain_time(self):
        self.line("a")
        self.line("a", 40, 14)
        path = self.dir + "/cos/usage/a.json"
        with open(path) as f:
            data = json.load(f)
        with open(path, "w") as f:
            json.dump(dict(data, at=data["at"] - 3600), f)
        self.line("a", 40)
        self.assertEqual(self.shown(), ("約1時間前", 40))

    def test_change_without_answer_counts_as_received_now(self):
        self.line("a", 40, 14, answered=600)
        self.line("a", 41, 15, answered=600)
        self.assertEqual(self.shown(), ("約1分以内", 41))

    def test_unknown_time_loses_to_known_and_old_format_is_replaced(self):
        self.claude("a", None, five_hour=None, seven_day=(92, 86400))
        self.line("idle", 64)
        self.assertEqual(self.shown()[0], "時刻不明")
        self.line("b", 2, answered=7200)
        self.assertEqual(self.shown(), ("2時間前", 2))
        self.line("a", 92, answered=9000)
        self.assertEqual(self.shown(), ("2時間前", 2))

    def test_display_survives_bad_input_and_unwritable_folder(self):
        self.line("a", rate_limits="x", prompt_cache="y")
        self.line("a", prompt_cache={"ttl": "9h", "expires_at": "z"})
        self.env["COS_HOME"] = "/dev/null"
        self.line("a", 2, answered=60)


# Ui のテストは Ui と Dopa で流す。
for name in [n for n in dir(Ui) if n.startswith("test_")]:
    setattr(Statusline, name, None)


class Dopa(Ui):
    """派手な見た目でも、出す情報、読み取りだけ、幅は同じ。"""

    def once(self, columns=100, code=0, args=("--dopa",)):
        text = super().once(columns, code, args)
        if code == 0:
            self.assertIn("SCORE", text)
        return text.replace("キミの番: ", "あなた: ")

    def open(self, *args, **kw):
        return super().open("--dopa", *args, **kw)

    def test_usage_bar_grows_with_width_but_stays_three_lines(self):
        self.prs(pr(1), pr(2))
        self.claude("a", five_hour=(50, 3600), seven_day=(90, 86400))
        _, current, weekly = self.usage(140)
        self.assertRegex(current, r"^current +█{15}░{15} +50%")
        self.assertRegex(weekly, r"^weekly +█{27}░{3} +90%")

    def test_toggle(self):
        self.prs(pr(1), pr(2))
        _, fd = Ui.open.__get__(self)()
        self.until(fd, lambda t: "CI 成功 2/2" in t)
        os.write(fd, b"d")
        page = self.until(fd, lambda t: "SCORE" in t and "CI 成功 2/2" in t)
        self.assertIn("q 終了 · r 更新", page)
        self.assertNotIn("ふつう", page)
        os.write(fd, b"d")
        page = self.until(fd, lambda t: "SCORE" not in t and "依頼の一覧" in t)
        self.assertNotIn("ドパガキ", page)

    def test_colors_move_without_changes(self):
        self.prs(pr(1), pr(2))
        _, fd = self.open()
        self.until(fd, lambda t: "CI 成功" in t)
        self.out = ""
        self.until(fd, lambda t: self.out.count("\x1b[H") >= 4)

    def test_cheers_only_for_new_events(self):
        self.prs(pr(1, state="MERGED"), pr(2))
        _, fd = self.open("--interval", "0.2", "--github", "0.2")
        page = self.until(fd, lambda t: "SCORE 100" in t)
        self.assertIn("コンボ 0", page)
        self.prs(pr(1, state="MERGED"), pr(2, state="MERGED"))
        self.until(fd, lambda t: "#2 マージ" in t and "コンボ 1" in t and "SCORE 200" in t)
        self.run_("set", "job", "state=waiting", "needs=you: 見て")
        self.until(fd, lambda t: "job がキミを呼んでる" in t)
        self.run_("set", "job", "state=closed")
        self.until(fd, lambda t: "job クリア" in t)


class Wait(Case):
    FAST = ("--interval", "0.05", "--grace", "0.2", "--stall", "0.6", "--timeout", "1.5")

    def test_wakes_on_review(self):
        self.run_("set", "job", "state=review", "result=ok", pane="p1")
        self.assertEqual(self.run_("wait", "job", *self.FAST)["wake"], "review")

    def test_wakes_on_stall_and_missing(self):
        self.agents({"p1": "idle"})
        self.assertEqual(self.run_("wait", "job", *self.FAST, code=2)["wake"], "stalled")
        self.run_("set", "job", "state=waiting", "needs=ci: 1")
        self.assertEqual(self.run_("wait", "job", *self.FAST, code=2)["wake"], "stalled")
        self.agents({})
        self.assertEqual(self.run_("wait", "job", *self.FAST, code=2)["wake"], "agent-missing")

    def test_does_not_wake_while_waiting_for_user(self):
        self.agents({"p1": "idle"})
        self.run_("set", "job", "state=waiting", "needs=you: x")
        self.assertEqual(self.run_("wait", "job", *self.FAST, code=3)["wake"], "timeout")

    def test_dialog_notifies_once(self):
        self.agents({"p1": "blocked"})
        self.run_("wait", "job", *self.FAST, code=3)
        with open(self.dir + "/notify") as f:
            self.assertEqual(len(f.readlines()), 1)


class Next(Case):
    def setUp(self):
        super().setUp()
        self.herdr = FakeHerdr(self.dir + "/h.sock", ("p1", "p2", "p3"))
        self.addCleanup(self.herdr.server.close)
        self.env["HERDR_SOCKET_PATH"] = self.dir + "/h.sock"

    def focus(self, here=None, **status):
        agents = [{"pane_id": k, "agent_status": v, "focused": k == here} for k, v in status.items()]
        with open(self.dir + "/agents.json", "w") as f:
            json.dump({"result": {"agents": agents}}, f)
        self.run_("next")

    def test_blocked_first_then_cycles_through_you(self):
        self.run_("set", "job", "state=review", "needs=you: 見て")
        self.run_("new", "gone", "repo=o/r", "pane=p9", "state=review", "needs=you: 見て")
        now = {"p1": "idle", "p2": "blocked", "p3": "working"}
        for here in ("p3", "p2", "p1"):
            self.focus(here, **now)
        self.assertEqual([p for _, p in self.herdr.asked], ["p2", "p1", "p2"])

    def test_nothing_waiting_says_so(self):
        self.focus("p1", p1="working")
        self.assertEqual(self.herdr.asked, [])
        with open(self.dir + "/notify") as f:
            self.assertIn("対応待ちの pane はありません", f.read())


if __name__ == "__main__":
    unittest.main()

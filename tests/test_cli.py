import contextlib
import io
import json
import os
from pathlib import Path

from desk import cli, lint, measure, transcripts
from tests.helpers import HomeCase, git_checkout

ROOT = Path(__file__).resolve().parent.parent


def run_cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


class TemplateTest(HomeCase):
    def test_template_lints_clean(self):
        self.assertEqual(lint.run(ROOT / "desk/template"), [])

    def test_init_copies_template_and_prints_imports(self):
        target = self.tmp / "newdesk"
        code, out = run_cli("init", str(target))
        self.assertEqual(code, 0)
        self.assertTrue((target / "process/git.md").exists())
        self.assertIn(f"@{target / 'desk.md'}", out)
        code, out = run_cli("init", str(target))        # not empty: nothing overwritten
        self.assertIn("не пуст", out)

    def test_init_hooks_block_matches_plugin(self):
        code, out = run_cli("init", "--hooks")
        block = json.loads(out)["hooks"]
        plugin = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
        self.assertEqual(set(block), set(plugin))
        for ev in plugin:
            self.assertEqual([h.get("matcher") for h in block[ev]], [h.get("matcher") for h in plugin[ev]])
            self.assertEqual(len(block[ev][0]["hooks"]), len(plugin[ev][0]["hooks"]))

    def test_why_on_template(self):
        os.environ["DESK_HOME"] = str(ROOT / "desk/template")
        code, out = run_cli("why", 'git commit -m "Fixed stuff."', "--cwd", str(self.tmp))
        self.assertIn("process/git.md [action] ← git commit", out)
        self.assertIn("deny commit-format", out)
        self.assertIn("Итог хука (первый вызов в сессии): deny", out)
        code, out = run_cli("why", "git push --force origin main", "--cwd", str(self.tmp))
        self.assertIn("deny no-force-push", out)
        code, out = run_cli("why", "ls", "--cwd", str(self.tmp))
        self.assertIn("Ни одно правило не сработало", out)
        self.assertIn("Итог хука (первый вызов в сессии): ничего", out)

    def test_why_repo_rule_and_ask(self):
        os.environ["DESK_HOME"] = str(ROOT / "desk/template")
        api = git_checkout(self.tmp / "shop-api", "git@git.example.com:acme/shop-api.git")
        code, out = run_cli("why", "billing/pay.py", "--tool", "Edit", "--content", "x", "--cwd", str(api))
        self.assertIn("Место: example", out)
        self.assertIn("ask  paid-billing", out)
        self.assertIn("Итог хука (первый вызов в сессии): ask", out)


class CliArgsTest(HomeCase):
    files = {"process/git.md": (ROOT / "desk/template/process/git.md").read_text()}

    def test_missing_home_is_an_error_and_home_works_after_the_command(self):
        import contextlib as cl
        err = io.StringIO()
        with cl.redirect_stderr(err):
            self.assertEqual(run_cli("lint", "--home", str(self.tmp / "none"))[0], 2)
        self.assertIn("DESK_HOME не найден", err.getvalue())
        self.assertEqual(run_cli("lint", "--home", str(self.home)), (0, "lint: чисто\n"))
        self.assertEqual(run_cli("--home", str(self.home), "lint")[0], 0)

    def test_why_needs_a_call_and_exit_code_tells_the_verdict(self):
        import contextlib as cl
        with cl.redirect_stderr(io.StringIO()):
            self.assertEqual(run_cli("why", "--home", str(self.home))[0], 2)
        self.assertEqual(run_cli("why", "--home", str(self.home), "--exit-code", "git commit -m 'Fixed stuff.'")[0], 2)
        self.assertEqual(run_cli("why", "--home", str(self.home), "--exit-code", "ls")[0], 0)


class WorktreeImportsTest(HomeCase):
    """The entry @-imports the main copy; lint of a worktree of DESK_HOME checks its own files."""
    files = {"desk.md": "---\ntier: import\n---\n# D\n"}

    def test_imports_resolve_into_the_worktree(self):
        import subprocess
        run = lambda *a: subprocess.run(["git", "-C", str(self.home), *a], check=True, capture_output=True)
        (self.home / "entry.md").write_text(f"@{self.home / 'desk.md'}\n")
        (self.home / "desk.yml").write_text(f"entry: '{self.home / 'entry.md'}'\n")
        run("init", "-q")
        run("add", "-A")
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "chore(no-ref): seed")
        tree = self.tmp / "tree"
        run("worktree", "add", "-q", str(tree))
        self.assertEqual([c for _, _, c, _ in lint.run(tree) if c == "imports"], [])
        self.assertEqual([c for _, _, c, _ in lint.run(self.home) if c == "imports"], [])


class EnabledAndDoctorTest(HomeCase):
    files = {"process/git.md": (ROOT / "desk/template/process/git.md").read_text()}

    def test_disabled_rule_neither_fires_nor_guards(self):
        args = ("why", "--home", str(self.home), "--exit-code", "git commit -m 'Fixed stuff.'")
        self.assertEqual(run_cli(*args)[0], 2)
        rule = self.home / "process/git.md"
        rule.write_text(rule.read_text().replace("tier: action", "tier: action\nenabled: false", 1))
        self.assertEqual(run_cli(*args)[0], 0)
        self.assertEqual(lint.run(self.home), [])          # still linted

    def test_hooks_wired_reads_settings_and_plugins(self):
        settings = self.tmp / "settings.json"
        settings.write_text(json.dumps(cli.hooks_block()))
        self.assertEqual(cli.hooks_wired(settings, self.tmp / "none.json"),
                         ["settings.json: PostToolUse, PreToolUse, SessionEnd, SessionStart, UserPromptSubmit"])
        plugins = self.tmp / "plugins.json"
        plugins.write_text(json.dumps({"plugins": {"desk@local": [{}]}}))
        self.assertEqual(cli.hooks_wired(self.tmp / "none.json", plugins), ["плагин desk"])
        self.assertEqual(cli.hooks_wired(self.tmp / "none.json", self.tmp / "none.json"), [])


class PortTest(HomeCase):
    files = {"desk.md": "---\ntier: import\n---\n# Entry\nbe brief\n",
             "process/sql.md": "---\ntier: action\nwhen:\n  - paths: ['**/*.sql']\n---\nuse migrations\n",
             "process/git.md": "---\ntier: action\nwhen:\n  - git: write\n---\ngit\n"}

    def test_import_splits_sections_without_overwriting(self):
        src = self.tmp / "CLAUDE.md"
        src.write_text("# Project\nintro\n\n## Code style\nuse tabs\n```\n## not a heading\n```\n\n## Tests\nrun make test\n")
        code, out = run_cli("import", "--home", str(self.home), str(src))
        self.assertEqual(code, 0)
        names = sorted(p.name for p in (self.home / "process").glob("*.md"))
        self.assertIn("code-style.md", names)
        self.assertIn("tests.md", names)
        self.assertIn("claude.md", names)                      # the intro
        self.assertIn("## not a heading", (self.home / "process/code-style.md").read_text())
        run_cli("import", "--home", str(self.home), str(src))
        self.assertTrue((self.home / "process/tests-2.md").exists())

    def test_export_agents_md_and_claude_rules(self):
        out = self.tmp / "proj"
        self.assertEqual(run_cli("export", "--home", str(self.home), "agents-md", "--out", str(out))[0], 0)
        self.assertIn("be brief", (out / "AGENTS.md").read_text())
        run_cli("export", "--home", str(self.home), "claude-rules", "--out", str(out))
        rules = sorted(p.name for p in (out / ".claude/rules").glob("*.md"))
        self.assertEqual(rules, ["sql.md"])                    # git.md has a git trigger: no native form
        self.assertIn('paths: ["**/*.sql"]', (out / ".claude/rules/sql.md").read_text())


class SessionBudgetTest(HomeCase):
    files = {"process/loop.md": "---\ntier: session\n---\n" + "## a\n" + "x" * 13000 + "\n",
             "process/small.md": "---\ntier: session\n---\nshort\n"}

    def test_session_rule_over_a_portion_is_reported(self):
        got = [(rel, c) for rel, _, c, _ in lint.run(self.home) if c == "budget"]
        self.assertEqual(got, [("process/loop.md", "budget")])


class LintTest(HomeCase):
    files = {
        "desk.md": "---\ntier: import\n---\n# D\n[ok](process/a.md#раздел-один) [bad](nope.md) [x](process/a.md#нет)"
                   " [dash](process/a.md#время-в-api-utc)\n",
        "process/a.md": "---\ntier: action\nwhen:\n  - comand: x\n---\n## Раздел один\n### Время в API — UTC\n",
        "process/b.md": "---\ntier: action\n---\n",
        "process/c.md": "---\nguard:\n  - deny: x\n    why: y\nwhen:\n  - tool: Bash\n---\n",
        "process/d.md": "---\ntier: action\nwhen:\n  - command: '('\nguard:\n  - deny: x\n---\n",
        "process/e.md": "---\ntier: sometimes\n---\n",
        "process/f.md": "---\ntier: [x\n---\n",
        "process/big.md": "---\ntier: action\nwhen:\n  - tool: Bash\n---\n" + "x" * 13000,
        "workspaces/a/workspace.md": "---\nmatch: {default: true, host: x}\n---\n",
        "workspaces/b/workspace.md": "---\nmatch: {default: true}\n---\n",
        "workspaces/b/workspace-words.txt": "Roadrunner\n",
        "process/leak.md": "---\ntier: session\n---\nship it to roadrunner\n",
    }

    def test_problems(self):
        got = {(rel, check) for rel, _, check, _ in lint.run(self.home)}
        expected = {
            ("desk.md", "links"),                 # nope.md and the missing anchor
            ("process/a.md", "when"),             # unknown key
            ("process/b.md", "when"),             # action without when
            ("process/c.md", "when"),             # guards alone with when
            ("process/d.md", "when"),             # bad regex
            ("process/d.md", "guard"),            # no why
            ("process/e.md", "frontmatter"),
            ("process/f.md", "frontmatter"),
            ("process/big.md", "budget"),
            ("workspaces/a/workspace.md", "workspaces"),
            ("workspaces", "workspaces"),             # two defaults
            ("process/leak.md", "place-words"),
        }
        self.assertEqual(got, expected)
        links = [m for rel, _, c, m in lint.run(self.home) if c == "links"]
        self.assertEqual(len(links), 2)

    def test_imports_against_entry(self):
        entry = self.tmp / "CLAUDE.md"
        entry.write_text(f"@{self.home / 'process/c.md'}\n")
        os.environ["DESK_ENTRY"] = str(entry)
        try:
            got = {(rel, m.split(" ")[0]) for rel, _, c, m in lint.run(self.home) if c == "imports"}
        finally:
            del os.environ["DESK_ENTRY"]
        self.assertEqual(got, {("desk.md", "import"), ("process/c.md", "@-imported")})


class StructureLintTest(HomeCase):
    files = {
        "desk.yml": "require_tier: ['process/*.md']\ninterfaces:\n  local: run it locally\n  place: hub\n",
        "process/a.md": "# no tier\n",
        "process/local.md": "---\ntier: action\n---\n# l\n",
        "workspaces/acme/workspace.md": "---\nmatch: {default: true}\n---\n[l](projects/shop/local.md) [x](projects/shop/notes.md)\n",
        "workspaces/acme/projects/shop/local.md": "---\ntier: session\n---\n# l\n",
        "workspaces/acme/projects/shop/notes.md": "# n\n",
        "workspaces/acme/stray.md": "# s\n",
        "workspaces/acme/threads/t.md": "---\nstatus: closed\nclosed: 2026-11-01\n---\n**Закрыта 2026-11-01.**\n",
    }

    def test_hub_tier_interfaces(self):
        got = {(rel, check, msg.split(":")[0]) for rel, _, check, msg in lint.run(self.home)
               if check in ("hub", "tier", "interfaces")}
        self.assertEqual(got, {
            ("workspaces/acme/workspace.md", "hub", "файл места не назван в хабе"),     # stray.md
            ("process/a.md", "tier", "нет tier"),
            ("workspaces/acme/projects/shop/notes.md", "interfaces", "имя 'notes' не из словаря интерфейсов desk.yml"),
            ("process/local.md", "interfaces",
             "интерфейс 'local' приезжает разными ярусами — process/local.md"),
        })


class ExtrasOffTest(HomeCase):
    """Without the desk.yml keys the extras say nothing and touch nothing."""
    files = {"threads/x.md": "---\nstatus: open\n---\n# no now.md, no «Дальше»\n"}

    def test_threads_lint_and_header_off_by_default(self):
        from desk import header as hdr
        self.assertFalse([c for _, _, c, _ in lint.run(self.home) if c in ("threads", "freshness")])
        self.assertFalse(hdr.enabled(self.home))


class ThreadsLintTest(HomeCase):
    files = {
        "desk.yml": "threads: {next: Дальше, closed: Закрыта}\n",
        "now.md": "# Нити\n\n## Ok\n→ [ok.md](threads/ok.md)\n\n## Done\n→ [done.md](threads/done.md)\n",
        "threads/ok.md": "---\nstatus: open\n---\n# Ok\n\n## Дальше\nx\n",
        "threads/lost.md": "---\nstatus: open\n---\n# Lost\n",
        "threads/done.md": "---\nstatus: closed\nclosed: 2026-11-01\n---\n# Done\n\n**Закрыта 2026-11-01.** x\n",
        "workspaces/acme/now.md": "# Нити места\n\n## Big\n" + "x" * 5000 + "\n→ [a.md](threads/a.md)\n",
        "workspaces/acme/threads/a.md": "---\nstatus: open\n---\n# A\n\n## Дальше\ny\n",
    }

    def test_threads_and_freshness(self):
        got = {(rel, check, msg.split(" ")[0]) for rel, _, check, msg in lint.run(self.home)
               if check in ("threads", "freshness")}
        self.assertEqual(got, {
            ("threads/lost.md", "threads", "открытая"),       # not in now.md, no «Дальше»
            ("threads/lost.md", "threads", "у"),
            ("now.md", "threads", "закрытая"),               # a closed thread still listed
            ("workspaces/acme/now.md", "freshness", "workspaces/acme/now.md"),   # over 4 KB
        })
        from desk import threads
        self.assertEqual([p.name for p in threads.open_threads(self.home)], ["lost.md", "ok.md", "a.md"])


class ThreadsWordsTest(HomeCase):
    """English words by default; a desk names its own in `threads: {next, closed}`."""
    files = {
        "now.md": "# Threads\n\n## Ok\n→ [ok.md](threads/ok.md)\n",
        "threads/ok.md": "---\nstatus: open\n---\n# Ok\n\n## Дальше\nx\n",
        "threads/done.md": "---\nstatus: closed\nclosed: 2026-11-01\n---\n# Done\n\n**Закрыта 2026-11-01.** x\n",
    }

    def problems(self, cfg):
        (self.home / "desk.yml").write_text(cfg, encoding="utf-8")
        return {(rel, check, msg) for rel, _, check, msg in lint.run(self.home)
                if check in ("threads", "config")}

    def test_default_words_are_english(self):
        self.assertEqual(self.problems("threads: true\n"), {
            ("threads/ok.md", "threads", "у открытой нити нет раздела «## Next» (следующего действия)"),
            ("threads/done.md", "threads", "закрытая нить без строки «**Closed <дата>.**»"),
        })

    def test_own_words(self):
        self.assertEqual(self.problems("threads: {next: Дальше, closed: Закрыта}\n"), set())

    def test_heading_must_be_a_section(self):
        (self.home / "threads/ok.md").write_text("---\nstatus: open\n---\n# Ok\n\n### Дальше и ещё\n",
                                                 encoding="utf-8")
        self.assertEqual({m for _, c, m in self.problems("threads: {next: Дальше, closed: Закрыта}\n")},
                         {"у открытой нити нет раздела «## Дальше» (следующего действия)"})

    def test_bad_config(self):
        self.assertIn("config", {c for _, c, _ in self.problems("threads: {next: Дальше, done: x}\n")})
        self.assertNotIn("config", {c for _, c, _ in self.problems("threads: false\n")})


class TemplateThreadsTest(HomeCase):
    """The default desk delivers its thread index at session start."""

    def test_now_md_is_a_session_rule(self):
        from desk import frontmatter
        tpl = ROOT / "desk" / "template"
        self.assertEqual(frontmatter.read(tpl / "now.md")[0].get("tier"), "session")
        self.assertIn("## Next", (tpl / "process" / "threads.md").read_text(encoding="utf-8"))


def rec(type_, **kw):
    return json.dumps({"type": type_, **kw})


class MeasureTest(HomeCase):
    files = {
        "process/git.md": (ROOT / "desk/template/process/git.md").read_text(),
        "process/threads.md": (ROOT / "desk/template/process/threads.md").read_text(),
        "workspaces/acme/workspace.md": "---\nmatch: {default: true}\n---\n",
        "workspaces/acme/workspace-words.txt": "Roadrunner\n",
    }

    def transcript(self, name, lines):
        d = self.tmp / "projects" / "-w"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.jsonl").write_text("\n".join(lines) + "\n")

    def tool(self, tid, name, inp, cwd="/w"):
        return rec("assistant", cwd=cwd, timestamp="2026-11-10T10:00:00Z",
                   message={"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]})

    def hook(self, text):
        return rec("attachment", attachment={"type": "hook_additional_context", "hookEvent": "PreToolUse",
                                             "content": [text], "toolUseID": "x"})

    def setUp(self):
        super().setUp()
        self.transcript("s1", [
            self.tool("t1", "Bash", {"command": "git commit -m 'fix(no-ref): add cart'"}),
            self.hook("[desk] Сработало: …\n--- process/git.md ---\nbody"),
            self.tool("t2", "Bash", {"command": "git commit -m 'Fixed stuff.'"}),
            self.tool("t3", "Write", {"file_path": str(self.home / "now.md"), "content": "x"}),
            self.tool("t4", "Write", {"file_path": str(self.home / "process/new.md"), "content": "to Roadrunner"}),
        ])
        self.transcript("s2", [
            rec("user", cwd="/w", timestamp="2026-11-11T10:00:00Z", message={"content": "сделай коммит"}),
            self.tool("t1", "Bash", {"command": "ls"}),
        ])

    def records(self):
        return measure.load_records(self.tmp / "projects", days=None)

    def test_iter_session(self):
        r = transcripts.iter_session(self.tmp / "projects/-w/s1.jsonl")
        self.assertEqual([e["kind"] for e in r["events"]],
                         ["tool_use", "attachment", "tool_use", "tool_use", "tool_use"])
        self.assertEqual(r["cwd"], "/w")
        self.assertEqual({e["cwd"] for e in r["events"] if e["kind"] == "tool_use"}, {"/w"})

    def test_reach(self):
        from desk import home
        got = measure.reach(home.load_rules(self.home), self.records(), self.home)
        self.assertEqual(got["process/git.md"], (2, 1))       # s2: the prompt fired, nothing delivered
        self.assertEqual(got["process/threads.md"], (1, 0))

    def test_compliance(self):
        from desk import home
        got = measure.compliance(home.load_rules(self.home), self.records(), self.home)
        self.assertEqual(got["commit-no-attribution"][1:3], (2, 2))     # no attribution in either commit
        self.assertEqual(got["commit-format"][1:3], (1, 2))     # one bad subject
        self.assertEqual(got["place-words"][1:3], (1, 2))     # now.md clean, new.md leaks


class TriggerReachTest(MeasureTest):
    files = {**MeasureTest.files,
             "desk.yml": "triggers:\n  commit:\n    - git: write\n  deploy:\n    - command: '\\bkubectl\\b'\n",
             "process/c.md": "---\ntier: action\nwhen: [commit]\n---\nc body\n",
             "workspaces/other/workspace.md": "---\nmatch: {remote: other.example.com}\n---\n",
             "workspaces/other/o.md": "---\ntier: action\nwhen: [commit]\n---\no body\n"}
    test_iter_session = test_reach = test_compliance = None    # MeasureTest's own, run there

    def test_trigger_reach(self):
        from desk import home
        self.transcript("s3", [
            self.tool("t1", "Bash", {"command": "git commit -m 'fix(no-ref): x'"}),
            self.hook("[desk] Сработало: …\n--- process/c.md ---\nc body"),
        ])
        self.transcript("s4", [     # a rule of another place reached the model: not this session's
            self.tool("t1", "Bash", {"command": "git commit -m 'fix(no-ref): y'"}),
            self.hook("[desk] Сработало: …\n--- workspaces/other/o.md ---\no body"),
        ])
        got = measure.trigger_reach(home.load_rules(self.home), self.records(), self.home)
        self.assertEqual(got, {"commit": (3, 1)})     # s1 without c.md, s3 delivered it, s4 out of scope


class RuleStartTest(MeasureTest):
    """A session before a rule existed is not held against it: s1 (11-10) predates
    every start below, s2 (11-11, the prompt «сделай коммит») does not."""
    files = {**MeasureTest.files,
             "desk.yml": "triggers:\n  commit:\n    - git: write\n    - prompt: 'коммит'\n",
             "process/c.md": "---\ntier: action\nwhen: [commit]\n---\nc body\n"}
    test_iter_session = test_reach = test_compliance = None

    def got(self):
        from desk import home
        rules = home.load_rules(self.home)
        return (measure.reach(rules, self.records(), self.home),
                measure.trigger_reach(rules, self.records(), self.home))

    def test_without_a_start_every_session_counts(self):
        reach, trig = self.got()
        self.assertEqual(reach["process/c.md"], (2, 0))
        self.assertEqual(trig["commit"], (2, 0))

    def test_rule_since(self):
        self.write({"process/c.md": "---\ntier: action\nwhen: [commit]\nsince: 2026-11-11\n---\nc body\n"})
        reach, trig = self.got()
        self.assertEqual(reach["process/c.md"], (1, 0))
        self.assertEqual(reach["process/git.md"], (2, 1))      # other rules keep their sessions
        self.assertEqual(trig["commit"], (1, 0))

    def test_file_added_to_git(self):
        import subprocess
        from desk import home
        git_checkout(self.home)
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        for path, when in (("process/git.md", "2026-11-01T00:00:00Z"), ("process/c.md", "2026-11-10T12:00:00Z")):
            subprocess.run(["git", "-C", str(self.home), "add", path], check=True)
            subprocess.run(["git", "-C", str(self.home), "commit", "-qm", "x"], check=True,
                           env={**env, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when})
        starts = measure.rule_starts(home.load_rules(self.home), self.home)
        self.assertEqual(starts["process/c.md"], "2026-11-10T12:00:00Z")
        reach, _ = self.got()
        self.assertEqual(reach["process/c.md"], (1, 0))        # s1 at 10:00 came before the commit
        self.assertEqual(reach["process/git.md"], (2, 1))

    def test_measure_since_cuts_everything(self):
        from desk import home
        self.write({"desk.yml": "triggers:\n  commit:\n    - git: write\n    - prompt: 'коммит'\n"
                                "measure:\n  since: 2026-11-11\n"})
        reach, trig = self.got()
        self.assertEqual(reach["process/git.md"], (1, 0))
        self.assertEqual(trig["commit"], (1, 0))
        got = measure.compliance(home.load_rules(self.home), self.records(), self.home)
        self.assertEqual(got["commit-format"][1:3], (0, 0))     # both commits are in s1
        self.assertIn("Сессий: 1 (окно None дн, замер с 2026-11-11)",
                      measure.report(self.home, self.tmp / "projects", None))     # s1 is not counted
        self.assertEqual(len(measure.measured(self.records(), self.home)), 1)
        self.assertEqual(lint.run(self.home), [])
        self.write({"desk.yml": "measure: 2026-11-11\n"})
        self.assertIn("`measure` is a mapping with `since: YYYY-MM-DD`",
                      [m for _, _, _, m in lint.run(self.home)])


class RepeatsTest(HomeCase):
    """An extra delivery is the same label from another hook event in one stretch."""
    files = {"process/git.md": "---\ntier: action\n---\n" + "x" * 100,
             "process/tests.md": "---\ntier: action\n---\nt\n",
             "process/loop.md": "---\ntier: session\n---\nl\n"}

    @staticmethod
    def att(delivery, *labels):
        text = "[desk] x\n" + "\n".join(f"--- {lab} ---\nbody" for lab in labels)
        return {"kind": "attachment", "text": text, "delivery": delivery}

    def test_phantoms_are_not_copies_real_repeat_is(self):
        git = ("PreToolUse", "t1")
        events = [
            self.att("SessionStart", "process/loop.md (часть 1 из 2)"),
            self.att("SessionStart", "process/loop.md (часть 1 из 2)", "process/loop.md (часть 2 из 2)"),
            self.att(git, "process/git.md"),
            self.att(git, "process/git.md"),          # the same call, a second record
            {"kind": "compact"},
            self.att("SessionStart", "process/loop.md (часть 1 из 2)"),   # needed again after compaction
            self.att(("PreToolUse", "t2"), "process/git.md"),
            self.att(("PreToolUse", "t3"), "process/git.md"),           # a real repeat
        ]
        out = measure.repeats([{"events": events, "cwd": str(self.home)}], self.home)
        self.assertEqual([(d["path"], d["copies"], d["extra_bytes"]) for d in out],
                         [("process/git.md", 1, (self.home / "process/git.md").stat().st_size)])

    def test_read_is_output_not_mention(self):
        events = [{"kind": "tool_use", "name": "Bash", "input": {"command": "git add process/tests.md"},
                   "cwd": str(self.home)},
                  self.att(("PreToolUse", "t1"), "process/tests.md")]
        rec = {"events": events, "cwd": str(self.home)}
        self.assertEqual(measure.repeats([rec], self.home), [])
        events[0]["input"]["command"] = "cat process/tests.md"
        self.assertEqual(measure.repeats([rec], self.home)[0]["after_read"], 1)


class EntryScriptsTest(HomeCase):
    """bin/desk-hook and bin/desk run as the plugin runs them: a fresh process."""

    def test_hook_script_end_to_end(self):
        import subprocess
        import sys
        env = {**os.environ, "DESK_HOME": str(ROOT / "desk/template")}
        data = {"hook_event_name": "PreToolUse", "session_id": "e2e", "cwd": str(self.tmp),
                "tool_name": "Bash", "tool_input": {"command": "git commit -m 'Fixed stuff.'"}}
        p = subprocess.run([sys.executable, str(ROOT / "bin/desk-hook")], input=json.dumps(data),
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        p = subprocess.run([sys.executable, str(ROOT / "bin/desk"), "lint"], capture_output=True,
                           text=True, env=env, timeout=30)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "lint: чисто"))

    def test_hook_never_breaks_on_garbage(self):
        import subprocess
        import sys
        for stdin in ("not json", json.dumps({"hook_event_name": "PreToolUse", "tool_input": "x"})):
            p = subprocess.run([sys.executable, str(ROOT / "bin/desk-hook")], input=stdin,
                               capture_output=True, text=True, timeout=30,
                               env={**os.environ, "DESK_HOME": str(self.tmp / "missing")})
            self.assertEqual(p.returncode, 0, p.stderr)

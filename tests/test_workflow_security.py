"""Plain workflows must not put untrusted values into run: scripts, and may only use first-party actions.

Generated gh-aw *.lock.yml files are excluded (they are produced by the compiler)."""
import re
import unittest
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"
UNTRUSTED = re.compile(r"\$\{\{[^}]*\b(?:github\.event\.|github\.head_ref|inputs\.)[^}]*\}\}")
RUN = re.compile(r"^(\s*)(?:-\s+)?run:\s*(.*)$")
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*([^\s#]+)")


def problems(name, text):
    out, run_indent = [], -1
    for no, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        indent = len(line) - len(line.lstrip())
        if run_indent >= 0 and line.strip() and indent <= run_indent:
            run_indent = -1
        m = RUN.match(line)
        if m:
            run_indent = len(m.group(1)) + (2 if line.lstrip().startswith("- ") else 0)
            if UNTRUSTED.search(m.group(2)):
                out.append(f"{name}:{no} puts an untrusted value into a run: line; pass it through env:")
            continue
        if run_indent >= 0 and UNTRUSTED.search(line):
            out.append(f"{name}:{no} puts an untrusted value into a run: script; pass it through env:")
        u = USES.match(line)
        if u and not u.group(1).startswith("./") and not re.match(r"(actions|github)/", u.group(1)):
            out.append(f"{name}:{no} uses a third-party action ({u.group(1)})")
    return out


class WorkflowSecurityTest(unittest.TestCase):
    def test_watchdog_alerts_immediately_on_a_failed_publishing_run(self):
        # the scheduled watchdog runs every 6 h and is often hours late; a failed pages / digest run must raise an issue when it ends
        text = (DIR / "watchdog.yml").read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertIn("workflow_run:", text)
        self.assertIn("types: [completed]", text)
        self.assertIn("fast-alert:", text)
        self.assertRegex(text, r"workflows: \[\"pages\", \"radar\", \"AI Trend Radar")
        # workflow_run matches the workflows by their `name:`; a rename would silently disable the alert
        for wf, nm in (("pages.yml", "pages"), ("radar.yml", "radar"), ("digest.lock.yml", "AI Trend Radar — weekly brief drafting")):
            self.assertRegex((DIR / wf).read_text(encoding="utf-8"), r"(?m)^name:\s*[\"\x27]?" + re.escape(nm) + r"[\"\x27]?\s*$")
        # the scheduled job must not run for workflow_run events (it would retry/re-dispatch on every completion)
        guard = text[text.index("  guard:"):]
        self.assertIn("github.event_name != ", guard[:200])

    def test_watchdog_checks_weekly_report_freshness(self):
        # regression: the daily radar run succeeds without the weekly step, so a stuck weekly report passed every radar check for days
        text = (DIR / "watchdog.yml").read_text(encoding="utf-8")
        self.assertIn("Weekly report freshness", text)
        self.assertIn("analyze.report_due", text)
        # the field the check reads must still be written by the report build, or the check silently skips
        self.assertIn("last_successful_report_at", (DIR.parent.parent / "analyze" / "report.py").read_text(encoding="utf-8"))

    def test_every_workflow_is_valid_yaml(self):
        # regression: a ": " inside an unquoted step name broke radar.yml and no test noticed
        import yaml
        for f in sorted(DIR.glob("*.yml")):
            doc = yaml.safe_load(f.read_text(encoding="utf-8"))
            self.assertIn("jobs", doc, f.name)

    def test_radar_weekly_step_does_not_depend_on_which_cron_fired(self):
        # regression: gating on github.event.schedule skipped the mid-week report whenever GitHub dropped or badly delayed that cron
        text = (DIR / "radar.yml").read_text(encoding="utf-8")
        self.assertNotIn("github.event.schedule", text)
        self.assertIn("analyze.report_due", text)
        self.assertEqual(text.count("steps.due.outputs.due == '1'"), 2, "report step and digest start must share the due rule")

    def test_generated_prs_are_selected_by_label_not_by_branch_name(self):
        # digest branches have been named digest/<week>-... and digest-<week>-...; a head: prefix search missed one form and PRs sat unnoticed
        for f in sorted(DIR.glob("*.yml")):
            if f.name.endswith(".lock.yml"):
                continue
            self.assertNotRegex(f.read_text(encoding="utf-8"), r"head:digest", f.name)
        watchdog = (DIR / "watchdog.yml").read_text(encoding="utf-8")
        self.assertIn("--label data --label automation", watchdog)

    def test_radar_gates_the_regenerated_report_before_committing(self):
        # radar rewrites data/reports/<week>/report.json; committing it unchecked is how a stale translation file reached master and Pages failed
        text = (DIR / "radar.yml").read_text(encoding="utf-8").replace("\r\n", "\n")
        report = text.index("Weekly report")
        commit = text.index("Commit (durable")
        self.assertIn("python -m analyze.digest_gate", text[report:commit])

    def test_every_public_page_and_its_local_assets_are_deployed(self):
        # pages.yml copies an explicit list into _site; a page missing from it builds fine and 404s on the live site
        root = DIR.parent.parent
        deployed = (DIR / "pages.yml").read_text(encoding="utf-8")
        copied = set(re.findall(r"site/([\w.\-]+)", deployed))
        missing = []
        for page in ("index.html", "about.html", "archive.html", "glossary.html", "github.html"):
            html = (root / "site" / page).read_text(encoding="utf-8")
            for name in [page, *re.findall(r'(?:src|href)="([\w\-]+\.(?:js|css))"', html)]:
                if name not in copied:
                    missing.append(f"{page}: {name}")
        self.assertEqual(missing, [], "not copied to _site by pages.yml")

    def test_auto_merge_cannot_swallow_a_failed_validation(self):
        # the Actions shell is `bash -e` without pipefail: `validate | tee && ok=1` and a later PIPESTATUS read always gave ok=1,
        # so a PR whose build reported OVERFLOW (or a failing test) was still merged
        text = (DIR / "auto-merge-digest.yml").read_text(encoding="utf-8")
        self.assertNotIn("PIPESTATUS", text)
        self.assertNotRegex(text, r"validate\s+2>&1\s*\|\s*tee")
        self.assertRegex(text, r"if validate > /tmp/validate\.log 2>&1; then ok=1; else ok=0; fi")

    def test_workflows_are_clean(self):
        found = []
        for f in sorted(DIR.glob("*.yml")):
            if not f.name.endswith(".lock.yml"):
                found += problems(f.name, f.read_text(encoding="utf-8"))
        self.assertEqual(found, [], "\n".join(found))

    def test_guard_detects_both_risks(self):
        sample = 'steps:\n  - run: |\n      echo "${{ github.event.issue.title }}"\n  - uses: someone/action@v1\n'
        self.assertEqual(len(problems("x.yml", sample)), 2)


if __name__ == "__main__":
    unittest.main()

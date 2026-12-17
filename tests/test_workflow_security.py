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
        self.assertRegex(text, r"workflows: \[\"pages\", \"radar\", \"auto-merge-digest\", \"AI Trend Radar")
        # workflow_run matches the workflows by their `name:`; a rename would silently disable the alert
        for wf, nm in (("pages.yml", "pages"), ("radar.yml", "radar"), ("auto-merge-digest.yml", "auto-merge-digest"), ("digest.lock.yml", "AI Trend Radar — weekly brief drafting")):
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

    def test_actions_policy_allows_every_trigger_of_its_workflows(self):
        # regression: the policy listed only pull_request_target, so schedule / workflow_dispatch / workflow_run runs of the same file
        # ended as startup_failure and auto-merge never ran for 10 days (12/07-12/17). restrict_action_events is an allowlist.
        import json
        import yaml
        policy = json.loads((DIR.parent.parent / "config" / "actions-policy.json").read_text(encoding="utf-8"))
        allowed = set(policy["rules"][0]["parameters"]["allowed_events"])
        self.assertIn("pull_request_target", allowed)
        for path in policy["conditions"]["workflow_path"]["include"]:
            doc = yaml.safe_load((DIR.parent.parent / path).read_text(encoding="utf-8"))
            triggers = set(doc.get(True) or doc.get("on") or {})  # PyYAML reads the bare key `on` as True
            self.assertLessEqual(triggers, allowed, f"{path} uses triggers the policy blocks: {sorted(triggers - allowed)}")

    def test_actions_policy_allows_pull_request_target_only_for_auto_merge(self):
        # regression: from 2026-12-02 public repos block pull_request_target unless a policy allows it; the unlisted trigger ended as startup_failure
        import json
        policy = json.loads((DIR.parent.parent / "config" / "actions-policy.json").read_text(encoding="utf-8"))
        self.assertEqual(policy["enforcement"], "active")
        self.assertEqual(policy["conditions"]["workflow_path"]["include"], [".github/workflows/auto-merge-digest.yml"])
        self.assertIn("pull_request_target", policy["rules"][0]["parameters"]["allowed_events"])
        users = [f.name for f in DIR.glob("*.yml") if "pull_request_target" in f.read_text(encoding="utf-8").split("jobs:")[0]]
        self.assertEqual(users, ["auto-merge-digest.yml"], "any other workflow using pull_request_target needs its own policy entry and a security review")

    def test_watchdog_polls_for_startup_failures(self):
        # regression: a startup_failure run emits no workflow_run event (39 skipped, 0 failed events over the 10 stalled days),
        # so the event-driven alert never fired; the scheduled guard must inspect the run list itself
        import yaml
        doc = yaml.safe_load((DIR / "watchdog.yml").read_text(encoding="utf-8"))
        steps = {s["name"].split(" (")[0]: s["run"] for s in doc["jobs"]["guard"]["steps"] if "run" in s}
        run = steps["Startup failures"]
        self.assertIn('select(.conclusion=="startup_failure")', run)
        self.assertIn("gh workflow list", run)
        self.assertIn("gh issue close", run)

    def test_watchdog_reports_startup_failures_and_watches_auto_merge(self):
        text = (DIR / "watchdog.yml").read_text(encoding="utf-8")
        self.assertIn("startup_failure", text)
        self.assertRegex(text, r"workflows: \[[^\]]*\"auto-merge-digest\"")
        self.assertRegex((DIR / "auto-merge-digest.yml").read_text(encoding="utf-8"), r"(?m)^name:\s*auto-merge-digest\s*$")

    def test_watchdog_alerts_are_not_cancelled_by_skipped_runs(self):
        # regression: with workflow-level concurrency, skipped workflow_run events cancelled a pending failure alert
        import yaml
        doc = yaml.safe_load((DIR / "watchdog.yml").read_text(encoding="utf-8"))
        self.assertNotIn("concurrency", doc)
        self.assertNotIn("concurrency", doc["jobs"]["fast-alert"])
        self.assertEqual(doc["jobs"]["guard"]["concurrency"]["group"], "watchdog")

    def test_auto_merge_trusts_the_real_pr_state_over_the_merge_command(self):
        # regression: gh pr merge got a 502 after the merge had happened, so nothing was regenerated or deployed
        text = (DIR / "auto-merge-digest.yml").read_text(encoding="utf-8")
        self.assertIn('--json state --jq .state', text)
        self.assertIn('"MERGED"', text)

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

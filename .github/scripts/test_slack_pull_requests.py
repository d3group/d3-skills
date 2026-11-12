"""Tests for slack_pull_requests.py: the Slack text for a new pull request, from an event payload or a pull request.

Writes JSON files in a temporary folder; nothing is posted (--dry-run prints the message).
Run: python3 .github/scripts/test_slack_pull_requests.py
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "slack_pull_requests.py"
TMP = Path(tempfile.mkdtemp())
FAILS = []


def check(name, cond, out=""):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)
        print(textwrap.indent(out, "     | "))


def pull(**over):
    """A pull request as the REST API and the pull_request event payload both describe it."""
    pr = {"number": 12, "title": "d3-presentation 1.9.0: notes in the export", "draft": False,
          "html_url": "https://github.com/d3group/d3-skills/pull/12", "user": {"login": "Robimat"},
          "base": {"ref": "main"}, "commits": 3, "changed_files": 5, "additions": 120, "deletions": 8}
    pr.update(over)
    return pr


def run(data, *args, webhook=None, reviewers=None):
    f = TMP / f"pr{len(list(TMP.iterdir()))}.json"
    f.write_text(json.dumps(data))
    env = {k: v for k, v in os.environ.items() if k not in ("SLACK_WEBHOOK_URL", "SLACK_REVIEWERS")}
    if webhook is not None:
        env["SLACK_WEBHOOK_URL"] = webhook
    if reviewers is not None:
        env["SLACK_REVIEWERS"] = reviewers
    r = subprocess.run([sys.executable, str(SCRIPT), str(f), *args], capture_output=True, text=True, env=env)
    return r.returncode, r.stdout + r.stderr


def main():
    code, out = run({"action": "opened", "pull_request": pull()}, "--dry-run")
    check("dry run exits 0", code == 0, out)
    check("says a new pull request came in, and from whom",
          "New pull request in d3-skills from *Robimat*" in out, out)
    check("links the pull request with number and title",
          "<https://github.com/d3group/d3-skills/pull/12|#12 d3-presentation 1.9.0: notes in the export>" in out, out)
    check("gives size and target branch", "3 commits, 5 files, +120/-8, into `main`" in out, out)
    check("does not tag the channel", "<!channel>" not in out and "<!here>" not in out, out)

    code, out = run({"action": "reopened", "pull_request": pull()}, "--dry-run")
    check("reopened: says so", code == 0 and "Pull request reopened in d3-skills from *Robimat*" in out, out)
    code, out = run({"action": "ready_for_review", "pull_request": pull()}, "--dry-run")
    check("draft marked ready: says so",
          code == 0 and "Pull request ready for review in d3-skills from *Robimat*" in out, out)

    code, out = run({"action": "opened", "pull_request": pull(draft=True)}, "--dry-run")
    check("draft: nothing to post, exit 0", code == 0 and "New pull request" not in out, out)

    code, out = run(pull(number=9), "--dry-run")
    check("a bare pull request (run by hand) is posted as new",
          code == 0 and "New pull request in d3-skills" in out and "|#9 " in out, out)

    code, out = run(pull(commits=1, changed_files=1), "--dry-run")
    check("singular for one commit and one file", "1 commit, 1 file," in out, out)
    code, out = run({k: v for k, v in pull().items() if k not in ("commits", "changed_files", "deletions")},
                    "--dry-run")
    check("missing counts are left out", code == 0 and "commit" not in out and "+120" not in out
          and "Into `main`" in out, out)

    code, out = run(pull(title="<!channel> fix & <b>"), "--dry-run")
    check("title cannot tag the channel or break the link (&, <, > escaped)",
          "&lt;!channel&gt; fix &amp; &lt;b&gt;" in out and "<!channel>" not in out, out)

    reviewers = "Robimat:U0ROBIN01, NikoStein:ULUTYJ5K4"
    code, out = run(pull(user={"login": "chrisflath"}), "--dry-run", reviewers=reviewers)
    check("tags every reviewer for someone else's pull request",
          code == 0 and out.startswith("<@U0ROBIN01> <@ULUTYJ5K4> New pull request in d3-skills from *chrisflath*"),
          out)
    code, out = run(pull(), "--dry-run", reviewers=reviewers)
    check("does not tag the author of the pull request", "<@ULUTYJ5K4>" in out and "<@U0ROBIN01>" not in out, out)
    code, out = run(pull(), "--dry-run", reviewers="robimat:U0ROBIN01")
    check("GitHub logins match in any case", code == 0 and "<@" not in out, out)
    code, out = run(pull(), "--dry-run", reviewers="")
    check("no reviewers set: tags nobody", code == 0 and out.startswith("New pull request") and "<@" not in out, out)
    code, out = run(pull(), "--dry-run", reviewers="junk, x:<!channel>, y:u0lower, NikoStein:ULUTYJ5K4")
    check("malformed entries are ignored, a Slack ID is upper case letters and digits",
          code == 0 and out.startswith("<@ULUTYJ5K4> New pull request") and "channel" not in out
          and "u0lower" not in out, out)

    code, out = run(pull())
    check("no webhook set: warns, posts nothing, exit 0", code == 0 and "SLACK_WEBHOOK_URL" in out, out)
    code, out = run(pull(), webhook="http://127.0.0.1:9/never")
    check("webhook unreachable: exit 1", code == 1, out)

    print(f"\n{len(FAILS)} failed")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()

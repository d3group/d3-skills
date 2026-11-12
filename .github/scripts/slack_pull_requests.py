"""Post a new pull request on this repository to Slack (#d3_skills), tagging the reviewers but not the channel.

Reads a JSON file: the pull_request event payload (action opened, reopened or ready_for_review) or a bare pull
request from the REST API (a run by hand, posted as new). Draft pull requests are posted once they are ready for review.
Run by .github/workflows/slack-pull-requests.yml; the webhook comes from the secret SLACK_WEBHOOK_URL.
The reviewers come from SLACK_REVIEWERS (repository variable), "<github login>:<slack member id>" separated by commas;
each is tagged unless they opened the pull request themselves.

    python3 .github/scripts/slack_pull_requests.py <file.json> [--dry-run]

--dry-run prints the message instead of posting it. Without SLACK_WEBHOOK_URL it warns and posts nothing.
Standard library only.
"""
import json
import os
import re
import sys
import urllib.request

HEADS = {"opened": "New pull request", "reopened": "Pull request reopened",
         "ready_for_review": "Pull request ready for review"}


def esc(text):
    """Slack's control characters, so that a title can neither tag anyone nor break the link."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def reviewer_tags(author):
    """<@id> for every reviewer in SLACK_REVIEWERS except the author; malformed entries are skipped."""
    tags = []
    for entry in os.environ.get("SLACK_REVIEWERS", "").split(","):
        login, _, slack_id = entry.strip().partition(":")
        if login and re.fullmatch(r"[A-Z0-9]+", slack_id) and login.lower() != author.lower():
            tags.append(f"<@{slack_id}>")
    return tags


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def message(data):
    action, pr = (data.get("action"), data["pull_request"]) if "pull_request" in data else ("opened", data)
    if pr.get("draft"):
        return None
    author = pr["user"]["login"]
    head = " ".join([*reviewer_tags(author),
                     f"{HEADS.get(action, 'Pull request ' + esc(action))} in d3-skills from *{esc(author)}*:"])
    link = f"<{pr['html_url']}|#{pr['number']} {esc(pr['title'])}>"
    parts = []
    if "commits" in pr:
        parts.append(plural(pr["commits"], "commit"))
    if "changed_files" in pr:
        parts.append(plural(pr["changed_files"], "file"))
    if "additions" in pr and "deletions" in pr:
        parts.append(f"+{pr['additions']}/-{pr['deletions']}")
    parts.append(f"into `{esc(pr['base']['ref'])}`")
    size = ", ".join(parts)
    return "\n".join([head, link, size[0].upper() + size[1:]])


def main():
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    if len(args) != 1:
        sys.exit(__doc__)
    with open(args[0], encoding="utf-8") as f:
        text = message(json.load(f))
    if text is None:
        print("Draft pull request; nothing to post until it is ready for review.")
        return
    if "--dry-run" in sys.argv:
        print(text)
        return
    url = os.environ.get("SLACK_WEBHOOK_URL", "")
    if not url:
        print("::warning::SLACK_WEBHOOK_URL is not set; nothing posted. Message:\n" + text)
        return
    req = urllib.request.Request(url, data=json.dumps({"text": text, "unfurl_links": False}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"Posted to Slack: HTTP {r.status}")
    except OSError as e:
        sys.exit(f"Posting to Slack failed: {e}")


if __name__ == "__main__":
    main()

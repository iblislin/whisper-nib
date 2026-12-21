#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The milestone gate of a release (windows-msi.yml, linux-appimage.yml and server.yml).

    python tools/release_milestone.py check TAG [--repo OWNER/NAME]
    python tools/release_milestone.py close TAG [--repo OWNER/NAME] [--dry-run]

The milestone has the title of the version: tags `v0.3.6` and `win-v0.3.6` belong to milestone
`0.3.6`.

`check` runs before any build. It exits 1 if the milestone has an open issue and lists each one.
It warns and exits 0 if no milestone has that title. It skips a pre-release (a version with a
`-`, for example `0.3.6-rc.1`).

`close` runs after the release is published. It closes the milestone if it is open. It does
nothing if the milestone is closed or missing, so the three workflows of one tag can all call it.

Standard library only. It calls the `gh` CLI, which reads GH_TOKEN. `--repo` defaults to
$GITHUB_REPOSITORY. Tested by tests/test_release_milestone.py; docs/server-release.md has the
procedure.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Callable

Gh = Callable[..., str]


def version_from_tag(tag: str) -> str:
    """`v0.3.6` and `win-v0.3.6` -> `0.3.6`. Raise ValueError for another tag."""
    version = tag.removeprefix("win-")
    if not version.startswith("v") or len(version) == 1:
        raise ValueError(f"tag {tag!r} is not of the form v<version> or win-v<version>")
    return version[1:]


def is_prerelease(version: str) -> bool:
    return "-" in version


def gh_api(*args: str) -> str:
    """Run `gh api` and return its standard output. Raise CalledProcessError on failure."""
    result = subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True)
    return result.stdout


def _objects(output: str) -> list[dict]:
    """Parse the output of `--jq '.[]'`: one JSON object in each line."""
    return [json.loads(line) for line in output.splitlines() if line.strip()]


def find_milestone(repo: str, version: str, gh: Gh = gh_api) -> dict | None:
    """The milestone titled `version` among all milestones (open and closed), or None."""
    output = gh("--paginate", f"repos/{repo}/milestones?state=all&per_page=100", "--jq", ".[]")
    for milestone in _objects(output):
        if milestone["title"] == version:
            return milestone
    return None


def open_issues(repo: str, number: int, gh: Gh = gh_api) -> list[dict]:
    """The open issues and pull requests of milestone `number`."""
    output = gh("--paginate", f"repos/{repo}/issues?milestone={number}&state=open&per_page=100",
                "--jq", ".[]")
    return _objects(output)


def _escape(text: str) -> str:
    """Escape a value for a workflow command (a title must not end the annotation)."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def check(repo: str, tag: str, gh: Gh = gh_api, out=print) -> int:
    """The gate. Return the exit status."""
    version = version_from_tag(tag)
    if is_prerelease(version):
        out(f"::notice::{version} is a pre-release. The milestone gate does not apply.")
        return 0
    milestone = find_milestone(repo, version, gh)
    if milestone is None:
        out(f"::warning::No milestone is named {version}. The milestone gate has nothing to check.")
        return 0
    issues = open_issues(repo, milestone["number"], gh)
    if not issues:
        out(f"Milestone {version} has no open issue. {milestone['html_url']}")
        return 0
    noun = "issue" if len(issues) == 1 else "issues"
    out(f"::error::Milestone {version} has {len(issues)} open {noun}. Close each one or move it "
        f"to another milestone. Then run the workflow again. {milestone['html_url']}")
    for issue in issues:
        out(f"::error::#{issue['number']} {_escape(issue['title'])}")
    return 1


def close(repo: str, tag: str, gh: Gh = gh_api, out=print, dry_run: bool = False) -> int:
    """Close the milestone of a published release. Return the exit status."""
    version = version_from_tag(tag)
    if is_prerelease(version):
        out(f"{version} is a pre-release. No milestone to close.")
        return 0
    milestone = find_milestone(repo, version, gh)
    if milestone is None:
        out(f"No milestone is named {version}. Nothing to close.")
        return 0
    if milestone["state"] != "open":
        out(f"Milestone {version} is already closed.")
        return 0
    if dry_run:
        out(f"Dry run: would close milestone {version}. {milestone['html_url']}")
        return 0
    gh("--method", "PATCH", f"repos/{repo}/milestones/{milestone['number']}", "-f", "state=closed")
    out(f"Closed milestone {version}. {milestone['html_url']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    parser.add_argument("action", choices=("check", "close"))
    parser.add_argument("tag", help="the release tag, for example v0.3.6 or win-v0.3.6")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"),
                        help="OWNER/NAME (default: $GITHUB_REPOSITORY)")
    parser.add_argument("--dry-run", action="store_true", help="close: report, change nothing")
    args = parser.parse_args(argv)
    if not args.repo:
        parser.error("no repository: pass --repo or set GITHUB_REPOSITORY")
    try:
        if args.action == "check":
            return check(args.repo, args.tag)
        return close(args.repo, args.tag, dry_run=args.dry_run)
    except ValueError as error:
        print(f"::error::{error}")
        return 1
    except subprocess.CalledProcessError as error:
        print(f"::error::gh api failed (exit {error.returncode}): {error.stderr.strip()}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

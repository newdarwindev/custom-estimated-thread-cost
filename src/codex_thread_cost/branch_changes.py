"""Measure committed branch changes without fetching or blocking the footer."""

import subprocess
import threading
import time


def git(cwd, *args):
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", *args],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=True,
        )
        return result.stdout.decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None


def branch_changes(cwd):
    output = git(
        cwd,
        "for-each-ref",
        "--format=%(refname) %(symref)",
        "refs/remotes",
        "refs/heads/main",
        "refs/heads/master",
    )
    if not output:
        return None
    refs = dict(line.split(" ", 1) for line in output.splitlines())
    remote_heads = [
        target
        for ref, target in refs.items()
        if ref.startswith("refs/remotes/")
        and ref.endswith("/HEAD")
        and target.startswith(ref.removesuffix("HEAD"))
    ]
    base = next(
        (
            ref
            for ref in (
                refs.get("refs/remotes/origin/HEAD"),
                *remote_heads,
                "refs/remotes/origin/main",
                "refs/remotes/origin/master",
                "refs/heads/main",
                "refs/heads/master",
            )
            if ref and ref in refs and not refs[ref]
        ),
        None,
    )
    if base is None:
        return None
    summary = git(
        cwd,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--numstat",
        f"{base}...HEAD",
        "--",
    )
    if summary is None:
        return None
    added = deleted = 0
    for line in summary.splitlines():
        fields = line.split("\t", 2)
        if len(fields) == 3 and fields[0].isdecimal() and fields[1].isdecimal():
            added += int(fields[0])
            deleted += int(fields[1])
    return added, deleted


class BranchChanges:
    def __init__(self):
        self.entries = {}
        self.lock = threading.Lock()

    def read(self, cwd):
        with self.lock:
            value, due = self.entries.get(cwd, (None, 0))
            if time.monotonic() >= due:
                self.entries[cwd] = (value, float("inf"))
                threading.Thread(target=self.refresh, args=(cwd,), daemon=True).start()
            return value

    def refresh(self, cwd):
        value = branch_changes(cwd)
        with self.lock:
            self.entries[cwd] = (value, time.monotonic() + 5)

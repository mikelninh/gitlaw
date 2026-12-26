"""Rebuild the change history from the public daily XML archive.

    git clone --shallow-since=2025-12-01 --branch data \\
        https://github.com/QuantLaw/gesetze-im-internet archive
    python parser/backfill_changes.py archive --since 2025-12-15

Old and new XML both go through the current parser, so every reported change is
a change in the official text.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import change_log  # noqa: E402
from law_diff import diff_laws  # noqa: E402
from parse_law import law_filename, law_to_markdown, parse_law  # noqa: E402


def git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), "-c", "core.quotepath=off", *args])


class Blobs:
    """Reads many file versions through a single git process."""

    def __init__(self, repo: Path) -> None:
        self.proc = subprocess.Popen(
            ["git", "-C", str(repo), "cat-file", "--batch"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )

    def read(self, sha: str) -> bytes | None:
        if set(sha) == {"0"}:
            return None
        self.proc.stdin.write(f"{sha}\n".encode())
        self.proc.stdin.flush()
        size = int(self.proc.stdout.readline().split()[2])
        data = self.proc.stdout.read(size)
        self.proc.stdout.read(1)
        return data


def day_events(repo: Path, blobs: Blobs, commit: str, day: str, missing: dict) -> list[dict]:
    """`missing` carries laws that disappeared on an earlier day.

    The archive has gaps: a failed scrape drops thousands of laws and the next
    one restores them. A law that comes back is compared with its last version.
    """
    raw = git(repo, "diff-tree", "-r", "--no-renames", "--full-index", f"{commit}^", commit)
    # Pair by law, not by path: a law can move to another folder or file.
    before: dict[str, dict] = {}
    after: dict[str, dict] = {}
    for line in raw.decode().splitlines():
        meta, _, path = line.partition("\t")
        if not path.endswith(".xml") or "/items/" not in path:
            continue
        _, _, old_sha, new_sha, _ = meta.split()
        for sha, side in ((old_sha, before), (new_sha, after)):
            xml = blobs.read(sha)
            law = parse_law(xml) if xml else None
            if law and law["sections"]:
                side[law_filename(law["abbreviation"])] = law

    events = []
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name), after.get(name)
        if new is None:
            missing[name] = (day, old)
            continue
        if old is None and name in missing:
            old = missing.pop(name)[1]
        changes = diff_laws(law_to_markdown(old), law_to_markdown(new)) if old else []
        if changes or not old:
            events.append(_event(day, name, new, "amended" if old else "new_law", changes))
    return events


def _event(day: str, name: str, law: dict, kind: str, changes: list[dict]) -> dict:
    return change_log.make_event(
        date=day,
        law=name.removesuffix(".md"),
        abbreviation=law["abbreviation"],
        title=law["name"],
        stand=law["stand"],
        kind=kind,
        changes=changes,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("archive", type=Path)
    ap.add_argument("--since", required=True)
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--changes-dir", type=Path, default=change_log.CHANGES_DIR)
    args = ap.parse_args()

    if change_log.load_index(args.changes_dir):
        print(f"replacing the existing history in {args.changes_dir}")
        shutil.rmtree(args.changes_dir)
    log = git(args.archive, "log", "--reverse", "--format=%H %P|%cs", args.ref).decode()
    blobs = Blobs(args.archive)
    events: list[dict] = []
    missing: dict[str, tuple[str, dict]] = {}
    for line in log.splitlines():
        hashes, _, day = line.partition("|")
        if day >= args.since and " " in hashes.strip():
            events += day_events(args.archive, blobs, hashes.split()[0], day, missing)
    events += [_event(day, n, law, "withdrawn", []) for n, (day, law) in missing.items()]
    change_log.publish(events, args.changes_dir)
    sections = sum(len(e["changes"]) for e in events)
    print(f"{len(events)} changed laws, {sections} changed sections since {args.since}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

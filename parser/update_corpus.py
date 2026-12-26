"""Keep laws/ identical to the official consolidated federal law, and log every change.

    python parser/update_corpus.py                     # live, archive as fallback
    python parser/update_corpus.py --source archive    # public daily XML archive only
    python parser/update_corpus.py --archive-dir DIR   # an existing archive checkout

Live mode asks gesetze-im-internet.de for each law with its last ETag, so an
unchanged law costs one empty response. If the site cannot be reached (it often
times out for GitHub runners) the daily archive by QuantLaw is used instead.

Exit codes: 0 done · 1 nothing usable fetched · 2 partly done, saved, run again
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import requests
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))

import change_log  # noqa: E402
from law_diff import diff_laws, header, law_title  # noqa: E402
from parse_law import (  # noqa: E402
    PARSER_VERSION,
    law_filename,
    law_to_markdown,
    parse_law,
    unzip_law,
)

ROOT = Path(__file__).resolve().parent.parent
TOC_URL = "https://www.gesetze-im-internet.de/gii-toc.xml"
ARCHIVE_REPO = "https://github.com/QuantLaw/gesetze-im-internet"
USER_AGENT = "gitlaw-corpus-update/2.0 (+https://github.com/mikelninh/gitlaw)"
WORKERS = 4
MAX_FAILURE_SHARE = 0.02
# A sudden shrink of the official list is far more likely a broken download.
MIN_TOC_SHARE = 0.95


class SourceUnavailable(Exception):
    pass


@dataclass
class Fetched:
    slug: str
    xml: bytes | None = None  # None: unchanged upstream
    etag: str = ""
    error: str = ""


@dataclass
class Report:
    source: str
    checked: int = 0
    written: int = 0
    older_skipped: int = 0
    failed: list[str] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    baseline: bool = False


# ── Sources ──────────────────────────────────────────────────────────────


def _get(session: requests.Session, url: str, headers=None, attempts: int = 3):
    for attempt in range(attempts):
        try:
            resp = session.get(url, headers=headers or {}, timeout=(15, 60))
            if resp.status_code < 500 and resp.status_code != 429:
                return resp
            error: Exception = requests.HTTPError(f"HTTP {resp.status_code}")
        except requests.RequestException as e:
            error = e
        if attempt + 1 < attempts:
            time.sleep(5 * 3**attempt)
    raise error


class LiveSource:
    name = "gesetze-im-internet.de"

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.as_of = date.today().isoformat()
        try:
            resp = _get(self.session, TOC_URL)
            resp.raise_for_status()
            toc = etree.fromstring(resp.content)
        except (requests.RequestException, etree.XMLSyntaxError) as e:
            raise SourceUnavailable(f"{type(e).__name__}: {e}") from e
        links = [(i.findtext("link") or "").strip() for i in toc.iter("item")]
        self.urls = {
            u.split("/")[-2]: u.replace("http://", "https://", 1)
            for u in links
            if u.endswith("/xml.zip")
        }

    @property
    def slugs(self) -> set[str]:
        return set(self.urls)

    def fetch(self, etags: dict[str, str]) -> Iterator[Fetched]:
        def one(slug: str) -> Fetched:
            headers = {"If-None-Match": etags[slug]} if etags.get(slug) else {}
            try:
                resp = _get(self.session, self.urls[slug], headers)
                if resp.status_code == 304:
                    return Fetched(slug)
                resp.raise_for_status()
                etag = resp.headers.get("ETag", "")
                if etag and etag == etags.get(slug):
                    return Fetched(slug)
                return Fetched(slug, unzip_law(resp.content), etag)
            except Exception as e:  # one broken law must not stop the others
                return Fetched(slug, error=f"{type(e).__name__}: {e}")

        with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
            yield from pool.map(one, sorted(self.urls))


class ArchiveSource:
    name = "archive:QuantLaw/gesetze-im-internet"

    def __init__(self, directory: Path) -> None:
        self.items = directory / "data" / "items"
        if not self.items.is_dir():
            raise SourceUnavailable(f"no archive in {directory}")
        self.as_of = subprocess.check_output(
            ["git", "-C", str(directory), "log", "-1", "--format=%cs"], text=True
        ).strip()

    @classmethod
    def clone(cls, target: Path) -> ArchiveSource:
        cmd = ["git", "clone", "-q", "--depth", "1", "--branch", "data", ARCHIVE_REPO, str(target)]
        try:
            subprocess.run(cmd, check=True, timeout=900)
        except (subprocess.SubprocessError, OSError) as e:
            raise SourceUnavailable(str(e)) from e
        return cls(target)

    @property
    def slugs(self) -> set[str]:
        return {p.name for p in self.items.iterdir() if p.is_dir()}

    def fetch(self, etags: dict[str, str]) -> Iterator[Fetched]:
        for slug in sorted(self.slugs):
            files = sorted((self.items / slug).glob("*.xml"))
            if files:
                yield Fetched(slug, files[0].read_bytes())
            else:
                yield Fetched(slug, error="no XML in archive")


# ── Update ───────────────────────────────────────────────────────────────


def withdrawn_note(md: str, day: str, exact: bool = True) -> str:
    """Mark a law that is no longer published. The text stays for old citations."""
    if header(md, "Status"):
        return md
    since = "Seit" if exact else "Spätestens seit"
    note = f"**Status:** {since} {day} nicht mehr im amtlichen Bestand, möglicherweise außer Kraft"
    return md.replace("\n\n---\n", f"\n{note}\n\n---\n", 1)


def _write(path: Path, content: str) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def update(source, laws_dir: Path, state: dict, withdrawn: dict[str, str] | None = None) -> Report:
    """Bring laws_dir up to date with source. Mutates state; the caller saves it.

    withdrawn: known withdrawal dates by file stem, for laws that vanished
    before this run.
    """
    withdrawn = withdrawn or {}
    known: dict[str, dict] = state.setdefault("laws", {})
    baseline = state.get("parser_version") != PARSER_VERSION
    report = Report(source=source.name, baseline=baseline)

    slugs = source.slugs
    if known and len(slugs) < MIN_TOC_SHARE * sum(not e.get("withdrawn") for e in known.values()):
        raise SourceUnavailable(f"list of laws shrank to {len(slugs)}, refusing to continue")

    etags = {} if baseline else {s: e.get("etag", "") for s, e in known.items()}
    for item in source.fetch(etags):
        report.checked += 1
        if item.error:
            report.failed.append(f"{item.slug}: {item.error}")
            continue
        if item.xml is None:
            continue
        try:
            law = parse_law(item.xml)
        except etree.XMLSyntaxError as e:
            report.failed.append(f"{item.slug}: {e}")
            continue
        prior = known.get(item.slug, {})
        entry = {"etag": item.etag, "build": (law or {}).get("builddate", "")}
        if not law or not law["sections"]:
            known[item.slug] = entry  # announcement without text, nothing to store
            continue
        # The archive can lag behind a live fetch. Never go back in time.
        if prior.get("build", "") > entry["build"]:
            report.older_skipped += 1
            continue
        entry["file"] = law_filename(law["abbreviation"])
        entry["names"] = [law["abbreviation"]]
        if law["official_abbreviation"] not in ("", law["abbreviation"]):
            entry["names"].append(law["official_abbreviation"])
        known[item.slug] = entry

        path = laws_dir / entry["file"]
        old_md = path.read_text(encoding="utf-8") if path.exists() else None
        new_md = law_to_markdown(law)
        if new_md == old_md:
            continue
        _write(path, new_md)
        report.written += 1
        if baseline:
            continue
        changes = diff_laws(old_md, new_md) if old_md else []
        if old_md and not changes:
            continue  # only notes, dates or whitespace
        report.events.append(
            change_log.make_event(
                date=source.as_of,
                law=path.stem,
                abbreviation=law["abbreviation"],
                title=law["name"],
                stand=law["stand"],
                kind="amended" if old_md else "new_law",
                changes=changes,
            )
        )

    current = {known[s]["file"] for s in slugs if known.get(s, {}).get("file")}
    if not report.failed and not report.older_skipped:
        for path in sorted(laws_dir.glob("*.md")):
            if path.name in current:
                continue
            old_md = path.read_text(encoding="utf-8")
            day = withdrawn.get(path.stem, source.as_of)
            new_md = withdrawn_note(old_md, day, exact=path.stem in withdrawn or not baseline)
            if new_md == old_md:
                continue
            _write(path, new_md)
            report.written += 1
            if not baseline:
                report.events.append(
                    change_log.make_event(
                        date=source.as_of,
                        law=path.stem,
                        abbreviation=header(old_md, "Abkürzung"),
                        title=law_title(old_md),
                        stand=header(old_md, "Stand"),
                        kind="withdrawn",
                        changes=[],
                    )
                )
        for slug, entry in known.items():
            if slug not in slugs:
                entry["withdrawn"] = True

    # Until every law has been re-parsed, the next run must not trust the diff.
    if not report.failed:
        state["parser_version"] = PARSER_VERSION
    state["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state["source"] = source.name
    state["source_as_of"] = source.as_of
    return report


def load_state(path: Path) -> dict:
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def save_state(path: Path, state: dict) -> None:
    """One law per line, so that daily commits stay small and readable."""
    head = {k: v for k, v in state.items() if k != "laws"}
    rows = [
        f"{json.dumps(slug, ensure_ascii=False)}: {json.dumps(entry, ensure_ascii=False)}"
        for slug, entry in sorted(state.get("laws", {}).items())
    ]
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2]
    path.write_text(f'{text},\n "laws": {{\n' + ",\n".join(rows) + "\n}}\n", encoding="utf-8")


def open_source(mode: str, archive_dir: Path | None, tmp: Path):
    if archive_dir:
        return ArchiveSource(archive_dir)
    if mode != "archive":
        try:
            return LiveSource()
        except SourceUnavailable as e:
            print(f"live source unavailable ({e})")
            if mode == "live":
                raise
    print("using the public archive")
    return ArchiveSource.clone(tmp / "archive")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--source", choices=["auto", "live", "archive"], default="auto")
    ap.add_argument("--archive-dir", type=Path)
    ap.add_argument("--laws-dir", type=Path, default=ROOT / "laws")
    ap.add_argument("--state", type=Path, default=ROOT / "parser" / "corpus_state.json")
    ap.add_argument("--changes-dir", type=Path, default=change_log.CHANGES_DIR)
    args = ap.parse_args()

    state = load_state(args.state)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            source = open_source(args.source, args.archive_dir, Path(tmp))
            history = change_log.load_index(args.changes_dir)
            gone = {e["law"]: e["seen"] for e in history if e["kind"] == "withdrawn"}
            report = update(source, args.laws_dir, state, gone)
        except SourceUnavailable as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

    if report.checked and len(report.failed) == report.checked:
        print("error: every download failed, nothing saved", file=sys.stderr)
        return 1
    change_log.publish(report.events, args.changes_dir)
    change_log.publish_names(state, args.changes_dir)
    save_state(args.state, state)

    lines = [
        f"source: {report.source}, as of {state['source_as_of']}",
        f"checked {report.checked}, written {report.written}, "
        f"legal changes {len(report.events)}, failed {len(report.failed)}, "
        f"kept newer copy {report.older_skipped}" + (", new baseline" if report.baseline else ""),
        *(f"  {e['abbreviation']}: {change_log.describe(e)}"[:200] for e in report.events[:40]),
        *(f"  FAILED {f}"[:200] for f in report.failed[:20]),
    ]
    print("\n".join(lines))
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### Corpus update\n\n```\n" + "\n".join(lines) + "\n```\n")
    return 2 if len(report.failed) > MAX_FAILURE_SHARE * report.checked else 0


if __name__ == "__main__":
    sys.exit(main())

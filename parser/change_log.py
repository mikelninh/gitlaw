"""Publish legal changes as static files: an index, one file per change, Atom feeds.

Everything is plain JSON/XML under viewer/public/data/changes, so GitHub Pages
serves it as a free, cacheable API without a server.
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

ROOT = Path(__file__).resolve().parent.parent
CHANGES_DIR = ROOT / "viewer" / "public" / "data" / "changes"
PACKS_FILE = Path(__file__).with_name("change_packs.json")
SITE = "https://mikelninh.github.io/gitlaw"
FEED_ENTRIES = 50
# Annex tables can be megabytes long. The law file always has the full text.
MAX_TEXT = 12_000
CONTEXT = 2
GAP = "[…]"

KIND_DE = {
    "text": "geändert",
    "added": "neu",
    "removed": "entfallen",
    "repealed": "aufgehoben",
    "renumbered": "umnummeriert",
    "title": "Überschrift geändert",
}


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", "utf-8")


def excerpt(old: str, new: str) -> tuple[str, str]:
    """For long sections keep only the changed paragraphs and their neighbours."""
    if len(old) + len(new) <= MAX_TEXT or not old or not new:
        return _clip(old), _clip(new)
    a, b = old.split("\n"), new.split("\n")
    out_a: list[str] = []
    out_b: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            out_a += a[i1:i2]
            out_b += b[j1:j2]
        elif i2 - i1 <= 2 * CONTEXT + 1:
            out_a += a[i1:i2]
            out_b += b[j1:j2]
        else:
            head = a[i1 : i1 + CONTEXT] if i1 else []
            tail = a[i2 - CONTEXT : i2] if i2 < len(a) else []
            out_a += [*head, GAP, *tail]
            out_b += [*head, GAP, *tail]
    return _clip("\n".join(out_a)), _clip("\n".join(out_b))


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n\n[gekürzt]"


def make_event(
    *, date: str, law: str, abbreviation: str, title: str, stand: str, kind: str, changes: list
) -> dict:
    """kind: amended | new_law | withdrawn. `date` is when we saw it, not when it takes effect."""
    shortened = []
    for change in changes:
        old, new = excerpt(change["old"], change["new"])
        shortened.append({**change, "old": old, "new": new})
    return {
        "id": f"{date}-{law}",
        "seen": date,
        "law": law,
        "abbreviation": abbreviation,
        "law_title": title,
        "stand": stand,
        "kind": kind,
        "changes": shortened,
    }


def _summary(event: dict) -> dict:
    keep = ("section", "title", "kind", "renumbered_from", "minor")
    return {
        **{k: v for k, v in event.items() if k != "changes"},
        "changes": [{k: c[k] for k in keep if k in c} for c in event["changes"]],
    }


def load_index(directory: Path = CHANGES_DIR) -> list[dict]:
    path = directory / "index.json"
    return json.loads(path.read_text("utf-8"))["events"] if path.exists() else []


def publish(events: list[dict], directory: Path = CHANGES_DIR) -> list[dict]:
    """Add events and rebuild index and feeds. Safe to repeat with the same events."""
    index = {e["id"]: e for e in load_index(directory)}
    for event in events:
        path = directory / "events" / f"{event['id']}.json"
        if path.exists():
            # Second change to the same law on one day: keep both.
            previous = json.loads(path.read_text("utf-8"))
            if previous == event:
                continue
            n = 2
            while (directory / "events" / f"{event['id']}-{n}.json").exists():
                n += 1
            event = {**event, "id": f"{event['id']}-{n}"}
            path = directory / "events" / f"{event['id']}.json"
        _write_json(path, event)
        index[event["id"]] = _summary(event)

    ordered = sorted(index.values(), key=lambda e: (e["seen"], e["id"]), reverse=True)
    _write_json(
        directory / "index.json",
        {
            "schema_version": 1,
            "note": "seen = date the change appeared in the official consolidated text, "
            "not the date it takes effect",
            "count": len(ordered),
            "events": ordered,
        },
    )
    _write_feed(directory / "feeds" / "alle.xml", "Alle Bundesgesetze", ordered)
    packs = json.loads(PACKS_FILE.read_text("utf-8"))
    for slug, pack in packs.items():
        laws = set(pack["laws"])
        hits = [e for e in ordered if e["law"] in laws]
        _write_feed(directory / "feeds" / f"{slug}.xml", pack["name"], hits)
    _write_json(directory / "packs.json", packs)
    return ordered


def publish_names(state: dict, directory: Path = CHANGES_DIR) -> dict[str, str]:
    """Map every way a law is cited ("StAG", "SGB V", "AO") to its file."""
    names: dict[str, str] = {}
    laws = [e for e in state.get("laws", {}).values() if e.get("names")]
    # Current laws win over withdrawn ones, exact names over shortened ones.
    laws.sort(key=lambda e: bool(e.get("withdrawn")))
    for position in (0, 1):
        for entry in laws:
            for name in entry["names"][position : position + 1]:
                names.setdefault(name.upper(), entry["file"].removesuffix(".md"))
    dated = []
    for entry in laws:
        if m := re.fullmatch(r"(.+?) ((?:18|19|20)\d\d)", entry["names"][0]):
            rank = (bool(entry.get("withdrawn")), -int(m[2]))
            dated.append((rank, m[1].upper(), entry["file"].removesuffix(".md")))
    for _, name, law in sorted(dated):
        names.setdefault(name, law)
    _write_json(directory / "names.json", dict(sorted(names.items())))
    return names


def describe(event: dict) -> str:
    if event["kind"] == "new_law":
        return "Neu im amtlichen Bestand"
    if event["kind"] == "withdrawn":
        return "Nicht mehr im amtlichen Bestand"
    parts = [
        f"{c['section']} {'redaktionell ' if c.get('minor') else ''}{KIND_DE[c['kind']]}"
        for c in event["changes"]
    ]
    more = f" und {len(parts) - 12} weitere" if len(parts) > 12 else ""
    return ", ".join(parts[:12]) + more


def _write_feed(path: Path, name: str, events: list[dict]) -> None:
    url = f"{SITE}/data/changes/feeds/{path.name}"
    updated = events[0]["seen"] if events else "2026-01-01"
    out = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{escape(f'GitLaw Radar: {name}')}</title>",
        f"<id>{escape(url)}</id>",
        f'<link rel="self" href={quoteattr(url)}/>',
        f"<updated>{updated}T00:00:00Z</updated>",
        "<author><name>GitLaw</name></author>",
    ]
    for e in events[:FEED_ENTRIES]:
        link = f"{SITE}/radar/#{e['id']}"
        out += [
            "<entry>",
            f"<title>{escape(e['abbreviation'] + ': ' + describe(e))}</title>",
            f"<id>{escape(link)}</id>",
            f"<link href={quoteattr(link)}/>",
            f"<updated>{e['seen']}T00:00:00Z</updated>",
            f"<summary>{escape(' · '.join(x for x in (e['law_title'], e['stand']) if x))}</summary>",
            "</entry>",
        ]
    out.append("</feed>")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Control characters are not allowed in XML 1.0.
    path.write_text(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", "\n".join(out)) + "\n", "utf-8")

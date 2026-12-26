"""Compare two Markdown versions of a law, section by section.

Both versions must come from the same PARSER_VERSION. Otherwise a parser
improvement would look like a change in the law.
"""

from __future__ import annotations

import re
import unicodedata

REPEALED = re.compile(r"\((?:weggefallen|aufgehoben|gegenstandslos)\)", re.I)
# "(XXXX) §§ 3 bis 6" is how the source marks ranges of repealed sections.
RANGE_PREFIX = re.compile(r"^\(X+\)\s*")


def header(md: str, field: str) -> str:
    m = re.search(rf"^\*\*{re.escape(field)}:\*\* (.+)$", md.split("\n---\n", 1)[0], re.M)
    return m.group(1).strip() if m else ""


def law_title(md: str) -> str:
    return md.split("\n", 1)[0].removeprefix("# ").strip()


def split_sections(md: str) -> dict[str, dict]:
    """Map section number ("§ 573") to its title, text and editorial notes."""
    body = md.split("\n---\n", 1)[-1]
    sections: dict[str, dict] = {}
    for part in re.split(r"^### ", body, flags=re.M)[1:]:
        heading, _, rest = part.partition("\n")
        number, _, title = heading.partition(" — ")
        key = RANGE_PREFIX.sub("", number.strip())
        # Annexes and transitional parts can repeat a number within one law.
        unique, n = key, 2
        while unique in sections:
            unique, n = f"{key} ({n})", n + 1
        text, notes = [], []
        for line in rest.split("\n"):
            if line.startswith("## "):
                continue  # heading of the next chapter
            (notes if line.startswith(">") else text).append(line.removeprefix("> "))
        sections[unique] = {
            "title": title.strip(),
            "text": re.sub(r"\n{3,}", "\n\n", "\n".join(text)).strip(),
            "notes": "\n".join(notes).strip(),
        }
    return sections


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def is_minor(old: str, new: str) -> bool:
    """True if only punctuation, spacing or case differ. Still shown: a comma can matter."""
    letters = [re.sub(r"[\W_]+", "", _norm(t)).casefold() for t in (old, new)]
    return letters[0] == letters[1]


def _is_repealed(section: dict) -> bool:
    return bool(REPEALED.search(section["title"])) or bool(
        len(section["text"]) < 40 and REPEALED.search(section["text"])
    )


def diff_laws(old_md: str, new_md: str) -> list[dict]:
    """Return the changed sections, in the order of the new version.

    kind is one of: added, removed, repealed, renumbered, text, title.
    Changes that only touch editorial notes or whitespace are not reported.
    """
    old, new = split_sections(old_md), split_sections(new_md)
    gone = {k: s for k, s in old.items() if k not in new}
    changes: list[dict] = []

    def add(section: str, kind: str, before: dict | None, after: dict | None, **extra) -> None:
        changes.append(
            {
                "section": section,
                "title": (after or before or {}).get("title", ""),
                "kind": kind,
                "old": (before or {}).get("text", ""),
                "new": (after or {}).get("text", ""),
                **extra,
            }
        )

    for key, after in new.items():
        before = old.get(key)
        if before is None:
            source = next(
                (
                    k
                    for k, s in gone.items()
                    if len(s["text"]) > 60 and _norm(s["text"]) == _norm(after["text"])
                ),
                None,
            )
            if source:
                add(key, "renumbered", gone.pop(source), after, renumbered_from=source)
            elif not _is_repealed(after):
                add(key, "added", None, after)
        elif _is_repealed(after) and not _is_repealed(before):
            add(key, "repealed", before, after)
        elif _norm(before["text"]) != _norm(after["text"]):
            minor = {"minor": True} if is_minor(before["text"], after["text"]) else {}
            add(key, "text", before, after, **minor)
        elif _norm(before["title"]) != _norm(after["title"]):
            add(key, "title", before, after, old_title=before["title"])

    for key, before in gone.items():
        if not _is_repealed(before):
            add(key, "removed", before, None)
    return changes

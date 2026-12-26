"""Download and parse a single German law XML into clean Markdown."""

import requests
import zipfile
import io
import re
from lxml import etree
from pathlib import Path


def download_xml(xml_url: str) -> bytes:
    """Download and unzip a law XML from gesetze-im-internet.de"""
    resp = requests.get(xml_url, timeout=30)
    resp.raise_for_status()
    return unzip_law(resp.content)


def unzip_law(content: bytes) -> bytes:
    """The zip can also hold images, in any order."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        return z.read(next(n for n in z.namelist() if n.lower().endswith(".xml")))


# Bump whenever the Markdown produced for unchanged XML can change. The updater
# then re-parses every law and records the result as a new baseline, so that a
# parser change is never reported as a change in the law.
PARSER_VERSION = 2

IMAGE_PLACEHOLDER = "[Abbildung: siehe amtliche Fassung]"

_BLOCK_TAGS = {"P", "Title", "Ident", "Footnote", "Content", "LA", "DD", "pre", "kommentar"}
# FnR is an empty footnote marker, TOC only repeats headings we already emit.
_SKIP_TAGS = {"FnR", "TOC", "colspec", "FILE"}
_SUP = str.maketrans("0123456789+-n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ")
_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


class _Blocks:
    """Walks gesetze-im-internet XML in document order and collects paragraphs.

    Every text node is visited exactly once. In particular the text that follows
    a list ("... begeht, wird mit Freiheitsstrafe ... bestraft.") is part of the
    norm and must survive.
    """

    def __init__(self) -> None:
        self.out: list[str] = []
        self.buf: list[str] = []

    def flush(self) -> None:
        raw = "".join(self.buf)
        self.buf = []
        for chunk in re.split(r"\n\s*\n", raw):
            line = " ".join(chunk.split())
            if line:
                self.out.append(line)

    def text(self, value: str | None) -> None:
        # Line breaks inside XML text are formatting, only <BR/> is a real break.
        if value:
            self.buf.append(re.sub(r"\s+", " ", value))

    def children(self, node) -> None:
        self.text(node.text)
        for child in node:
            self.visit(child)
            self.text(child.tail)

    def visit(self, node) -> None:
        tag = node.tag if isinstance(node.tag, str) else ""
        if not tag or tag in _SKIP_TAGS:
            return
        if tag == "BR":
            self.buf.append("\n")
        elif tag == "IMG":
            self.buf.append(f" {IMAGE_PLACEHOLDER} ")
        elif tag == "SUP":
            self._superscript(node)
        elif tag == "SUB":
            value = _inline(node)
            self.buf.append(value.translate(_SUB) if value.isdigit() else value)
        elif tag == "DL":
            self._list(node)
        elif tag == "table":
            self._table(node)
        elif tag in _BLOCK_TAGS:
            self.flush()
            self.children(node)
            self.flush()
        else:
            self.children(node)

    def _superscript(self, node) -> None:
        value = _inline(node)
        mapped = value.translate(_SUP) if re.fullmatch(r"[0-9n+-]+", value) else value
        # class="Rec" numbers the sentences of a paragraph ("¹ Der ... ² Die ...").
        self.buf.append(f" {mapped} " if node.get("class") == "Rec" else mapped)

    def _list(self, node) -> None:
        self.flush()
        label = ""
        for item in node:
            if item.tag == "DT":
                if label:
                    self.out.append(label)
                label = _inline(item)
            elif item.tag == "DD":
                blocks = _to_blocks(item)
                if label:
                    # A table cannot share its line with the item number.
                    if blocks and not blocks[0].startswith("|"):
                        blocks[0] = f"{label} {blocks[0]}"
                    else:
                        blocks.insert(0, label)
                self.out.extend(blocks)
                label = ""
        if label:
            self.out.append(label)

    def _table(self, node) -> None:
        self.flush()
        for title in node.findall("Title"):
            self.visit(title)
        for group in node.findall("tgroup"):
            rows = []
            for row in group.iter("row"):
                if next(row.iterancestors("tgroup")) is not group:
                    continue
                cells = [" ".join(_to_blocks(e)).replace("|", "/") for e in row.findall("entry")]
                if any(cells):
                    rows.append(cells)
            width = max((len(r) for r in rows), default=0)
            if width == 1:
                self.out.extend(r[0] for r in rows)
            elif width:
                lines = ["| " + " | ".join(r + [""] * (width - len(r))) + " |" for r in rows]
                lines.insert(1, "|" + " --- |" * width)
                self.out.append("\n".join(lines))


def _to_blocks(node) -> list[str]:
    walker = _Blocks()
    walker.children(node)
    walker.flush()
    return walker.out


def _inline(node) -> str:
    """All text of a node on one line. Safe for None."""
    if node is None:
        return ""
    walker = _Blocks()
    walker.children(node)
    walker.flush()
    return " ".join(walker.out)


def extract_text(content_node) -> str:
    """Extract the complete text of a <Content> node as Markdown paragraphs."""
    if content_node is None:
        return ""
    return "\n\n".join(_to_blocks(content_node))


def parse_law(xml_content: bytes) -> dict:
    """Parse a law XML into structured data."""
    tree = etree.fromstring(xml_content)
    norms = tree.findall(".//norm")

    if not norms:
        return None

    # First norm contains law-level metadata
    meta = norms[0].find("metadaten")

    # A law can carry several notes: "Neugefasst durch ...", "zuletzt geändert
    # durch ...", and hints about amendments that are not yet worked in.
    stand, hinweise = [], []
    for angabe in meta.findall("standangabe"):
        note = _inline(angabe.find("standkommentar"))
        if note:
            is_stand = angabe.findtext("standtyp", "").strip().lower() == "stand"
            (stand if is_stand else hinweise).append(note)

    sections = []
    current_chapter = ""

    for norm in norms[1:]:  # Skip first (law-level) norm
        nm = norm.find("metadaten")
        if nm is None:
            continue

        enbez = _inline(nm.find("enbez"))
        titel = _inline(nm.find("titel"))

        # Check for structural element (Teil, Abschnitt, Kapitel)
        gl = nm.find("gliederungseinheit")
        if gl is not None:
            gl_bez = _inline(gl.find("gliederungsbez"))
            gl_titel = _inline(gl.find("gliederungstitel"))
            if gl_bez and gl_titel:
                current_chapter = f"{gl_bez}: {gl_titel}"

        text = extract_text(norm.find("textdaten/text/Content"))
        official_notes = extract_text(norm.find("textdaten/text/Footnotes"))
        if official_notes:
            text = f"{text}\n\n{official_notes}".strip()
        footnotes = extract_text(norm.find("textdaten/fussnoten/Content"))

        if enbez or titel or text:
            sections.append({
                "enbez": enbez,
                "titel": titel,
                "chapter": current_chapter,
                "text": text,
                "footnotes": footnotes,
            })

    return {
        "builddate": tree.get("builddate", ""),
        "abbreviation": _inline(meta.find("jurabk")),
        "official_abbreviation": _inline(meta.find("amtabk")),
        "name": _inline(meta.find("langue")),
        "date": (meta.findtext("ausfertigung-datum") or "").strip(),
        "stand": "; ".join(stand),
        "hinweis": "; ".join(hinweise),
        "sections": sections,
    }


def law_to_markdown(law: dict) -> str:
    """Convert parsed law data to clean Markdown."""
    lines = []
    lines.append(f"# {law['name']}")
    lines.append("")
    lines.append(f"**Abkürzung:** {law['abbreviation']}")
    if law['date']:
        lines.append(f"**Ausfertigungsdatum:** {law['date']}")
    if law['stand']:
        lines.append(f"**Stand:** {law['stand']}")
    if law.get('hinweis'):
        lines.append(f"**Hinweis:** {law['hinweis']}")
    lines.append("")
    lines.append("---")
    lines.append("")

    current_chapter = ""
    for section in law["sections"]:
        # Chapter heading
        if section["chapter"] and section["chapter"] != current_chapter:
            current_chapter = section["chapter"]
            lines.append(f"## {current_chapter}")
            lines.append("")

        # Section heading
        if section["enbez"]:
            heading = section["enbez"]
            if section["titel"]:
                heading += f" — {section['titel']}"
            lines.append(f"### {heading}")
        elif section["titel"]:
            lines.append(f"### {section['titel']}")

        lines.append("")

        # Body text
        if section["text"]:
            lines.append(section["text"])
            lines.append("")

        # Footnotes
        if section["footnotes"]:
            lines.append("> " + section['footnotes'].replace("\n", "\n> "))
            lines.append("")

    return "\n".join(lines)


def law_filename(abbreviation: str) -> str:
    return re.sub(r'[^\w\-]', '_', abbreviation.lower()) + ".md"


def process_law(xml_url: str, output_dir: str = "laws") -> str:
    """Download, parse, and save a single law as Markdown."""
    xml_content = download_xml(xml_url)
    law = parse_law(xml_content)

    if not law or not law["sections"]:
        return None

    out_path = Path(output_dir) / law_filename(law["abbreviation"])
    out_path.parent.mkdir(parents=True, exist_ok=True)

    md = law_to_markdown(law)
    out_path.write_text(md, encoding="utf-8")

    return str(out_path)


if __name__ == "__main__":
    import sys
    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.gesetze-im-internet.de/gg/xml.zip"
    print(f"Processing {url}...")
    path = process_law(url)
    if path:
        print(f"Saved to {path}")
    else:
        print("No content found.")

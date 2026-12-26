"""Run: python -m pytest parser/tests -q"""

import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "parser"))

import change_log  # noqa: E402
import corpus_health  # noqa: E402
import update_corpus as uc  # noqa: E402
from law_diff import diff_laws, header, split_sections  # noqa: E402
from parse_law import extract_text, law_to_markdown, parse_law  # noqa: E402

FIXTURE = (ROOT / "parser/tests/fixtures/kschg.xml").read_bytes()


def content(xml: str) -> str:
    return extract_text(etree.fromstring(f"<Content>{xml}</Content>"))


def law_xml(
    sections: dict[str, str], abbr="TestG", build="20260101000000", stand="Art. 1"
) -> bytes:
    norms = "".join(
        f"<norm><metadaten><enbez>{n}</enbez><titel>Titel</titel></metadaten>"
        f"<textdaten><text><Content><P>{t}</P></Content></text></textdaten></norm>"
        for n, t in sections.items()
    )
    return (
        f'<dokumente builddate="{build}"><norm><metadaten><jurabk>{abbr}</jurabk>'
        f"<langue>Testgesetz</langue><standangabe><standtyp>Stand</standtyp>"
        f"<standkommentar>{stand}</standkommentar></standangabe></metadaten></norm>{norms}</dokumente>"
    ).encode()


def md(sections, **kw) -> str:
    return law_to_markdown(parse_law(law_xml(sections, **kw)))


# ── Parser ───────────────────────────────────────────────────────────────


def test_text_after_a_list_survives():
    out = content(
        "<P>(1) Wer <DL><DT>1.</DT><DD><LA>mit Gift</LA></DD><DT>2.</DT><DD><LA>mit Waffe</LA></DD></DL>"
        "handelt, wird bestraft.</P>"
    )
    assert out.split("\n\n") == [
        "(1) Wer",
        "1. mit Gift",
        "2. mit Waffe",
        "handelt, wird bestraft.",
    ]


def test_paragraph_with_inline_markup_survives():
    out = content(
        '<P>(1) <SUP class="Rec">1</SUP>Der Satz.<BR/>Ab 5 m<SUP>2</SUP> CO<SUB>2</SUB>.</P>'
    )
    assert out == "(1) ¹ Der Satz. Ab 5 m² CO₂."


def test_nested_list_keeps_labels_without_duplicates():
    out = content(
        "<P>Es gilt <DL><DT>1.</DT><DD><LA>wenn <DL><DT>a)</DT><DD><LA>eins</LA></DD>"
        "<DT>b)</DT><DD><LA>zwei</LA></DD></DL>zutrifft</LA></DD></DL></P>"
    )
    assert out.split("\n\n") == ["Es gilt", "1. wenn", "a) eins", "b) zwei", "zutrifft"]


def test_table_becomes_markdown():
    out = content(
        "<table><tgroup><tbody><row><entry>Stufe</entry><entry>Euro</entry></row>"
        "<row><entry>1</entry><entry>12,82</entry></row></tbody></tgroup></table>"
    )
    assert out == "| Stufe | Euro |\n| --- | --- |\n| 1 | 12,82 |"


def test_no_letter_of_a_real_law_is_lost():
    letters = lambda s: re.sub(r"\W+", "", s)  # noqa: E731
    nodes = etree.fromstring(FIXTURE).findall(".//textdaten/text/Content")
    assert len(nodes) > 20
    for node in nodes:
        assert letters(extract_text(node)) == letters("".join(node.itertext()))


# ── Diff ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ({"§ 1": "alt"}, {"§ 1": "neu"}, [("§ 1", "text")]),
        ({"§ 1": "a"}, {"§ 1": "a", "§ 1a": "neu"}, [("§ 1a", "added")]),
        ({"§ 1": "a", "§ 2": "b"}, {"§ 1": "a"}, [("§ 2", "removed")]),
        ({"§ 1": "Text"}, {"§ 1": "(weggefallen)"}, [("§ 1", "repealed")]),
        ({"§ 1": "a  b"}, {"§ 1": "a b"}, []),
        ({"§ 1": "x" * 80}, {"§ 2": "x" * 80}, [("§ 2", "renumbered")]),
    ],
)
def test_diff_kinds(old, new, expected):
    assert [(c["section"], c["kind"]) for c in diff_laws(md(old), md(new))] == expected


def test_comma_change_is_reported_as_minor():
    (change,) = diff_laws(md({"§ 1": "wer legt gilt"}), md({"§ 1": "wer legt, gilt"}))
    assert change["minor"] is True


def test_long_sections_keep_the_changed_part():
    rows = [f"Zeile {i} " + "x" * 40 for i in range(2000)]
    old, new = "\n".join(rows), "\n".join(rows[:1900] + ["GEÄNDERT"] + rows[1901:])
    a, b = change_log.excerpt(old, new)
    assert "GEÄNDERT" in b and "Zeile 1900 " in a and len(b) < 1000


# ── Updater ──────────────────────────────────────────────────────────────


class FakeSource:
    name = "fake"

    def __init__(self, laws, as_of="2026-01-01", errors=()):
        self.laws, self.as_of, self.errors, self.seen_etags = laws, as_of, errors, None

    @property
    def slugs(self):
        return set(self.laws) | set(self.errors)

    def fetch(self, etags):
        self.seen_etags = etags
        for slug, xml in self.laws.items():
            yield uc.Fetched(slug, xml, etag=f"e-{slug}")
        for slug in self.errors:
            yield uc.Fetched(slug, error="timeout")


def test_existing_law_is_updated(tmp_path):
    """The bug that froze the corpus: files that already existed were skipped."""
    state = {}
    first = uc.update(FakeSource({"testg": law_xml({"§ 1": "alt"})}), tmp_path, state)
    assert first.baseline and not first.events
    new = FakeSource({"testg": law_xml({"§ 1": "neu"}, build="20260201000000")}, "2026-02-01")
    report = uc.update(new, tmp_path, state)
    assert "neu" in (tmp_path / "testg.md").read_text()
    assert [c["section"] for c in report.events[0]["changes"]] == ["§ 1"]
    assert new.seen_etags == {"testg": "e-testg"}


def test_older_source_never_overwrites(tmp_path):
    state = {}
    uc.update(FakeSource({"t": law_xml({"§ 1": "neu"}, build="20260201")}), tmp_path, state)
    report = uc.update(
        FakeSource({"t": law_xml({"§ 1": "alt"}, build="20260101")}), tmp_path, state
    )
    assert report.older_skipped == 1 and "neu" in (tmp_path / "testg.md").read_text()


def test_new_parser_version_is_a_baseline_not_a_legal_change(tmp_path):
    state = {}
    uc.update(FakeSource({"t": law_xml({"§ 1": "alt"})}), tmp_path, state)
    state["parser_version"] = 0
    (tmp_path / "testg.md").write_text(md({"§ 1": "vom alten Parser"}))
    source = FakeSource({"t": law_xml({"§ 1": "alt"})})
    report = uc.update(source, tmp_path, state)
    assert report.written == 1 and not report.events and source.seen_etags == {}


def test_failed_download_keeps_law_and_baseline_open(tmp_path):
    (tmp_path / "bgb.md").write_text(md({"§ 1": "Text"}))
    state = {}
    report = uc.update(FakeSource({"t": law_xml({"§ 1": "a"})}, errors=["bgb"]), tmp_path, state)
    assert len(report.failed) == 1
    assert not header((tmp_path / "bgb.md").read_text(), "Status")
    assert "parser_version" not in state


def test_withdrawn_law_is_marked_not_deleted(tmp_path):
    laws = {f"l{i}": law_xml({"§ 1": "a"}, abbr=f"L{i}") for i in range(30)}
    state = {}
    uc.update(FakeSource(laws), tmp_path, state)
    del laws["l0"]
    report = uc.update(FakeSource(laws, "2026-03-01"), tmp_path, state)
    assert [(e["law"], e["kind"]) for e in report.events] == [("l0", "withdrawn")]
    assert "Seit 2026-03-01" in header((tmp_path / "l0.md").read_text(), "Status")
    assert not uc.update(FakeSource(laws, "2026-03-02"), tmp_path, state).events


def test_shrunken_list_is_refused(tmp_path):
    laws = {f"l{i}": law_xml({"§ 1": "a"}, abbr=f"L{i}") for i in range(30)}
    state = {}
    uc.update(FakeSource(laws), tmp_path, state)
    with pytest.raises(uc.SourceUnavailable):
        uc.update(FakeSource(dict(list(laws.items())[:10])), tmp_path, state)


def test_state_round_trip(tmp_path):
    state = {"parser_version": 2, "laws": {"ü": {"file": "ü.md"}, "a": {"etag": '"1"'}}}
    uc.save_state(tmp_path / "s.json", state)
    assert uc.load_state(tmp_path / "s.json") == state


def test_two_changes_on_one_day_are_both_kept(tmp_path):
    def event(text):
        return change_log.make_event(
            date="2026-01-01",
            law="bgb",
            abbreviation="BGB",
            title="",
            stand="",
            kind="amended",
            changes=[{"section": "§ 1", "title": "", "kind": "text", "old": "", "new": text}],
        )

    change_log.publish([event("a")], tmp_path)
    change_log.publish([event("a")], tmp_path)
    assert len(change_log.publish([event("b")], tmp_path)) == 2


def test_health_uses_the_age_of_the_text_not_of_the_run():
    now = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
    state = {"source": corpus_health.LIVE, "checked_at": "2026-12-26T05:00:00+00:00"}
    assert not corpus_health.is_due(state, now)
    assert corpus_health.is_due({**state, "source": "archive"}, now)
    assert corpus_health.age_days({"source_as_of": "2026-12-13"}, date(2026, 12, 26)) == 13
    assert corpus_health.age_days({}, date(2026, 12, 26)) is None


# ── Published data ───────────────────────────────────────────────────────


def test_corpus_contains_the_penalty_clause_of_224_stgb():
    text = split_sections((ROOT / "laws/stgb.md").read_text("utf-8"))["§ 224"]["text"]
    assert "sechs Monaten bis zu zehn Jahren" in text


def test_published_changes_are_consistent():
    directory = change_log.CHANGES_DIR
    events = change_log.load_index(directory)
    assert len(events) > 1000
    ids = {e["id"] for e in events}
    assert ids == {p.stem for p in (directory / "events").glob("*.json")}
    names = json.loads((directory / "names.json").read_text("utf-8"))
    corpus = {p.stem for p in (ROOT / "laws").glob("*.md")}
    assert set(names.values()) <= corpus
    assert names["PRODHAFTG"] == "prodhaftg_2026" and names["AO"] == "ao_1977"
    for slug, pack in json.loads(change_log.PACKS_FILE.read_text("utf-8")).items():
        assert set(pack["laws"]) <= corpus, slug
        ET.parse(directory / "feeds" / f"{slug}.xml")

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from anki import AnkiReader, FIELD_SEPARATOR, WORD_ATLAS_FIELDS, clean_field, parse_word, unicase
from config import AnkiConfig, DEFAULT_DECK_ID, DEFAULT_DECK_NAME, load_config


def atlas_fields(**changes: str) -> str:
    fields = {name: "" for name in WORD_ATLAS_FIELDS}
    fields.update({
        "Word": "library", "UK": "/ˈlaɪbrəri/", "US": "/ˈlaɪbreri/",
        "PartOfSpeech": "n.", "MeaningZH": "图书馆；藏书室",
        "MeaningEN": "A place where people read or borrow books.",
        "MoreSenses": '<div class="atlas-sense">资料库</div>',
        "ExampleEN": 'I borrowed books from the <mark>library</mark>.',
        "ExampleZH": "我从图书馆借了书。", "IELTSExampleEN": "Public libraries support lifelong learning.",
        "IELTSExampleZH": "公共图书馆支持终身学习。", "CEFR": "A1", "Topic": "教育",
        "AudioUK": "[sound:wa_library_uk.mp3]", "AudioUS": "[sound:wa_library_us.mp3]",
        "AudioExample": "[sound:wa_library_ex.mp3]", "SourceId": "library",
    })
    fields.update(changes)
    return FIELD_SEPARATOR.join(fields[name] for name in WORD_ATLAS_FIELDS)


# Decks generated before 2026-12-01 carry an Illustration field after Topic.
ILLUSTRATED_FIELDS = (*WORD_ATLAS_FIELDS[:WORD_ATLAS_FIELDS.index("AudioUK")], "Illustration",
                      *WORD_ATLAS_FIELDS[WORD_ATLAS_FIELDS.index("AudioUK"):])


def with_illustration(raw_fields: str) -> str:
    values = raw_fields.split(FIELD_SEPARATOR)
    values.insert(ILLUSTRATED_FIELDS.index("Illustration"), '<img src="wa_library_img.webp">')
    return FIELD_SEPARATOR.join(values)


def add_note_type(db: sqlite3.Connection, names=WORD_ATLAS_FIELDS, note_type: int = 1) -> None:
    """Anki's modern field table, including the collation that blocks plain SQLite reads."""
    db.create_collation("unicase", unicase)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS fields(ntid integer NOT NULL, ord integer NOT NULL,
            name text NOT NULL COLLATE unicase, config blob NOT NULL, PRIMARY KEY(ntid, ord)) WITHOUT ROWID;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_fields_name_ntid ON fields(name, ntid);
    """)
    db.executemany("INSERT INTO fields VALUES(?,?,?,x'')", [(note_type, order, name) for order, name in enumerate(names)])


class WordAtlasFieldTest(unittest.TestCase):
    def test_maps_word_atlas_fields_without_positional_mixups(self):
        word = parse_word(101, atlas_fields())
        self.assertEqual(word, {
            "id": 101, "source_id": "library", "word": "library", "phonetic": "/ˈlaɪbrəri/",
            "part_of_speech": "n.", "chinese_meaning": "图书馆；藏书室",
            "chinese_senses": [{"part_of_speech": "n.", "chinese_meaning": "图书馆；藏书室"},
                               {"part_of_speech": "", "chinese_meaning": "资料库"}],
            "example_en": "I borrowed books from the library.",
            "example_cn": "我从图书馆借了书。", "category": "教育", "cefr": "A1",
        })

    def test_rejects_notes_outside_a_word_atlas_note_type(self):
        old = FIELD_SEPARATOR.join(["library", "/ipa/", "n.", "图书馆", "Example", "译文", "", "core"])
        self.assertIsNone(parse_word(101, old))
        self.assertIsNone(parse_word(101, old, ("Word", "IPA", "PartOfSpeech", "Meaning", "Example", "Translation", "Image", "Tag")))
        self.assertIsNone(parse_word(101, atlas_fields() + FIELD_SEPARATOR + "extra"))
        self.assertIsNone(parse_word(101, FIELD_SEPARATOR.join(atlas_fields().split(FIELD_SEPARATOR)[:-1])))
        without_source = [name for name in WORD_ATLAS_FIELDS if name != "SourceId"]
        self.assertIsNone(parse_word(101, FIELD_SEPARATOR.join(atlas_fields().split(FIELD_SEPARATOR)[:-1]), without_source))
        self.assertIsNone(parse_word(101, atlas_fields(MeaningZH="")))
        self.assertIsNone(parse_word(101, atlas_fields(Word="")))

    def test_reads_fields_by_name_and_ignores_unknown_or_deleted_fields(self):
        self.assertEqual(parse_word(101, with_illustration(atlas_fields()), ILLUSTRATED_FIELDS),
                         parse_word(101, atlas_fields()))
        reordered = ["SourceId", "MeaningZH", "Word"]
        word = parse_word(101, FIELD_SEPARATOR.join(["library", "图书馆", "library"]), reordered)
        self.assertEqual((word["word"], word["source_id"], word["chinese_meaning"], word["example_en"]),
                         ("library", "library", "图书馆", ""))

    def test_uses_us_when_uk_is_empty_and_allows_optional_content_to_be_empty(self):
        word = parse_word(101, atlas_fields(UK="", PartOfSpeech="", ExampleEN="", ExampleZH="", Topic=""))
        self.assertEqual(word["phonetic"], "/ˈlaɪbreri/")
        self.assertEqual(word["part_of_speech"], "")
        self.assertEqual(word["example_en"], "")
        self.assertEqual(word["example_cn"], "")
        self.assertEqual(word["category"], "")

    def test_removes_html_before_decoding_escaped_text(self):
        self.assertEqual(clean_field("<mark>A &amp; B</mark><br>&lt;3 &gt;2"), "A & B\n<3 >2")

    def test_all_chinese_senses_preserve_order_without_english_explanations(self):
        word = parse_word(101, atlas_fields(MoreSenses=(
            '<div class="atlas-sense"><span class="atlas-pos">n.</span> '
            '资料库 &amp; 档案<br/>集合 &lt;电子&gt;'
            '<p lang="en">A collection of resources.</p></div>'
            '<div class="atlas-sense"><span class="atlas-pos">v.</span> 整理'
            '<p lang="en">To organize.</p></div>'
            '<div class="atlas-sense">资料库<p lang="en">A library.</p></div>'
        )))
        self.assertEqual(word["chinese_senses"], [
            {"part_of_speech": "n.", "chinese_meaning": "图书馆；藏书室"},
            {"part_of_speech": "n.", "chinese_meaning": "资料库 & 档案\n集合 <电子>"},
            {"part_of_speech": "v.", "chinese_meaning": "整理"},
            {"part_of_speech": "", "chinese_meaning": "资料库"},
        ])

    def test_empty_more_senses_keeps_the_primary_sense_and_missing_pos(self):
        word = parse_word(101, atlas_fields(PartOfSpeech="", MoreSenses=""))
        self.assertEqual(word["chinese_senses"], [
            {"part_of_speech": "", "chinese_meaning": "图书馆；藏书室"},
        ])

    def test_default_configuration_targets_word_atlas(self):
        self.assertEqual(AnkiConfig().deck_name, "Word Atlas")
        self.assertEqual(AnkiConfig().deck_id, 1958430017)
        with patch("config.load_dotenv"), patch("config.default_anki_db_path", return_value=""), patch.dict("os.environ", {}, clear=True):
            config = load_config()
            with patch("config.CONFIG_PATH", Path("missing.yaml")):
                fallback = load_config()
        self.assertEqual(config.anki.deck_name, DEFAULT_DECK_NAME)
        self.assertEqual(config.anki.deck_id, DEFAULT_DECK_ID)
        self.assertEqual(fallback.anki.deck_name, DEFAULT_DECK_NAME)
        self.assertEqual(fallback.anki.deck_id, DEFAULT_DECK_ID)


class WordAtlasReaderTest(unittest.TestCase):
    def test_excluded_suspended_alias_is_removed_and_unlocks_its_canonical_word(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "collection.anki2"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE decks(id INTEGER PRIMARY KEY,name TEXT);
                    CREATE TABLE notes(id INTEGER PRIMARY KEY,mid INTEGER NOT NULL DEFAULT 1,flds TEXT,tags TEXT);
                    CREATE TABLE cards(id INTEGER PRIMARY KEY,nid INTEGER,did INTEGER,type INTEGER,queue INTEGER);
                    INSERT INTO decks VALUES(1,'Word Atlas');
                    INSERT INTO cards VALUES(1,101,1,2,-1),(2,102,1,0,0),(3,103,1,2,-1),(4,104,1,2,-1);
                """)
                add_note_type(db)
                db.executemany("INSERT INTO notes(id,flds,tags) VALUES(?,?,?)", [
                    (101, atlas_fields(Word="aeroplane", SourceId="aeroplane"),
                     " word_atlas::excluded word_atlas::canonical::airplane "),
                    (102, atlas_fields(Word="airplane", SourceId="airplane"), ""),
                    (103, atlas_fields(Word="leech", SourceId="leech"), " leech "),
                    (104, atlas_fields(Word="similar-tag", SourceId="similar-tag"), " word_atlas::excluded-extra "),
                ])
                db.commit()
                reader = AnkiReader(str(path), "Word Atlas", 1)
                try:
                    self.assertEqual([(w["word"], w["learned"]) for w in reader.snapshot()],
                                     [("airplane", True), ("leech", True), ("similar-tag", True)])
                    db.execute("UPDATE notes SET tags='' WHERE id=101")
                    db.commit()
                    self.assertEqual([(w["word"], w["learned"]) for w in reader.snapshot()],
                                     [("aeroplane", True), ("airplane", False), ("leech", True), ("similar-tag", True)])
                finally:
                    reader.close()

    def test_snapshot_cache_refreshes_external_commits_including_wal(self):
        for journal in ("DELETE", "WAL"):
            with self.subTest(journal=journal), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "collection.anki2"
                with closing(sqlite3.connect(path)) as writer:
                    writer.execute(f"PRAGMA journal_mode={journal}")
                    writer.executescript("""
                        CREATE TABLE decks(id INTEGER PRIMARY KEY, name TEXT);
                        CREATE TABLE cards(id INTEGER PRIMARY KEY,nid INTEGER,did INTEGER,type INTEGER,queue INTEGER);
                        CREATE TABLE notes(id INTEGER PRIMARY KEY,mid INTEGER NOT NULL DEFAULT 1,flds TEXT,tags TEXT NOT NULL DEFAULT '');
                        INSERT INTO cards VALUES(1,101,1,1,1),(2,102,1,0,0);
                    """)
                    add_note_type(writer)
                    writer.executemany("INSERT INTO notes(id,flds) VALUES(?,?)", [(101, atlas_fields()), (102, atlas_fields(Word="new"))])
                    writer.commit()
                    reader = AnkiReader(str(path), "Word Atlas", 1)
                    try:
                        with patch("anki.parse_word", wraps=parse_word) as parse:
                            self.assertEqual([(w["word"], w["learned"]) for w in reader.snapshot()],
                                             [("library", True), ("new", False)])
                            reader.snapshot()
                            self.assertEqual(parse.call_count, 2)
                            writer.execute("UPDATE notes SET flds=? WHERE id=101", (atlas_fields(
                                Word="updated", MoreSenses='<div class="atlas-sense">更新后的义项</div>'),))
                            writer.execute("UPDATE cards SET type=1,queue=1 WHERE nid=102")
                            writer.commit()
                            words = reader.snapshot()
                            self.assertEqual([(w["word"], w["learned"]) for w in words], [("updated", True), ("new", True)])
                            self.assertEqual(words[0]["chinese_senses"][1]["chinese_meaning"], "更新后的义项")
                            self.assertEqual(parse.call_count, 4)
                    finally:
                        reader.close()

    def test_learned_words_are_unique_and_include_child_decks(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "collection.anki2"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE decks(id INTEGER PRIMARY KEY, name TEXT);
                    CREATE TABLE notes(id INTEGER PRIMARY KEY, mid INTEGER NOT NULL DEFAULT 1, flds TEXT, tags TEXT NOT NULL DEFAULT '');
                    CREATE TABLE cards(id INTEGER PRIMARY KEY,nid INTEGER,did INTEGER,type INTEGER,queue INTEGER);
                    INSERT INTO decks VALUES(1,'Word Atlas'),(2,'Word Atlas::工作'),(3,'Other');
                    INSERT INTO cards VALUES(201,101,1,1,1),(202,101,1,2,2),(203,102,1,0,0),
                                            (204,103,2,2,2),(205,104,3,2,2);
                """)
                add_note_type(db)
                db.executemany("INSERT INTO notes(id,flds) VALUES(?,?)", [
                    (101, atlas_fields()),
                    (102, atlas_fields(Word="unlearned")),
                    (103, atlas_fields(Word="commute", PartOfSpeech="v.", MeaningZH="通勤", Topic="工作")),
                    (104, atlas_fields(Word="outside")),
                ])
                db.commit()
            reader = AnkiReader(str(path), "Word Atlas", DEFAULT_DECK_ID)
            try:
                words = reader.snapshot()
                self.assertEqual([(w["word"], w["learned"]) for w in words],
                                 [("library", True), ("unlearned", False), ("commute", True)])
            finally:
                reader.close()

    def test_deck_stays_readable_after_illustration_is_deleted_in_anki(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "collection.anki2"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE decks(id INTEGER PRIMARY KEY, name TEXT);
                    CREATE TABLE notes(id INTEGER PRIMARY KEY, mid INTEGER, flds TEXT, tags TEXT NOT NULL DEFAULT '');
                    CREATE TABLE cards(id INTEGER PRIMARY KEY,nid INTEGER,did INTEGER,type INTEGER,queue INTEGER);
                    INSERT INTO decks VALUES(1,'Word Atlas');
                    INSERT INTO cards VALUES(201,101,1,2,2),(202,102,1,0,0);
                """)
                add_note_type(db, ILLUSTRATED_FIELDS, note_type=7)
                db.executemany("INSERT INTO notes(id,mid,flds) VALUES(?,7,?)", [
                    (101, with_illustration(atlas_fields())),
                    (102, with_illustration(atlas_fields(Word="commute", MeaningZH="通勤", SourceId="commute"))),
                ])
                db.commit()
                reader = AnkiReader(str(path), "Word Atlas", 1)
                try:
                    expected = [("library", "图书馆；藏书室", True), ("commute", "通勤", False)]
                    self.assertEqual([(w["word"], w["chinese_meaning"], w["learned"]) for w in reader.snapshot()], expected)
                    # Anki deletes the field from the note type and every note in one change.
                    db.execute("DELETE FROM fields")
                    add_note_type(db, note_type=7)
                    db.execute("UPDATE notes SET flds=? WHERE id=101", (atlas_fields(),))
                    db.execute("UPDATE notes SET flds=? WHERE id=102", (atlas_fields(Word="commute", MeaningZH="通勤", SourceId="commute"),))
                    db.commit()
                    words = reader.snapshot()
                    self.assertEqual([(w["word"], w["chinese_meaning"], w["learned"]) for w in words], expected)
                    self.assertNotIn("illustration_file", words[0])
                finally:
                    reader.close()

    @unittest.skipUnless((Path(__file__).resolve().parents[2] / "deck/anki_export/word-atlas/Word Atlas.apkg").is_file(),
                         "本地完整 Word Atlas APKG 不存在")
    def test_actual_word_atlas_package_is_read_with_correct_meanings(self):
        package = Path(__file__).resolve().parents[2] / "deck/anki_export/word-atlas/Word Atlas.apkg"
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "collection.anki2"
            with zipfile.ZipFile(package) as source:
                path.write_bytes(source.read("collection.anki2"))
            # Mark two cards learned only in this disposable copy, never in Anki or the APKG.
            with closing(sqlite3.connect(path)) as db:
                # genanki exports the legacy APKG schema; Anki import creates this
                # modern table before the sync server ever reads a collection.
                db.execute("CREATE TABLE decks(id INTEGER PRIMARY KEY,name TEXT)")
                decks = json.loads(db.execute("SELECT decks FROM col").fetchone()[0])
                db.executemany("INSERT INTO decks VALUES(?,?)", [(int(key), value["name"]) for key, value in decks.items()])
                for key, model in json.loads(db.execute("SELECT models FROM col").fetchone()[0]).items():
                    add_note_type(db, [field["name"] for field in sorted(model["flds"], key=lambda field: field["ord"])], int(key))
                first_two = [row[0] for row in db.execute("SELECT nid FROM cards WHERE ord=0 ORDER BY due LIMIT 2")]
                db.executemany("UPDATE cards SET type=1,queue=1 WHERE ord=0 AND nid=?", [(nid,) for nid in first_two])
                db.commit()
            reader = AnkiReader(str(path), DEFAULT_DECK_NAME, DEFAULT_DECK_ID)
            try:
                snapshot = reader.snapshot()
                self.assertEqual(len(first_two), 2)
                self.assertCountEqual([word["id"] for word in snapshot if word["learned"]], first_two)
                self.assertEqual(len(snapshot), 7267)
                words = {word["source_id"]: word for word in snapshot}
                self.assertEqual(len(words), len(snapshot))
                library = words["library"]
                self.assertEqual(library["cefr"], "A1")
                self.assertEqual(library["word"], "library")
                self.assertEqual(library["part_of_speech"], "n.")
                self.assertEqual(library["chinese_meaning"], "图书馆；藏书室")
                self.assertEqual(library["phonetic"], "/ˈlaɪbrəri/")
                self.assertEqual(library["category"], "教育")
                self.assertIn("I borrowed three books", library["example_en"])
                self.assertEqual(words["thursday"]["word"], "Thursday")
            finally:
                reader.close()


if __name__ == "__main__":
    unittest.main()

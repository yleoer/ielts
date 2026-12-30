"""Content safety, missing media, and a real genanki/SQLite package round trip."""
import importlib.util
import html
import json
import re
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from collections import Counter
from contextlib import closing
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/generate_word_atlas.py"
SPEC = importlib.util.spec_from_file_location("word_atlas", SCRIPT)
atlas = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(atlas)
TEST_IDS = ("sustainable", "commute", "innovation", "curriculum", "consequence",
            "allocate", "resilience", "ambiguous", "feasible", "library")


def render_anki_template(template, fields, renderer):
    # Anki inserts stored field HTML verbatim, unlike chevron's default escaping.
    raw = re.sub(r"\{\{(\w+)\}\}", r"{{{\1}}}", template)
    return renderer.render(raw, fields)


def entry():
    return {"id": "test", "w": "test", "uk": "/test/", "us": "/test/",
            "senses": [{"pos": "n.", "zh": "测试", "en": "A test."}],
            "ex": [{"en": "A test & another test.", "zh": "一个测试。"}],
            "cefr": "B2", "topic": "education", "col": [], "fam": [],
            "syn": [], "ant": [], "tip": "", "note": ""}


class StudyOrderTests(unittest.TestCase):
    def test_full_schedule(self):
        entries = [{"id": f"{level}-{i}", "cefr": level}
                   for level, count in zip(atlas.LEVELS, (782, 1030, 1458, 2122, 1602, 273))
                   for i in range(count)]
        ordered = atlas.study_order(entries)
        self.assertEqual(ordered, atlas.study_order(entries[::-1]))
        self.assertCountEqual([e["id"] for e in ordered], [e["id"] for e in entries])
        expected = [
            (156, (5, 4, 3, 2, 1, 0)), (1, (2, 7, 3, 2, 1, 0)),
            (66, (0, 6, 5, 3, 1, 0)), (1, (0, 3, 8, 3, 1, 0)),
            (92, (0, 0, 7, 5, 2, 1)), (1, (0, 0, 5, 7, 2, 1)),
            (126, (0, 0, 0, 9, 5, 1)), (1, (0, 0, 0, 6, 8, 1)),
            (17, (0, 0, 0, 0, 12, 3)), (1, (0, 0, 0, 0, 13, 2)),
            (22, (0, 0, 0, 0, 15, 0)), (1, (0, 0, 0, 0, 7, 0)),
        ]
        batches = []
        for start in range(0, len(ordered), 15):
            counts = Counter(e["cefr"] for e in ordered[start:start + 15])
            batches.append(tuple(counts[level] for level in atlas.LEVELS))
        self.assertEqual(batches, [ratio for count, ratio in expected for _ in range(count)])

    def test_only_c2_remaining(self):
        entries = [{"id": str(i), "cefr": "C2"} for i in range(17)]
        self.assertEqual(len(atlas.study_order(entries)), 17)


class ContentTests(unittest.TestCase):
    def test_revisions_keep_ids_and_inflections_and_preserve_regional_names(self):
        rules = atlas.revision_rules()
        sample = entry()
        sample.update(id="fulfil", w="fulfil", ex=[{"en": "She fulfilled her promise and fulfils a role.", "zh": "译文"}],
                      fam=["fulfilment (n.)", "fulfilling (adj.)"])
        updated = atlas.revise_entry(sample, rules)
        self.assertEqual((updated["id"], updated["w"]), ("fulfil", "fulfill"))
        self.assertEqual(updated["ex"][0]["en"], "She fulfilled her promise and fulfills a role.")
        self.assertEqual(updated["fam"], ["fulfillment (n.)", "fulfilling (adj.)"])
        self.assertEqual(sample["w"], "fulfil")
        sample.update(id="whisky", w="whisky", col=["Scotch whisky｜苏格兰酒", "whiskies｜威士忌酒"])
        updated = atlas.revise_entry(sample, rules)
        self.assertEqual(updated["col"], ["Scotch whisky｜苏格兰酒", "whiskeys｜威士忌酒"])

    def test_changed_pronunciations_use_corrected_audio_and_omit_old_uk_recordings(self):
        sample = entry()
        sample.update(id="windscreen", w="windscreen")
        updated = atlas.revise_entry(sample, atlas.revision_rules())
        report = atlas.media_report(updated, 15, Path("unused"))
        by_kind = {item["kind"]: item for item in report}
        self.assertFalse(by_kind["uk"]["available"])
        self.assertTrue(by_kind["us"]["available"])
        self.assertIn("word-atlas-revisions", by_kind["us"]["source"])
        self.assertNotEqual(updated["uk"], "/ˈwɪndskriːn/")

    def test_study_plan_uses_fsrs_friendly_steps_and_suspends_leeches(self):
        default = {
            "1": {
                "id": 1, "name": "Default", "autoplay": True,
                "new": {"delays": [1, 10], "perDay": 20, "order": 1, "bury": False},
                "rev": {"perDay": 200},
                "lapse": {"delays": [10], "leechFails": 8, "leechAction": 1},
            }
        }
        decks = {str(atlas.DECK_ID): {"name": "Old", "conf": 1, "desc": "Old", "mod": 0}}
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("CREATE TABLE col(dconf TEXT, decks TEXT, conf TEXT)")
            connection.execute("INSERT INTO col VALUES(?,?,?)",
                               (json.dumps(default), json.dumps(decks), json.dumps({})))
            summary = atlas.configure_study_plan(connection.cursor())
            configs, updated_decks = connection.execute("SELECT dconf,decks FROM col").fetchone()
        preset = json.loads(configs)[str(atlas.CONFIG_ID)]
        self.assertEqual(summary["preset_id"], 1958430019)
        self.assertEqual(preset["id"], summary["preset_id"])
        self.assertEqual(preset["new"]["delays"], [10])
        self.assertEqual(preset["new"]["perDay"], 15)
        self.assertEqual(summary["new_cards_per_day"], 15)
        self.assertEqual(preset["lapse"]["delays"], [10])
        self.assertEqual(preset["lapse"]["leechFails"], 8)
        self.assertEqual(preset["lapse"]["leechAction"], 0)
        self.assertEqual(json.loads(configs)["1"], default["1"])
        self.assertEqual(json.loads(updated_decks)[str(atlas.DECK_ID)]["conf"], atlas.CONFIG_ID)
        self.assertEqual(summary["leech_action"], "suspend")

    def test_source_html_is_escaped_before_emphasis(self):
        result = atlas.highlighted('<script>test & tests</script>', "test")
        self.assertEqual(result, '&lt;script&gt;<mark>test</mark> &amp; tests&lt;/script&gt;')
        sample = entry()
        sample["senses"][0]["zh"] = '<img src="x" onerror="alert(1)">'
        self.assertNotIn("<img", atlas.build_fields(sample, {})["MeaningZH"])

    def test_optional_content_and_collocations(self):
        sample = entry()
        sample["col"] = ["test case｜测试用例", "plain expression"]
        fields = atlas.build_fields(sample, {})
        self.assertEqual(fields["Extra"], "")
        self.assertEqual(fields["MoreSenses"], "")
        self.assertEqual(fields["IELTSExampleEN"], "")
        self.assertIn("测试用例", fields["Collocations"])
        self.assertIn("plain expression", fields["Collocations"])

    def test_example_translations_use_native_collapsibles(self):
        back = (atlas.TEMPLATES / "back.html").read_text(encoding="utf-8")
        css = (atlas.TEMPLATES / "card.css").read_text(encoding="utf-8")
        self.assertEqual(back.count('<details class="atlas-translation">'), 2)
        self.assertIn('{{#ExampleZH}}<details class="atlas-translation">', back)
        self.assertIn('{{#IELTSExampleZH}}<details class="atlas-translation">', back)
        self.assertNotRegex(back, r'<details[^>]*\sopen(?:\s|>)')
        self.assertNotIn("<script", back.lower())
        self.assertIn(".atlas-translation[open]", css)
        self.assertRegex(css, r"\.atlas-translation summary \{[^}]*color: var\(--atlas-secondary\)")
        self.assertIn("prefers-reduced-motion: reduce", css)

    def test_selection_rejects_unknown_or_duplicate_ids(self):
        for ids in (["unknown"], ["test", "test"], []):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                atlas.select_entries([entry()], ids)

    def test_media_names_keep_accents_separate_and_missing_files_are_omitted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for accent in ("uk", "us"):
                folder = root / "source/audio" / accent
                folder.mkdir(parents=True)
                (folder / "test.mp3").write_bytes(accent.encode())
            output = root / "output"
            output.mkdir()
            fields, report = atlas.copy_media(entry(), 15, root / "source", output)
            self.assertEqual((output / "wa_test_uk.mp3").read_bytes(), b"uk")
            self.assertEqual((output / "wa_test_us.mp3").read_bytes(), b"us")
            self.assertNotEqual(fields["AudioUK"], fields["AudioUS"])
            self.assertEqual(fields["AudioExample"], "")
            self.assertEqual(sum(item["available"] for item in report), 2)
            undeclared, _ = atlas.copy_media(entry(), 0, root / "source", output)
            self.assertEqual(undeclared["AudioUK"], "")


GENANKI = Path("D:/me/genanki")
if not GENANKI.is_dir():
    GENANKI = SCRIPT.parents[2] / ".venv/atlas-build"
SOURCE = Path("D:/me/word-atlas-main")
FROM_EXPORT = not (SOURCE / "dist/atlas/index.json").is_file()
if FROM_EXPORT:
    SOURCE = SCRIPT.parents[2] / "apkg-generator/anki_export/word-atlas"


@unittest.skipUnless((GENANKI / "genanki/__init__.py").is_file()
                     and (not FROM_EXPORT or (SOURCE / "entries.json").is_file()),
                     "需要本地 genanki 及 Word Atlas 源仓库或完整导出目录")
class PackageTests(unittest.TestCase):
    def generate_selection(self, output, ids):
        return atlas.generate(SOURCE, GENANKI, output, ids, from_export=FROM_EXPORT)

    def test_revised_package_preserves_guids_and_omits_excluded_cards(self):
        ids = ["aeroplane", "airplane", "colour", "windscreen"]
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            report = self.generate_selection(output, ids)
            self.assertEqual(report["excluded_cards"], 1)
            with zipfile.ZipFile(report["package"]) as package:
                package.extract("collection.anki2", output)
                media = json.loads(package.read("media"))
                with closing(sqlite3.connect(output / "collection.anki2")) as db:
                    genanki, _ = atlas.load_genanki(GENANKI)
                    notes = db.execute("SELECT guid,flds,tags,queue FROM notes JOIN cards ON notes.id=cards.nid ORDER BY notes.id").fetchall()
                    self.assertEqual(len(notes), 3)
                    self.assertFalse(any(name.startswith("wa_aeroplane_") for name in media.values()))
                    for source_id, (guid, raw, tags, queue) in zip(ids[1:], notes):
                        fields = dict(zip(atlas.FIELDS, raw.split("\x1f")))
                        self.assertEqual(fields["SourceId"], source_id)
                        self.assertEqual(guid, genanki.guid_for("word-atlas:v1", source_id))
                        self.assertEqual(queue, 0)
                        self.assertNotIn("word_atlas::excluded", tags.split())
                        if source_id == "colour":
                            self.assertEqual(fields["Word"], "color")
                        if source_id == "windscreen":
                            self.assertEqual(fields["Word"], "windshield")
                            self.assertEqual(fields["AudioUK"], "")
                            self.assertIn("wa_windscreen_us", fields["AudioUS"])
                self.assertFalse(any(name.startswith("wa_windscreen_uk") for name in media.values()))

    def test_study_plan_upgrade_preserves_cards_notes_and_media(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            report = self.generate_selection(output, ["library", "sustainable"])
            package_path = Path(report["package"])
            with zipfile.ZipFile(package_path) as package:
                members = {name: package.read(name) for name in package.namelist()}
            database = output / "legacy.anki2"
            database.write_bytes(members["collection.anki2"])
            with closing(sqlite3.connect(database)) as connection:
                configs = json.loads(connection.execute("SELECT dconf FROM col").fetchone()[0])
                legacy = configs.pop(str(atlas.CONFIG_ID))
                legacy.update(id=1958430018, name="Word Atlas · 手动播放", newMix=0)
                legacy["new"].update(perDay=10, delays=[10, 300])
                configs[str(legacy["id"])] = legacy
                decks = json.loads(connection.execute("SELECT decks FROM col").fetchone()[0])
                decks[str(atlas.DECK_ID)].update(conf=legacy["id"], desc="旧描述")
                connection.execute("UPDATE col SET decks = ?, dconf = ?", (json.dumps(decks), json.dumps(configs)))
                connection.execute("UPDATE cards SET reps = 3, ivl = 5 WHERE id = (SELECT min(id) FROM cards)")
                connection.commit()
                before_notes = connection.execute("SELECT * FROM notes ORDER BY id").fetchall()
                before_cards = connection.execute("SELECT * FROM cards ORDER BY id").fetchall()
            members["collection.anki2"] = database.read_bytes()
            with zipfile.ZipFile(package_path, "w") as package:
                for name, content in members.items():
                    package.writestr(name, content)
            atlas.update_package_study_plan(package_path)
            with zipfile.ZipFile(package_path) as package:
                for name, content in members.items():
                    if name != "collection.anki2":
                        self.assertEqual(package.read(name), content)
                database.write_bytes(package.read("collection.anki2"))
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("SELECT * FROM notes ORDER BY id").fetchall(), before_notes)
                self.assertEqual(connection.execute("SELECT * FROM cards ORDER BY id").fetchall(), before_cards)
                decks, configs, collection = connection.execute("SELECT decks,dconf,conf FROM col").fetchone()
                preset = json.loads(configs)[str(atlas.CONFIG_ID)]
                self.assertEqual(json.loads(configs)[str(legacy["id"])], legacy)
                self.assertEqual(json.loads(decks)[str(atlas.DECK_ID)]["conf"], 1958430019)
                self.assertEqual(json.loads(decks)[str(atlas.DECK_ID)]["desc"], "")
                self.assertEqual(preset["name"], "Word Atlas")
                self.assertEqual(preset["new"]["delays"], [10])
                self.assertEqual(preset["lapse"]["delays"], [10])
                self.assertEqual(preset["lapse"]["leechFails"], 8)
                self.assertEqual(preset["lapse"]["leechAction"], 0)
                self.assertEqual(preset["newMix"], 1)
                self.assertEqual(preset["newGatherPriority"], 1)
                self.assertEqual(preset["newSortOrder"], 1)
                self.assertEqual(preset["new"]["perDay"], 15)
                self.assertEqual(preset["rev"]["perDay"], 9999)
                self.assertEqual(json.loads(collection)["newSpread"], 1)

    def test_full_mode_writes_mixed_positions(self):
        subset = [dict(entry(), id=f"{level}-{i}", cefr=level)
                  for level in atlas.LEVELS for i in range(10)]
        subset.append(dict(entry(), id="aeroplane"))
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            (source / "data").mkdir(parents=True)
            (source / "dist/atlas").mkdir(parents=True)
            (source / "dist/assets").mkdir(parents=True)
            (source / "data/word-atlas.json").write_text(json.dumps(subset), encoding="utf-8")
            (source / "dist/atlas/index.json").write_text('{"words":[]}', encoding="utf-8")
            (source / "dist/assets/fraunces-latin-opsz-normal-test.woff2").write_bytes(b"font")
            shutil.copy2(SOURCE / "CONTENT_LICENSE.md", source / "CONTENT_LICENSE.md")
            output = Path(temporary) / "full"
            report = atlas.generate(source, GENANKI, output)
            self.assertEqual(report["deck_name"], "Word Atlas")
            self.assertEqual(report["mode"], "full")
            self.assertEqual((report["notes"], report["cards"]), (60, 60))
            with zipfile.ZipFile(report["package"]) as package:
                package.extract("collection.anki2", output)
            with closing(sqlite3.connect(output / "collection.anki2")) as db:
                rows = db.execute("SELECT c.due,n.flds FROM cards c JOIN notes n ON n.id=c.nid "
                                  "WHERE c.queue=0 ORDER BY c.due").fetchall()
            self.assertEqual([due for due, _ in rows], list(range(1, 61)))
            ids = [raw.split("\x1f")[-1] for _, raw in rows]
            self.assertEqual(ids, report["entry_ids"])
            self.assertEqual(Counter(word.split("-")[0] for word in ids[:15]),
                             {"A1": 5, "A2": 4, "B1": 3, "B2": 2, "C1": 1})

    def test_real_package_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            report = self.generate_selection(output, list(TEST_IDS))
            self.assertEqual((report["notes"], report["cards"]), (10, 10))
            with zipfile.ZipFile(report["package"]) as package:
                self.assertIsNone(package.testzip())
                media = json.loads(package.read("media"))
                self.assertEqual(len(set(media.values())), len(media))
                self.assertEqual(len(media), report["media_count"])
                package.extract("collection.anki2", output)
                media_by_name = {name: package.read(key) for key, name in media.items()}
                with closing(sqlite3.connect(output / "collection.anki2")) as connection:
                    self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                    self.assertEqual(connection.execute("SELECT count(*) FROM notes").fetchone()[0], 10)
                    self.assertEqual(connection.execute("SELECT ord, count(*) FROM cards GROUP BY ord").fetchall(), [(0, 10)])
                    model = json.loads(connection.execute("SELECT models FROM col").fetchone()[0])[str(atlas.MODEL_ID)]
                    self.assertEqual([(t["name"], t["ord"]) for t in model["tmpls"]], [("英→中 · 词义回忆", 0)])
                    rows = connection.execute("SELECT guid, flds FROM notes ORDER BY id").fetchall()
                    genanki, chevron = atlas.load_genanki(GENANKI)
                    for (guid, raw), word_id in zip(rows, TEST_IDS):
                        self.assertEqual(guid, genanki.guid_for("word-atlas:v1", word_id))
                        for match in re.finditer(r'\[sound:([^\]]+)\]', raw):
                            self.assertIn(match.group(1), media_by_name)
                        fields = dict(zip(atlas.FIELDS, raw.split("\x1f")))
                        front = render_anki_template(model["tmpls"][0]["qfmt"], fields, chevron)
                        back = render_anki_template(model["tmpls"][0]["afmt"], fields, chevron)
                        self.assertIn(fields["Word"], front)
                        self.assertNotIn(fields["MeaningZH"], front)
                        self.assertNotIn("<img", front)
                        self.assertIn(html.unescape(fields["MeaningZH"]), html.unescape(back))
                        self.assertNotIn("<img", back)
                    models, configs, decks = connection.execute("SELECT models, dconf, decks FROM col").fetchone()
                    model = json.loads(models)[str(atlas.MODEL_ID)]
                    self.assertEqual(len(model["tmpls"]), 1)
                    self.assertEqual([field["name"] for field in model["flds"]], list(atlas.FIELDS))
                    self.assertEqual(json.loads(decks)[str(atlas.DECK_ID)]["conf"], atlas.CONFIG_ID)
                    self.assertNotIn("1958430018", json.loads(configs))
                    self.assertEqual(report["study_plan"]["preset_id"], atlas.CONFIG_ID)
                    self.assertFalse(json.loads(configs)[str(atlas.CONFIG_ID)]["autoplay"])
                    self.assertEqual(json.loads(configs)[str(atlas.CONFIG_ID)]["name"], "Word Atlas")
                    self.assertEqual(json.loads(configs)[str(atlas.CONFIG_ID)]["new"]["delays"], [10])
                    self.assertEqual(json.loads(configs)[str(atlas.CONFIG_ID)]["lapse"]["delays"], [10])
                    self.assertEqual(json.loads(configs)[str(atlas.CONFIG_ID)]["lapse"]["leechFails"], 8)
                    self.assertEqual(json.loads(configs)[str(atlas.CONFIG_ID)]["lapse"]["leechAction"], 0)
                    self.assertEqual(json.loads(decks)[str(atlas.DECK_ID)]["desc"], "")
                    self.assertTrue(json.loads(configs)["1"]["autoplay"])
                self.assertNotEqual(media_by_name["wa_sustainable_uk.mp3"], media_by_name["wa_sustainable_us.mp3"])
                self.assertIn("wa_library_ex2.mp3", media_by_name)
                self.assertNotIn("wa_sustainable_ex2.mp3", media_by_name)

if __name__ == "__main__":
    unittest.main()

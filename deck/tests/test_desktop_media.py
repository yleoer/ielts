"""Desktop export contracts: SourceId, variants, missing and stale media."""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from export_desktop_media import export as export_versioned, repack

VERSION = "2026.11.19"


def export(source, output):
    return export_versioned(source, output, VERSION)


class DesktopMediaTests(unittest.TestCase):
    def contents(self):
        with zipfile.ZipFile(self.output / "cijian-media.zip") as package:
            return {name: package.read(name) for name in package.namelist()}

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.output = self.root / "media"
        (self.source / "data").mkdir(parents=True)
        (self.source / "dist/atlas").mkdir(parents=True)
        (self.source / "data/word-atlas.json").write_text(
            json.dumps([{"id": "library"}, {"id": "missing"}]), encoding="utf-8")
        (self.source / "dist/atlas/index.json").write_text(
            json.dumps({"words": [["library", 15], ["missing", 0]]}), encoding="utf-8")
        (self.source / "CONTENT_LICENSE.md").write_text("Word Atlas — CC BY 4.0", encoding="utf-8")

    def media(self, folder, name, body):
        path = self.source / "dist/atlas" / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        return path

    def test_exports_only_word_pronunciations_reproducibly(self):
        expected = {"audio_uk": b"uk", "audio_us": b"us"}
        for folder, ext, kind in (("img", ".webp", "illustration"), ("audio/uk", ".mp3", "audio_uk"),
                                  ("audio/us", ".mp3", "audio_us"), ("audio/ex", ".mp3", "audio_example"),
                                  ("audio/ex2", ".mp3", "audio_ielts")):
            self.media(folder, "library" + ext, expected.get(kind, b"excluded"))
        # A file that is not declared by the index must not be bundled.
        self.media("audio/uk", "missing.mp3", b"undeclared")
        report = export(self.source, self.output)
        manifest_bytes = self.contents()["manifest.json"]
        manifest = json.loads(manifest_bytes)
        self.assertEqual((manifest["format"], manifest["version"]), (1, VERSION))
        self.assertEqual(manifest["words"]["missing"], {})
        self.assertEqual(report["files"], 2)
        contents = self.contents()
        self.assertEqual(set(manifest["words"]["library"]), set(expected))
        self.assertEqual({name for name in contents if name.startswith("wa_")},
                         {"wa_library_uk.mp3", "wa_library_us.mp3"})
        for kind, item in manifest["words"]["library"].items():
            self.assertEqual(contents[item["file"]], expected[kind])
            self.assertEqual(set(item), {"file"})
        self.assertNotIn("sha256", report)
        self.assertEqual(len({item["file"] for item in manifest["words"]["library"].values()}), 2)
        self.assertEqual(contents["CONTENT_LICENSE.md"],
                         (self.source / "CONTENT_LICENSE.md").read_bytes())
        self.assertIn("Word Atlas contributors", contents["ATTRIBUTION.txt"].decode("utf-8"))
        self.assertNotIn(b"excluded", b"".join(contents.values()), "images and example audio stay out")
        export(self.source, self.output)
        self.assertEqual(self.contents()["manifest.json"], manifest_bytes)
        second = self.root / "second"
        export(self.source, second)
        self.assertEqual((second / "cijian-media.zip").read_bytes(), (self.output / "cijian-media.zip").read_bytes())

    def test_refresh_repairs_changed_and_corrupt_files(self):
        source = self.media("audio/uk", "library.mp3", b"old")
        export(self.source, self.output)
        target = self.output / "cijian-media.zip"
        target.write_bytes(b"corrupt")
        export(self.source, self.output)
        self.assertEqual(self.contents()["wa_library_uk.mp3"], b"old")
        source.write_bytes(b"updated")
        export(self.source, self.output)
        self.assertEqual(self.contents()["wa_library_uk.mp3"], b"updated")
        item = json.loads(self.contents()["manifest.json"])["words"]["library"]["audio_uk"]
        self.assertEqual(item, {"file": "wa_library_uk.mp3"})

    def test_refresh_replaces_obsolete_entries_and_keeps_unrelated_files(self):
        source = self.media("audio/uk", "library.mp3", b"old")
        export(self.source, self.output)
        (self.output / "keep.txt").write_bytes(b"unrelated")
        source.unlink()
        self.media("audio/us", "library.mp3", b"new")
        export(self.source, self.output)
        self.assertEqual({k: v for k, v in self.contents().items() if k.startswith("wa_")}, {"wa_library_us.mp3": b"new"})
        self.assertEqual((self.output / "keep.txt").read_bytes(), b"unrelated")
        self.assertEqual(set(json.loads(self.contents()["manifest.json"])["words"]["library"]), {"audio_us"})

    def test_failed_assembly_preserves_previous_export(self):
        self.media("audio/uk", "library.mp3", b"old")
        export(self.source, self.output)
        before = {p.name: p.read_bytes() for p in self.output.iterdir()}
        (self.source / "CONTENT_LICENSE.md").unlink()
        with self.assertRaises(OSError):
            export(self.source, self.output)
        self.assertEqual({p.name: p.read_bytes() for p in self.output.iterdir()}, before)


    def test_repack_sets_the_version_and_keeps_only_pronunciations_of_older_packs(self):
        self.media("audio/uk", "library.mp3", b"uk")
        export(self.source, self.output)
        original = self.contents()
        # Packs made before 2026.11.30 also carried an image per word.
        older = self.root / "older.zip"
        manifest = json.loads(original["manifest.json"])
        manifest["words"]["library"]["illustration"] = {"file": "wa_library_img.webp"}
        with zipfile.ZipFile(older, "w") as package:
            for name, body in original.items():
                package.writestr(name, json.dumps(manifest) if name == "manifest.json" else body)
            package.writestr("wa_library_img.webp", b"picture")
            package.writestr("ATTRIBUTION.txt", b"Original illustrations preserved")
        repacked = self.root / "repacked"
        report = repack(older, repacked, "2026.12.1")
        self.assertEqual((report["version"], report["previous_version"], report["files"], report["dropped_files"]),
                         ("2026.12.1", VERSION, 1, 1))
        with zipfile.ZipFile(repacked / "cijian-media.zip") as package:
            contents = {name: package.read(name) for name in package.namelist()}
        manifest = json.loads(contents.pop("manifest.json"))
        self.assertEqual(manifest, {**json.loads(original.pop("manifest.json")), "version": "2026.12.1"})
        self.assertEqual(contents, original)
        # Repacking in place reads the old ZIP before replacing it.
        repack(repacked / "cijian-media.zip", repacked, "2026.12.2")
        with zipfile.ZipFile(repacked / "cijian-media.zip") as package:
            self.assertEqual(json.loads(package.read("manifest.json"))["version"], "2026.12.2")

    def test_versions_must_be_dotted_numbers(self):
        self.media("audio/uk", "library.mp3", b"uk")
        for version in ("2026-11-19", "v1", "2026..1", ""):
            with self.assertRaises(ValueError):
                export_versioned(self.source, self.output, version)
        self.assertFalse((self.output / "cijian-media.zip").exists())


if __name__ == "__main__":
    unittest.main()

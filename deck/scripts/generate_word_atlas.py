"""Build the complete offline Word Atlas Anki deck."""
from __future__ import annotations

import argparse
import copy
import hashlib
import html
import importlib
import json
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates" / "word-atlas"
TOPICS = {
    "education": "教育", "work": "工作", "technology": "科技", "science": "科学",
    "environment": "环境", "health": "健康", "society": "社会", "government": "政府",
    "economy": "经济", "media": "媒体", "arts": "艺术", "travel": "旅行",
    "city": "城市", "nature": "自然", "daily": "日常", "emotion": "情绪",
    "thinking": "思维", "sport": "运动", "history": "历史",
}
FIELDS = (
    "Word", "UK", "US", "PartOfSpeech", "MeaningZH", "MeaningEN", "MoreSenses",
    "ExampleEN", "ExampleZH", "IELTSExampleEN", "IELTSExampleZH", "Collocations",
    "Tip", "Extra", "CEFR", "Topic", "AudioUK", "AudioUS",
    "AudioExample", "AudioIELTS", "SourceId",
)
MODEL_ID = 1548670924
DECK_ID = 1958430017
# Anki may reuse the old 10-card preset (1958430018) when importing by ID.
CONFIG_ID = 1958430019
NEW_PER_DAY = 15
LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")
QUOTAS = (
    (5, 4, 3, 2, 1, 0),
    (0, 6, 5, 3, 1, 0),
    (0, 0, 7, 5, 2, 1),
    (0, 0, 0, 9, 5, 1),
    (0, 0, 0, 0, 12, 3),
    (0, 0, 0, 0, 0, 15),
)
SHUFFLE_SEED = 20261230
LEARNING_STEPS_MINUTES = [10]
RELEARNING_STEPS_MINUTES = [10]
LEECH_THRESHOLD = 8
LEECH_ACTION = 0  # Suspend the card after tagging it as a leech.
STUDY_TIMES = {"morning": "07:00", "afternoon_commute": "17:00", "bedtime": "23:00"}
MEDIA_SPECS = (
    ("AudioUK", "audio/uk", ".mp3", 2, "uk"),
    ("AudioUS", "audio/us", ".mp3", 4, "us"),
    ("AudioExample", "audio/ex", ".mp3", 8, "ex"),
    # ex2 is present in this build, but absent from docs/dataset.md.
    ("AudioIELTS", "audio/ex2", ".mp3", None, "ex2"),
)
REVISIONS = ROOT / "data/word-atlas-revisions/revisions.json"


def revision_rules() -> dict:
    return json.loads(REVISIONS.read_text(encoding="utf-8"))


def revise_entry(entry: dict, rules: dict) -> dict:
    """Apply personal spelling choices without changing the upstream stable id."""
    result = copy.deepcopy(entry)
    source_id = entry["id"]
    if excluded := rules["excluded"].get(source_id):
        result["_excluded_for"] = excluded["canonical_id"]
    if not (rule := rules["rewrites"].get(source_id)):
        return result
    if entry.get("w") != rule["from"]:
        raise ValueError(f"{source_id} 的源词头已变化，请重新核对修订表。")
    old, new = rule["from"], rule["word"]
    forms = {old: new, **rule.get("forms", {})}
    # Keep already-correct doubled-l inflections: enrol -> enroll, enrolled -> enrolled.
    if new == old + "l":
        forms.update({old + suffix: new + suffix for suffix in ("s", "ment", "ments")})
        pattern = re.compile(r"(?<![A-Za-z])(?:" + "|".join(map(re.escape, sorted(forms, key=len, reverse=True))) + r")(?![A-Za-z])", re.I)
    else:
        pattern = re.compile(r"(?<![A-Za-z])(?:" + "|".join(map(re.escape, sorted(forms, key=len, reverse=True))) + r")[A-Za-z]*", re.I)

    def replace_text(text: str) -> str:
        def replace(match):
            token = match.group()
            if old == "whisky" and re.search(r"Scotch\s+$", text[:match.start()], re.I):
                return token
            key = next(key for key in sorted(forms, key=len, reverse=True) if token.lower().startswith(key.lower()))
            replacement = forms[key] + token[len(key):]
            return replacement.upper() if token.isupper() else replacement.capitalize() if token[0].isupper() else replacement
        return pattern.sub(replace, text)

    for sense in result.get("senses", []):
        sense["en"] = replace_text(sense["en"])
    for example in result.get("ex", []):
        example["en"] = replace_text(example["en"])
    for key in ("col", "fam", "syn", "ant"):
        result[key] = [replace_text(value) for value in result.get(key, [])]
    result.update(w=new, tip=rule["tip"])
    for key in ("uk", "us"):
        if key in rule:
            result[key] = rule[key]
    result["_media_overrides"] = {kind: str(REVISIONS.parent / path) if path else None
                                  for kind, path in rule.get("media", {}).items()}
    return result


def study_plan_summary(deck_name: str) -> dict:
    return {"preset_id": CONFIG_ID, "preset_name": deck_name, "study_times": STUDY_TIMES.copy(),
            "learning_steps": "10m", "learning_steps_minutes": LEARNING_STEPS_MINUTES.copy(),
            "relearning_steps": "10m", "relearning_steps_minutes": RELEARNING_STEPS_MINUTES.copy(),
            "leech_threshold": LEECH_THRESHOLD, "leech_action": "suspend",
            "reviews_before_new": True, "new_cards_per_day": NEW_PER_DAY, "review_limit": 9999,
            "description": "", "autoplay": False}


def configure_study_plan(cursor, deck_name: str = "Word Atlas") -> dict:
    """Set a deck-specific plan; preserve the collection's default preset."""
    configs = json.loads(cursor.execute("SELECT dconf FROM col").fetchone()[0])
    preset = copy.deepcopy(configs.get(str(CONFIG_ID), configs["1"]))
    preset.update({"id": CONFIG_ID, "name": deck_name, "autoplay": False,
                   "newMix": 1, "newGatherPriority": 1, "newSortOrder": 1,
                   "mod": int(time.time())})
    preset["new"].update({"delays": LEARNING_STEPS_MINUTES.copy(), "perDay": NEW_PER_DAY,
                          "order": 1, "bury": True})
    preset.setdefault("lapse", {}).update({"delays": RELEARNING_STEPS_MINUTES.copy(),
                                            "leechFails": LEECH_THRESHOLD,
                                            "leechAction": LEECH_ACTION})
    # This is a ceiling, not a daily target: do not hide due old cards before new cards.
    preset["rev"]["perDay"] = 9999
    configs[str(CONFIG_ID)] = preset
    cursor.execute("UPDATE col SET dconf = ?", (json.dumps(configs),))
    decks = json.loads(cursor.execute("SELECT decks FROM col").fetchone()[0])
    deck = decks[str(DECK_ID)]
    deck.update({"name": deck_name, "conf": CONFIG_ID, "desc": "", "mod": int(time.time())})
    cursor.execute("UPDATE col SET decks = ?", (json.dumps(decks),))
    collection = json.loads(cursor.execute("SELECT conf FROM col").fetchone()[0])
    collection["newSpread"] = 1  # Legacy scheduler: new cards after reviews.
    cursor.execute("UPDATE col SET conf = ?", (json.dumps(collection),))
    return study_plan_summary(deck_name)


def escaped(value: object) -> str:
    return html.escape(str(value), quote=True)


def highlighted(text: str, word: str) -> str:
    """Escape source text before adding markup around exact headword matches."""
    pattern = re.compile(r"(?<!\w)(" + re.escape(word) + r")(?!\w)", re.IGNORECASE)
    parts = pattern.split(text)
    return "".join(f"<mark>{escaped(part)}</mark>" if i % 2 else escaped(part)
                   for i, part in enumerate(parts))


def load_source(source: Path) -> tuple[list[dict], dict]:
    entries = json.loads((source / "data/word-atlas.json").read_text(encoding="utf-8"))
    index = json.loads((source / "dist/atlas/index.json").read_text(encoding="utf-8"))
    ids = [entry["id"] for entry in entries]
    if len(ids) != len(set(ids)):
        raise ValueError("词库 id 不唯一，无法生成稳定的 Anki 笔记。")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", item) for item in ids):
        raise ValueError("词条 id 含不支持的媒体文件名字符。")
    rules = revision_rules()
    return [revise_entry(entry, rules) for entry in entries], index


def select_entries(entries: list[dict], ids: list[str]) -> list[dict]:
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("请指定至少一个词，且不能重复。")
    lookup = {entry["id"]: entry for entry in entries}
    missing = [item for item in ids if item not in lookup]
    if missing:
        raise ValueError("词库中不存在这些 id：" + ", ".join(missing))
    return [lookup[item] for item in ids]


def study_order(entries: list[dict]) -> list[dict]:
    """Precompute consecutive batches so mobile clients only need ascending positions."""
    rng = random.Random(SHUFFLE_SEED)
    pools = {level: [] for level in LEVELS}
    for entry in entries:
        pools[entry["cefr"]].append(entry)
    for pool in pools.values():
        pool.sort(key=lambda entry: entry["id"])
        rng.shuffle(pool)

    ordered = []
    for level, quotas in zip(LEVELS, QUOTAS):
        while pools[level]:
            batch = []
            for pool, quota in zip(pools.values(), quotas):
                batch.extend(pool.pop() for _ in range(min(quota, len(pool))))
            # On a transition day, give spare places to the lowest remaining level.
            for pool in pools.values():
                batch.extend(pool.pop() for _ in range(min(NEW_PER_DAY - len(batch), len(pool))))
            rng.shuffle(batch)
            ordered.extend(batch)
    return ordered


def media_report(entry: dict, flags: int, atlas: Path) -> list[dict]:
    """Shared media selection and filenames for Anki and desktop exports."""
    report = []
    for _, folder, extension, bit, kind in MEDIA_SPECS:
        original = atlas / folder / (entry["id"] + extension)
        declared = bool(flags & bit) if bit is not None else None
        available = original.is_file() and (declared is not False)
        revised = kind in entry.get("_media_overrides", {})
        if revised:
            override = entry["_media_overrides"][kind]
            available = override is not None
            if available:
                original = Path(override)
                if not original.is_file():
                    raise FileNotFoundError(f"缺少修订录音：{original}")
                extension = original.suffix
        filename = f"wa_{entry['id']}_{kind}{'_revised' if revised else ''}{extension}"
        report.append({"kind": kind, "declared": declared, "available": available,
                       "source": original.as_posix(), "filename": filename if available else None})
    return report


def audio_fields(report: list[dict]) -> dict[str, str]:
    files = {item["kind"]: item["filename"] for item in report}
    return {field: f"[sound:{files[kind]}]" if files[kind] else ""
            for field, _, _, _, kind in MEDIA_SPECS}


def copy_media(entry: dict, flags: int, atlas: Path, output: Path) -> tuple[dict, list[dict]]:
    """Anki flattens filenames: UK, US and examples must have distinct basenames."""
    report = media_report(entry, flags, atlas)
    for item in report:
        if item["available"]:
            shutil.copy2(item["source"], output / item["filename"])
    return audio_fields(report), report


def load_export(source: Path) -> tuple[list[dict], dict]:
    """Reuse previously revised entries and their flat audio files, without old templates."""
    entries = json.loads((source / "entries.json").read_text(encoding="utf-8"))
    report = json.loads((source / "build-report.json").read_text(encoding="utf-8"))
    kinds = {spec[-1] for spec in MEDIA_SPECS}
    audio = {}
    for row in report["media"]:
        items = [item for item in row["media"] if item["kind"] in kinds]
        audio[row["id"]] = items
    return entries, audio


def build_fields(entry: dict, media: dict) -> dict[str, str]:
    senses = entry.get("senses", [])
    if not senses or not entry.get("w") or not senses[0].get("zh"):
        raise ValueError(f"{entry['id']} 缺少词头或核心义项。")
    primary = senses[0]
    examples = entry.get("ex", [])
    extra = []
    for key, label in (("fam", "词族"), ("syn", "近义词"), ("ant", "反义词")):
        if entry.get(key):
            extra.append(f"<section><h3>{label}</h3><p>{' · '.join(escaped(x) for x in entry[key])}</p></section>")
    if entry.get("note"):
        extra.append(f'<section><h3>补充说明</h3><p>{escaped(entry["note"])}</p></section>')
    more_senses = "".join(
        f'<div class="atlas-sense"><span class="atlas-pos">{escaped(s["pos"])}</span> '
        f'{escaped(s["zh"])}<p lang="en">{escaped(s["en"])}</p></div>'
        for s in senses[1:]
    )
    collocations = []
    for item in entry.get("col", []):
        en, separator, zh = item.partition("｜")
        translation = f"<small>{escaped(zh)}</small>" if separator else ""
        collocations.append(f'<li><span lang="en">{escaped(en)}</span>{translation}</li>')
    result = {name: "" for name in FIELDS}
    result.update({
        "Word": escaped(entry["w"]), "UK": escaped(entry.get("uk", "")),
        "US": escaped(entry.get("us", "")), "PartOfSpeech": escaped(primary["pos"]),
        "MeaningZH": escaped(primary["zh"]), "MeaningEN": escaped(primary["en"]),
        "MoreSenses": more_senses, "Collocations": "".join(collocations),
        "Tip": escaped(entry.get("tip", "")), "Extra": "".join(extra),
        "CEFR": escaped(entry["cefr"]), "Topic": escaped(TOPICS.get(entry["topic"], entry["topic"])),
        "SourceId": escaped(entry["id"]), **media,
    })
    for index, en_key, zh_key in ((0, "ExampleEN", "ExampleZH"), (1, "IELTSExampleEN", "IELTSExampleZH")):
        if len(examples) > index:
            result[en_key] = highlighted(examples[index]["en"], entry["w"])
            result[zh_key] = escaped(examples[index].get("zh", ""))
    return result


def load_genanki(path: Path):
    if not (path / "genanki/__init__.py").is_file():
        raise ValueError(f"找不到 genanki 源码：{path}")
    sys.path.insert(0, str(path))
    try:
        genanki = importlib.import_module("genanki")
        chevron = importlib.import_module("chevron")
    except ImportError as error:
        raise ValueError("缺少 genanki 依赖，请安装 deck/requirements-word-atlas.txt。") from error
    if not Path(genanki.__file__).resolve().is_relative_to(path.resolve()):
        raise ValueError("当前 Python 已加载其他位置的 genanki，请在独立进程运行本脚本。")
    return genanki, chevron


def write_package(genanki, model, notes: list, media: list[Path], target: Path,
                  deck_name: str = "Word Atlas") -> None:
    class AtlasDeck(genanki.Deck):
        def to_json(self):
            result = super().to_json()
            result["conf"] = CONFIG_ID
            return result

    class AtlasPackage(genanki.Package):
        def write_to_db(self, cursor, timestamp, id_gen):
            super().write_to_db(cursor, timestamp, id_gen)
            configure_study_plan(cursor, deck_name)

    deck = AtlasDeck(DECK_ID, deck_name, description="")
    for note in notes:
        deck.add_note(note)
    AtlasPackage(deck, media_files=[str(path) for path in media]).write_to_file(str(target))


def update_package_study_plan(package_path: Path, deck_name: str = "Word Atlas") -> dict:
    """Rewrite the collection metadata while copying other archive members unchanged."""
    package_path = package_path.resolve()
    with tempfile.TemporaryDirectory(prefix="word-atlas-plan-", dir=package_path.parent) as temporary:
        database = Path(temporary) / "collection.anki2"
        updated = Path(temporary) / "updated.apkg"
        with zipfile.ZipFile(package_path) as original:
            database.write_bytes(original.read("collection.anki2"))
            with closing(sqlite3.connect(database)) as connection:
                plan = configure_study_plan(connection.cursor(), deck_name)
                connection.commit()
            with zipfile.ZipFile(updated, "w", allowZip64=True) as result:
                for item in original.infolist():
                    if item.filename == "collection.anki2":
                        result.writestr(copy.copy(item), database.read_bytes())
                    else:
                        with original.open(item) as src, result.open(copy.copy(item), "w") as dst:
                            shutil.copyfileobj(src, dst, length=1024 * 1024)
        updated.replace(package_path)
    return {"study_plan": plan}


def generate(source: Path, genanki_source: Path, output: Path, ids: list[str] | None = None,
             deck_name: str | None = None, *, from_export: bool = False) -> dict:
    source, genanki_source, output = source.resolve(), genanki_source.resolve(), output.resolve()
    if output == source or source.is_relative_to(output) or output.is_relative_to(source):
        raise ValueError("输出目录必须位于 Word Atlas 源仓库之外。")
    if from_export:
        all_entries, cached_audio = load_export(source)
        fonts = [source / "_wa_fraunces.woff2"]
    else:
        all_entries, index = load_source(source)
        flags_by_id = {row[0]: row[-1] for row in index["words"]}
        fonts = sorted((source / "dist/assets").glob("fraunces-latin-opsz-normal-*.woff2"))
    selected = all_entries if ids is None else select_entries(all_entries, ids)
    excluded = revision_rules()["excluded"]
    entries = [e for e in selected if e["id"] not in excluded and not e.get("_excluded_for")]
    if ids is None:
        entries = study_order(entries)
    if not entries:
        raise ValueError("词库为空。")
    deck_name = deck_name or "Word Atlas"
    genanki, _ = load_genanki(genanki_source)
    templates = {name: (TEMPLATES / f"{name}.html").read_text(encoding="utf-8")
                 for name in ("front", "back")}
    css = (TEMPLATES / "card.css").read_text(encoding="utf-8")
    model = genanki.Model(MODEL_ID, "Word Atlas IELTS · 词义与表达 v1",
                          fields=[{"name": name} for name in FIELDS], css=css,
                          templates=[{"name": "英→中 · 词义回忆", "qfmt": templates["front"], "afmt": templates["back"]}])
    if not fonts:
        raise ValueError("dist/assets 中缺少 Fraunces Latin WOFF2 字体，请先构建源项目。")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fonts[0], output / "_wa_fraunces.woff2")
    shutil.copy2(TEMPLATES / "FONT-LICENSE.txt", output / "_wa_font_license.txt")
    shutil.copy2(source / "CONTENT_LICENSE.md", output / "CONTENT_LICENSE.md")
    # Include the licence both inside the package and beside the exported file.
    shutil.copy2(source / "CONTENT_LICENSE.md", output / "_wa_content_license.txt")
    notes, media_report = [], []
    package_media = [output / "_wa_fraunces.woff2", output / "_wa_font_license.txt", output / "_wa_content_license.txt"]
    for position, entry in enumerate(entries, 1):
        if from_export:
            report = cached_audio[entry["id"]]
            for item in report:
                if item["available"]:
                    path = source / item["filename"]
                    if not path.is_file():
                        raise FileNotFoundError(f"导出目录缺少音频：{path}")
                    item["source"] = path.as_posix()
            media = audio_fields(report)
        else:
            media, report = copy_media(entry, flags_by_id.get(entry["id"], 0), source / "dist/atlas", output)
        fields = build_fields(entry, media)
        media_dir = source if from_export else output
        package_media.extend(media_dir / item["filename"] for item in report if item["available"])
        tags = ["word_atlas", f"topic::{entry['topic']}", f"cefr::{entry['cefr']}"]
        note = genanki.Note(model=model, fields=[fields[name] for name in FIELDS],
                                  due=position,
                                  guid=genanki.guid_for("word-atlas:v1", entry["id"]),
                                  tags=tags)
        notes.append(note)
        media_report.append({"id": entry["id"], "media": report})
        if position % 500 == 0 or position == len(entries):
            print(f"整理词条与媒体：{position:,}/{len(entries):,}", flush=True)
    package_name = "Word Atlas.apkg"
    print(f"打包 {len(notes):,} 条笔记、{len(package_media):,} 个媒体/授权文件……", flush=True)
    write_package(genanki, model, notes, package_media, output / package_name, deck_name)
    shutil.copy2(TEMPLATES / "card.css", output / "card.css")
    (output / "entries.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {"source": source.as_posix(), "source_count": len(all_entries), "mode": "full" if ids is None else "selection",
              "from_export": from_export, "deck_name": deck_name, "entry_ids": [e["id"] for e in entries],
              "cefr_counts": dict(Counter(e["cefr"] for e in entries)),
              "notes": len(notes), "cards": len(notes),
              "excluded_cards": len(selected) - len(entries),
              "media_count": len(package_media), "genanki_source": str(Path(genanki.__file__).parent),
              "package": str(output / package_name), "media": media_report,
              "media_counts_by_kind": dict(Counter(item["kind"] for row in media_report for item in row["media"] if item["available"])),
              "package_bytes": (output / package_name).stat().st_size,
              "content_changes": "Personal spelling revisions; duplicate variants omitted; four word pronunciations and their examples replaced with en-US speech."}
    if ids is None:
        report["new_card_order"] = {"levels": LEVELS, "quotas": QUOTAS, "seed": SHUFFLE_SEED}
    report["study_plan"] = study_plan_summary(deck_name)
    (output / "build-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_checksum(output / package_name)
    return report


def write_checksum(package_path: Path) -> None:
    with package_path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    package_path.with_suffix(".apkg.sha256").write_text(f"{digest}  {package_path.name}\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("D:/me/word-atlas-main"))
    parser.add_argument("--from-export", type=Path, help="复用已有导出目录的修订词条、音频、字体和许可")
    parser.add_argument("--genanki-source", type=Path, default=Path("D:/me/genanki"))
    parser.add_argument("--output", type=Path, default=ROOT / "anki_export/word-atlas", help="完整牌组输出目录")
    parser.add_argument("--all", action="store_true", help="兼容原命令；默认即生成完整词库")
    parser.add_argument("--deck-name", default="Word Atlas", help="牌组名称，默认为 Word Atlas")
    parser.add_argument("--update-study-plan", action="store_true", help="仅更新输出目录已有 APKG 的学习计划、选项名称与描述")
    args = parser.parse_args()
    try:
        if args.update_study_plan:
            package_path = args.output / "Word Atlas.apkg"
            result = update_package_study_plan(package_path, args.deck_name)
            report_path = args.output / "build-report.json"
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
            report.update(result)
            report.update({"deck_name": args.deck_name, "package": str(package_path.resolve()),
                           "package_bytes": package_path.stat().st_size})
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            write_checksum(package_path)
            print(json.dumps({"package": str(package_path), **result}, ensure_ascii=False, indent=2))
            return
        report = generate(args.from_export or args.source, args.genanki_source, args.output,
                          deck_name=args.deck_name, from_export=args.from_export is not None)
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f"生成失败：{error}\n")
    print(json.dumps({key: report[key] for key in ("deck_name", "source_count", "notes", "cards", "media_count", "media_counts_by_kind", "package_bytes", "package")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

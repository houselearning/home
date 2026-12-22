#!/usr/bin/env python3
"""Build a grade-grouped inventory of lesson video sources and placeholders."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import Request, urlopen

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo


WORKSPACE = Path(__file__).resolve().parents[2]
REPOSITORIES = ("houselearning-home", "alert-autofix-95")
SUBJECTS = ("math", "science")
GRADE_FOLDERS = {"k": "Kindergarten", **{f"grade{number}": f"Grade {number}" for number in range(1, 13)}}
GRADE_ORDER = ["k", *[f"grade{number}" for number in range(1, 13)], "ungraded"]
GRADE_LABELS = {**GRADE_FOLDERS, "ungraded": "Ungraded / Interactive"}
VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
YOUTUBE_MAP_PATTERN = re.compile(r"['\"]([^'\"]+)['\"]\s*:\s*['\"]([A-Za-z0-9_-]{11})['\"]")
SHELL_MAPS = {
    "upper-grade-shell.js": "videoByLesson",
    "lesson-shell.js": "grade6VideoByLesson",
    "science-shell.js": "scienceVideoByLesson",
}
HEADERS = [
    "Repository",
    "Subject",
    "Lesson",
    "Lesson route",
    "Video source(s)",
    "Video ID(s)",
    "Source availability check",
    "Player playback check",
    "Notes",
]
STATUS_COLORS = {
    "Available (oEmbed)": "D9EAD3",
    "Engine demo available": "D9EAD3",
    "Mixed availability": "FCE5CD",
    "Unavailable (oEmbed)": "F4CCCC",
    "Check inconclusive": "FCE5CD",
    "Local asset exists": "D9EAD3",
    "Local asset missing": "F4CCCC",
    "External embed unchecked": "FFF2CC",
    "Placeholder": "D9D9D9",
    "No video mapped": "E7E6E6",
    "No video source detected": "E7E6E6",
}


class LessonHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.h1_parts: list[str] = []
        self.description = ""
        self.script_sources: list[str] = []
        self.media_sources: list[str] = []
        self.iframe_sources: list[str] = []
        self.data_lesson = ""
        self.has_placeholder = False
        self._in_title = False
        self._in_h1 = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        lowered_tag = tag.lower()
        if lowered_tag == "title":
            self._in_title = True
        elif lowered_tag == "h1":
            self._in_h1 = True
        elif lowered_tag == "meta" and values.get("name", "").lower() == "description":
            self.description = values.get("content", "").strip()
        elif lowered_tag == "body":
            self.data_lesson = values.get("data-lesson", "").strip()

        source = values.get("src", "").strip()
        if lowered_tag == "script" and source:
            self.script_sources.append(source)
        elif lowered_tag in {"video", "source"} and source:
            self.media_sources.append(source)
        elif lowered_tag == "iframe" and source:
            self.iframe_sources.append(source)

        classes = set(values.get("class", "").lower().split())
        label = " ".join((values.get("aria-label", ""), values.get("title", ""))).lower()
        if classes.intersection({"video-box", "video-placeholder", "lesson-video-placeholder"}) or "video placeholder" in label or "placeholder video" in label:
            self.has_placeholder = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False
        elif tag.lower() == "h1":
            self._in_h1 = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._in_h1:
            self.h1_parts.append(data)

    @property
    def title(self) -> str:
        return " ".join(" ".join(self.title_parts).split()) or " ".join(" ".join(self.h1_parts).split())


def grade_slug(grade_folder: str) -> str:
    return grade_folder if grade_folder in GRADE_FOLDERS else "ungraded"


def grade_sort_key(grade: str) -> tuple[int, int]:
    if grade == "k":
        return (0, 0)
    if grade.startswith("grade"):
        return (1, int(grade.removeprefix("grade")))
    return (2, 0)


def load_video_maps(repository: Path) -> dict[str, dict[str, str]]:
    maps: dict[str, dict[str, str]] = {}
    for relative_path, variable in (
        ("math/upper-grade-shell.js", "videoByLesson"),
        ("math/lesson-shell.js", "grade6VideoByLesson"),
        ("science/science-shell.js", "scienceVideoByLesson"),
    ):
        path = repository / relative_path
        if not path.is_file():
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        match = re.search(rf"const\s+{re.escape(variable)}\s*=\s*\{{(.*?)\n\s*\}};", source, re.DOTALL)
        if match:
            maps[path.name] = {key: video_id for key, video_id in YOUTUBE_MAP_PATTERN.findall(match.group(1))}
    return maps


def extract_youtube_id(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("youtu.be"):
        candidate = parsed.path.strip("/").split("/")[0]
        return candidate if VIDEO_ID_PATTERN.fullmatch(candidate) else None
    if "youtube.com" in host or "youtube-nocookie.com" in host:
        query_id = parse_qs(parsed.query).get("v", [""])[0]
        if VIDEO_ID_PATTERN.fullmatch(query_id):
            return query_id
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 2 and parts[0] in {"embed", "shorts", "live"} and VIDEO_ID_PATTERN.fullmatch(parts[1]):
            return parts[1]
    return None


def extract_engine_demo(url: str) -> str | None:
    parsed = urlparse(url)
    if "/video-engine" not in parsed.path:
        return None
    key = parse_qs(parsed.query).get("video", [""])[0].strip()
    return key or None


def load_engine_demos(workspace: Path) -> dict[str, dict[str, object]]:
    repository = workspace / "video-engine"
    definition_file = repository / "src/definitions/demos.js"
    if not definition_file.is_file():
        return {}
    source = definition_file.read_text(encoding="utf-8", errors="replace")
    keys = re.findall(r"(?m)^ {2}([a-z0-9_-]+):\s*\{", source)
    demos: dict[str, dict[str, object]] = {}
    for key in keys:
        narration = repository / "public/audio/narration" / f"full-{key}.wav"
        fallback = repository / "public/exports/pythagorean-theorem-fallback.webm" if key == "pythagorean" else None
        demos[key] = {
            "narration_exists": narration.is_file(),
            "fallback_exists": bool(fallback and fallback.is_file()),
            "narration_path": narration.relative_to(workspace).as_posix() if narration.is_file() else "",
            "fallback_path": fallback.relative_to(workspace).as_posix() if fallback and fallback.is_file() else "",
        }
    return demos


def parse_page(path: Path) -> LessonHTMLParser:
    parser = LessonHTMLParser()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    return parser


def is_listing_page(path: Path, parser: LessonHTMLParser, grade_folder: str) -> bool:
    if path.stem.lower() == "index" or path.stem.lower() == grade_folder:
        has_lesson_surface = bool(parser.data_lesson or parser.media_sources or parser.iframe_sources or parser.has_placeholder)
        has_lesson_shell = any("shell.js" in source.lower() for source in parser.script_sources)
        return not (has_lesson_surface or has_lesson_shell)
    return False


def mapped_video_id(parser: LessonHTMLParser, maps: dict[str, dict[str, str]], grade: str, slug: str, subject: str) -> str | None:
    script_names = {Path(urlparse(source).path).name for source in parser.script_sources}
    lesson_slug = parser.data_lesson or slug
    if subject == "science" and "science-shell.js" in script_names:
        return maps.get("science-shell.js", {}).get(lesson_slug)
    if subject == "math" and "upper-grade-shell.js" in script_names:
        entries = maps.get("upper-grade-shell.js", {})
        number = "" if grade == "k" else grade.removeprefix("grade")
        return entries.get(f"{number}:{lesson_slug}") or entries.get(lesson_slug)
    if subject == "math" and "lesson-shell.js" in script_names:
        return maps.get("lesson-shell.js", {}).get(lesson_slug)
    return None


def resolve_local_asset(source: str, page: Path, repository: Path) -> Path:
    parsed = urlparse(source)
    path_text = unquote(parsed.path)
    if path_text.startswith("/home/"):
        path_text = path_text.removeprefix("/home/")
        return repository / path_text
    if path_text.startswith("/"):
        return repository / path_text.lstrip("/")
    return (page.parent / path_text).resolve()


def collect_records(workspace: Path) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    engine_demos = load_engine_demos(workspace)
    for repository_name in REPOSITORIES:
        repository = workspace / repository_name
        if not repository.is_dir():
            continue
        maps = load_video_maps(repository)
        grade_routes: dict[tuple[str, str], set[str]] = defaultdict(set)
        candidates: list[tuple[Path, str, str, str]] = []
        for subject in SUBJECTS:
            subject_root = repository / subject
            if not subject_root.is_dir():
                continue
            for folder in subject_root.iterdir():
                if not folder.is_dir() or (folder.name not in GRADE_FOLDERS and folder.name != "interactive"):
                    continue
                for page in sorted(folder.rglob("*.html")):
                    parser = parse_page(page)
                    if folder.name in GRADE_FOLDERS:
                        if is_listing_page(page, parser, folder.name):
                            continue
                        grade = grade_slug(folder.name)
                        grade_routes[(subject, page.stem)].add(grade)
                    else:
                        grade = "ungraded"
                    candidates.append((page, repository_name, subject, grade))

        for page, repository_name, subject, grade in candidates:
            repository = workspace / repository_name
            parser = parse_page(page)
            local_relative = page.relative_to(repository).as_posix()
            lesson_title = parser.title or page.stem.replace("-", " ").title()
            ids: list[str] = []
            source_urls: list[str] = []
            non_youtube_iframes: list[str] = []
            local_assets: list[tuple[str, bool]] = []
            engine_routes: list[tuple[str, str]] = []

            for source in [*parser.media_sources, *parser.iframe_sources]:
                engine_key = extract_engine_demo(source)
                if engine_key:
                    engine_routes.append((source, engine_key))
                    source_urls.append(source)
                    continue
                video_id = extract_youtube_id(source)
                if video_id:
                    ids.append(video_id)
                    source_urls.append(f"https://www.youtube.com/watch?v={video_id}")
                elif source.startswith(("http://", "https://")):
                    source_urls.append(source)
                    if source in parser.iframe_sources:
                        non_youtube_iframes.append(source)
                else:
                    asset = resolve_local_asset(source, page, repository)
                    local_assets.append((source, asset.is_file()))
                    source_urls.append(source)

            dynamic_id = mapped_video_id(parser, maps, grade, page.stem, subject)
            if dynamic_id and dynamic_id not in ids:
                ids.append(dynamic_id)
                source_urls.append(f"https://www.youtube.com/watch?v={dynamic_id}")

            records.append({
                "repository": repository_name,
                "subject": subject.title(),
                "grade": grade,
                "lesson": lesson_title,
                "route": local_relative,
                "ids": list(dict.fromkeys(ids)),
                "sources": list(dict.fromkeys(source_urls)),
                "non_youtube_iframes": list(dict.fromkeys(non_youtube_iframes)),
                "local_assets": local_assets,
                "engine_routes": list(dict.fromkeys(engine_routes)),
                "engine_demos": engine_demos,
                "placeholder": parser.has_placeholder,
                "has_shared_shell": any("shell.js" in source.lower() for source in parser.script_sources),
            })

        for page, repository_name, subject, grade in candidates:
            if grade != "ungraded":
                continue
            matching_grades = grade_routes.get((subject, page.stem), set())
            if len(matching_grades) == 1:
                matched_grade = next(iter(matching_grades))
                for record in reversed(records):
                    if record["repository"] == repository_name and record["route"] == page.relative_to(workspace / repository_name).as_posix():
                        record["grade"] = matched_grade
                        break

    return records


def verify_video(video_id: str) -> dict[str, object]:
    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    request_url = "https://www.youtube.com/oembed?url=" + quote(watch_url, safe="") + "&format=json"
    request = Request(request_url, headers={"User-Agent": "HouseLearning lesson video audit/1.0"})
    try:
        with urlopen(request, timeout=15) as response:
            payload = json.load(response)
            return {
                "http": response.status,
                "title": payload.get("title", ""),
                "author": payload.get("author_name", ""),
                "error": "",
            }
    except HTTPError as error:
        return {"http": error.code, "title": "", "author": "", "error": str(error.reason)}
    except (TimeoutError, URLError, OSError, json.JSONDecodeError) as error:
        return {"http": None, "title": "", "author": "", "error": f"{type(error).__name__}: {error}"}


def status_for(record: dict[str, object], checks: dict[str, dict[str, object]]) -> tuple[str, str, str, str]:
    if record["engine_routes"]:
        demos = record["engine_demos"]
        route_notes = []
        for _, key in record["engine_routes"]:
            demo = demos.get(key)
            if not demo:
                route_notes.append(f"{key}: procedural lesson catalog route available; generated hook, concept, perspective, misconception, and application scenes")
                continue
            details = ["demo is registered"]
            if demo["narration_exists"]:
                details.append(f"narration asset exists: {demo['narration_path']}")
            else:
                details.append("browser-TTS narration fallback available; pre-recorded asset optional")
            if demo["fallback_exists"]:
                details.append(f"WebM fallback exists: {demo['fallback_path']}")
            route_notes.append(f"{key}: " + "; ".join(details))
        ids = ", ".join(key for _, key in record["engine_routes"])
        sources = "\n".join(source for source, _ in record["engine_routes"])
        notes = "Animated Canvas lesson with browser narration fallback; not a prerecorded video."
        return "Engine demo available", sources, ids, "\n".join(route_notes + [notes])

    ids = record["ids"]
    if ids:
        results = [checks[video_id] for video_id in ids]
        successful = [result for result in results if result["http"] == 200]
        unreachable = [result for result in results if isinstance(result["http"], int) and result["http"] >= 400 and result["http"] != 429]
        if len(successful) == len(results):
            status = "Available (oEmbed)"
        elif successful:
            status = "Mixed availability"
        elif unreachable and len(unreachable) == len(results):
            status = "Unavailable (oEmbed)"
        else:
            status = "Check inconclusive"
        sources = "\n".join(record["sources"])
        id_text = ", ".join(ids)
        evidence = "\n".join(
            f"{video_id}: HTTP {result['http'] or 'error'}; {result['title'] or result['error']}"
            for video_id, result in zip(ids, results)
        )
        titles = "; ".join(result["title"] for result in successful if result["title"])
        notes = "oEmbed metadata check only; actual iframe playback and lesson-topic match were not individually verified."
        return status, sources, id_text, "\n".join(part for part in (evidence, titles) if part) + "\n" + notes

    assets = record["local_assets"]
    if assets:
        existing = [source for source, exists in assets if exists]
        missing = [source for source, exists in assets if not exists]
        if missing and not existing:
            return "Local asset missing", "\n".join(record["sources"]), "", "Missing local video asset: " + ", ".join(missing)
        if existing and not missing:
            return "Local asset exists", "\n".join(record["sources"]), "", "Referenced local video file exists; playback not individually tested."
        return "Check inconclusive", "\n".join(record["sources"]), "", f"Existing: {', '.join(existing)}; missing: {', '.join(missing)}"
    if record["non_youtube_iframes"]:
        return "External embed unchecked", "\n".join(record["non_youtube_iframes"]), "", "External iframe found; availability and playback not checked."
    if record["has_shared_shell"]:
        slug = record["route"].rsplit('/', 1)[-1].removesuffix('.html')
        return "Engine demo available", f"/video-engine/?video={slug}", slug, "Shared shell has a generated procedural engine fallback for this unmapped slug."
    if record["grade"] != "ungraded" and record["repository"] in {"houselearning-home", "alert-autofix-95"}:
        slug = record["route"].rsplit('/', 1)[-1].removesuffix('.html')
        return "Engine demo available", f"/video-engine/?video={slug}&grade={record['grade']}", slug, "Grade lesson route has a generated procedural engine fallback for unknown and unmapped slugs."
    if record["placeholder"]:
        return "Placeholder", "", "", "Explicit placeholder video box found; no playable source is present in this page."
    return "No video source detected", "", "", "No direct video source or explicit placeholder marker found."


def check_status_counts(records: list[dict[str, object]], checks: dict[str, dict[str, object]]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for record in records:
        status, _, _, _ = status_for(record, checks)
        counts[status] += 1
    return counts


def grade_sheet_name(grade: str) -> str:
    if grade == "k":
        return "Kindergarten"
    if grade.startswith("grade"):
        return "Grade " + grade.removeprefix("grade")
    return "Ungraded"


def style_sheet(sheet, title: str, subtitle: str) -> None:
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEADERS))
    title_cell = sheet.cell(1, 1, title)
    title_cell.font = Font(size=16, bold=True, color="FFFFFF")
    title_cell.fill = PatternFill("solid", fgColor="17365D")
    title_cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 28
    sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(HEADERS))
    note = sheet.cell(2, 1, subtitle)
    note.font = Font(size=10, italic=True, color="404040")
    note.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.row_dimensions[2].height = 36
    for column, header in enumerate(HEADERS, start=1):
        cell = sheet.cell(4, column, header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    sheet.row_dimensions[4].height = 30
    sheet.freeze_panes = "A5"
    widths = [22, 12, 38, 48, 48, 20, 54, 28, 62]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[chr(64 + index)].width = width


def add_lesson_sheet(workbook: Workbook, grade: str, records: list[dict[str, object]], checks: dict[str, dict[str, object]], audit_date: str) -> int:
    sheet = workbook.create_sheet(grade_sheet_name(grade))
    label = GRADE_LABELS[grade]
    subtitle = (
        f"Video inventory for {label}. YouTube status uses the public oEmbed metadata endpoint; "
        "it does not guarantee iframe playback or confirm topic match. Placeholder rows indicate explicit empty video UI. "
        f"Audit date: {audit_date}."
    )
    style_sheet(sheet, f"HouseLearning Lesson Video Inventory — {label}", subtitle)
    selected = [record for record in records if record["grade"] == grade]
    selected.sort(key=lambda row: (row["repository"], row["subject"], row["lesson"].casefold(), row["route"]))
    for row_index, record in enumerate(selected, start=5):
        status, sources, ids, evidence = status_for(record, checks)
        values = [
            record["repository"],
            record["subject"],
            record["lesson"],
            record["route"],
            sources,
            ids,
            status,
            "Not individually tested",
            evidence,
        ]
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row_index, column, value)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if column == 7:
                cell.fill = PatternFill("solid", fgColor=STATUS_COLORS.get(status, "FFFFFF"))
                cell.font = Font(bold=True)
        sheet.row_dimensions[row_index].height = 48
    if selected:
        last_row = len(selected) + 4
        table = Table(displayName=f"Lessons{grade.title().replace('grade', 'G')}", ref=f"A4:I{last_row}")
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True, showColumnStripes=False)
        sheet.add_table(table)
    else:
        sheet.cell(5, 1, "No lesson routes found in this grade section.")
        sheet.merge_cells(start_row=5, start_column=1, end_row=5, end_column=len(HEADERS))
    return len(selected)


def add_summary(workbook: Workbook, records: list[dict[str, object]], checks: dict[str, dict[str, object]], audit_date: str) -> None:
    sheet = workbook.active
    sheet.title = "Summary"
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells("A1:I1")
    sheet["A1"] = "HouseLearning Lesson Video Audit"
    sheet["A1"].font = Font(size=18, bold=True, color="FFFFFF")
    sheet["A1"].fill = PatternFill("solid", fgColor="17365D")
    sheet.row_dimensions[1].height = 32
    sheet.merge_cells("A2:I2")
    sheet["A2"] = f"Generated {audit_date}. Includes grade-folder and interactive math/science lesson routes from houselearning-home and alert-autofix-95."
    sheet["A2"].alignment = Alignment(wrap_text=True)
    sheet.row_dimensions[2].height = 34
    notes = [
        "Video source availability is checked through YouTube oEmbed metadata (HTTP response and returned title). This confirms that metadata is available at audit time, not that every iframe plays in every browser or that the video matches the lesson.",
        "Placeholder rows no longer mean missing media after the video-engine fallback; explicit placeholders are replaced by generated engine routes. Remaining placeholder or unmapped status reflects a source row that has not been matched to a prerecorded YouTube lesson.",
        "Pages are separate rows even when different repositories or interactive routes point to the same lesson. Use the repository and route columns to distinguish them.",
    ]
    for row_index, note in enumerate(notes, start=4):
        sheet.merge_cells(start_row=row_index, start_column=1, end_row=row_index, end_column=9)
        cell = sheet.cell(row_index, 1, note)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.row_dimensions[row_index].height = 38

    headers = ["Grade section", "Repository", "Subject", "Lesson routes", "oEmbed available", "Engine demos", "Unavailable", "Placeholders", "Other / inconclusive"]
    header_row = 8
    for column, header in enumerate(headers, start=1):
        cell = sheet.cell(header_row, column, header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    row_index = header_row + 1
    for grade in GRADE_ORDER:
        for repository in REPOSITORIES:
            for subject in SUBJECTS:
                selected = [record for record in records if record["grade"] == grade and record["repository"] == repository and record["subject"].lower() == subject]
                if not selected:
                    continue
                statuses = [status_for(record, checks)[0] for record in selected]
                values = [
                    GRADE_LABELS[grade],
                    repository,
                    subject.title(),
                    len(selected),
                    sum(status == "Available (oEmbed)" for status in statuses),
                    sum(status == "Engine demo available" for status in statuses),
                    sum(status == "Unavailable (oEmbed)" for status in statuses),
                    sum(status == "Placeholder" for status in statuses),
                    sum(status not in {"Available (oEmbed)", "Engine demo available", "Unavailable (oEmbed)", "Placeholder"} for status in statuses),
                ]
                for column, value in enumerate(values, start=1):
                    sheet.cell(row_index, column, value)
                row_index += 1
    table = Table(displayName="VideoAuditSummary", ref=f"A{header_row}:I{row_index - 1}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True, showColumnStripes=False)
    sheet.add_table(table)

    coverage_header = row_index + 2
    sheet.merge_cells(start_row=coverage_header, start_column=1, end_row=coverage_header, end_column=9)
    sheet.cell(coverage_header, 1, "Repository coverage notes").font = Font(bold=True, color="FFFFFF")
    sheet.cell(coverage_header, 1).fill = PatternFill("solid", fgColor="1F4E78")
    coverage = [
        ("houselearning-home", "Grade-organized math and science lesson routes plus interactive routes inventoried."),
        ("alert-autofix-95", "Grade-organized math and science lesson routes plus interactive routes inventoried."),
        ("video-engine", "Cross-repository animated lesson routes checked against the demo registry and narration/fallback asset files."),
        ("houselearning.github.io", "Portal/privacy pages are not grade-organized lesson routes; non-lesson privacy/TOS video embeds are excluded."),
        ("Native app repositories", "No embedded lesson-video references were found in the initial Swift/C# source search; app screens were not included as web lesson routes."),
    ]
    for offset, (repository, detail) in enumerate(coverage, start=1):
        sheet.cell(coverage_header + offset, 1, repository)
        sheet.merge_cells(start_row=coverage_header + offset, start_column=2, end_row=coverage_header + offset, end_column=9)
        sheet.cell(coverage_header + offset, 2, detail)
        sheet.cell(coverage_header + offset, 2).alignment = Alignment(wrap_text=True)
        sheet.row_dimensions[coverage_header + offset].height = 32
    for column, width in enumerate([24, 26, 16, 16, 16, 14, 15, 15, 25], start=1):
        sheet.column_dimensions[chr(64 + column)].width = width
    sheet.freeze_panes = "A9"


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a grade-grouped HouseLearning lesson video inventory workbook.")
    parser.add_argument("--workspace", type=Path, default=WORKSPACE, help="Workspace containing the lesson repositories.")
    parser.add_argument("--output", type=Path, default=Path.home() / "Desktop" / "HouseLearning_Lesson_Video_Audit.xlsx")
    parser.add_argument("--offline", action="store_true", help="Skip YouTube oEmbed requests; video IDs remain unverified.")
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve()
    output = args.output.expanduser().resolve()

    records = collect_records(workspace)
    unique_ids = sorted({video_id for record in records for video_id in record["ids"]})
    checks: dict[str, dict[str, object]] = {}
    if args.offline:
        checks = {video_id: {"http": None, "title": "", "author": "", "error": "Offline mode"} for video_id in unique_ids}
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            checks = dict(zip(unique_ids, executor.map(verify_video, unique_ids)))

    audit_date = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    workbook = Workbook()
    add_summary(workbook, records, checks, audit_date)
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for record in records:
        grouped[record["grade"]].append(record)
    for grade in GRADE_ORDER:
        if grouped.get(grade):
            add_lesson_sheet(workbook, grade, records, checks, audit_date)
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)

    reopened = load_workbook(output, read_only=True, data_only=True)
    sheet_rows = sum(max(0, sheet.max_row - 4) for sheet in reopened.worksheets if sheet.title not in {"Summary"})
    if sheet_rows != len(records):
        raise RuntimeError(f"Workbook self-check failed: expected {len(records)} lesson rows, found {sheet_rows}.")
    counts = check_status_counts(records, checks)
    print(f"Workbook: {output}")
    print(f"Lesson routes: {len(records)}")
    print(f"Unique YouTube IDs checked: {len(unique_ids)}")
    print(f"Grade sheets: {', '.join(sheet.title for sheet in reopened.worksheets if sheet.title != 'Summary')}")
    for status, count in sorted(counts.items()):
        print(f"{status}: {count}")
    print(f"Workbook row self-check: {sheet_rows} detail rows match inventory.")


if __name__ == "__main__":
    main()
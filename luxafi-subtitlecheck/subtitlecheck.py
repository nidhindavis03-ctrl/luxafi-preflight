#!/usr/bin/env python3
"""Read-only local preflight for UTF-8 SubRip and WebVTT caption deliveries."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from html import unescape
import json
from pathlib import Path
import re
import sys
from typing import Iterable
import unicodedata

VERSION = "0.1.0"
MAX_BYTES = 16 * 1024 * 1024
MAX_CUES = 100_000
SRT_STAMP = r"[0-9]{2,6}:[0-9]{2}:[0-9]{2},[0-9]{3}"
VTT_STAMP = r"(?:[0-9]{2,6}:)?[0-9]{2}:[0-9]{2}\.[0-9]{3}"
TAG_RE = re.compile(r"</?[a-zA-Z][^<>]*>|<[0-9][^<>]*>")
VTT_HEADER = re.compile(r"WEBVTT(?:[ \t].*)?")
SRT_TIMING = re.compile(rf"^({SRT_STAMP})[ \t]+-->[ \t]+({SRT_STAMP})[ \t]*$")
VTT_TIMING = re.compile(rf"^({VTT_STAMP})[ \t]+-->[ \t]+({VTT_STAMP})(?:[ \t]+.*)?$")


@dataclass(frozen=True)
class Cue:
    line: int
    identifier: str | None
    start: int
    end: int
    payload: tuple[str, ...]


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    line: int
    message: str


@dataclass
class Report:
    path: str
    format: str
    cues: list[Cue] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    def add(self, severity: str, code: str, line: int, message: str) -> None:
        self.findings.append(Finding(severity, code, line, message))
    def serial(self) -> dict:
        return {"path": self.path, "format": self.format, "cue_count": len(self.cues),
                "errors": sum(f.severity == "error" for f in self.findings),
                "warnings": sum(f.severity == "warning" for f in self.findings),
                "findings": [asdict(f) for f in self.findings]}


def timestamp(value: str) -> int:
    main, ms = re.split("[,.]", value)
    fields = list(map(int, main.split(":")))
    if len(fields) == 2:
        h, m, s = (0, *fields)
    else:
        h, m, s = fields
    if m > 59 or s > 59:
        raise ValueError("minutes and seconds must be 00–59")
    return (h * 3600 + m * 60 + s) * 1000 + int(ms)


def stamp(ms: int) -> str:
    sec, fraction = divmod(ms, 1000)
    minutes, s = divmod(sec, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02}:{m:02}:{s:02}.{fraction:03}"


def blocks(lines: list[str], first: int, fmt: str) -> Iterable[list[tuple[int, str]]]:
    block: list[tuple[int, str]] = []
    for index in range(first, len(lines)):
        line = lines[index]
        if line == "" or (fmt == "srt" and not line.strip()):
            if block:
                yield block
                block = []
        else:
            block.append((index + 1, line))
    if block:
        yield block


def split_missing_separators(block: list[tuple[int, str]], fmt: str, report: Report) -> list[list[tuple[int, str]]]:
    """Recover extra timing lines to avoid silently swallowing an entire cue."""
    regex = SRT_TIMING if fmt == "srt" else VTT_TIMING
    positions = [i for i, (_, line) in enumerate(block) if regex.fullmatch(line)]
    if len(positions) < 2:
        return [block]
    starts = [0]
    for i in positions[1:]:
        cut = i
        # SRT numeric cue index is distinguishable; WebVTT identifiers are not.
        if fmt == "srt" and i > 0 and re.fullmatch("[0-9]+", block[i - 1][1]):
            cut -= 1
        report.add("error", "MISSING_SEPARATOR", block[cut][0],
                   "Possible next cue without a blank separator; recovered for further checks.")
        starts.append(cut)
    return [block[a:b] for a, b in zip(starts, starts[1:] + [len(block)])]


def parse(text: str, fmt: str, path: str = "<input>") -> Report:
    report = Report(path, fmt)
    text = text.removeprefix("\ufeff")
    if "\x00" in text:
        report.add("error", "NUL", 1, "NUL byte is not supported in a text subtitle file.")
        return report
    # Do not split Unicode U+2028/U+2029 as if they were format line endings.
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = 0
    if fmt == "vtt":
        if not lines or not VTT_HEADER.fullmatch(lines[0]) or "-->" in lines[0]:
            report.add("error", "HEADER", 1, "WebVTT must begin with the WEBVTT header.")
        else:
            start = 1
            while start < len(lines) and lines[start] != "":
                if "-->" in lines[start]:
                    report.add("error", "HEADER_SEPARATOR", start + 1,
                               "A blank line is required after WebVTT header metadata.")
                    if start > 1 and VTT_TIMING.fullmatch(lines[start]) and ":" not in lines[start - 1]:
                        start -= 1
                    break
                start += 1
    else:
        if lines and not lines[0].strip():
            report.add("warning", "LEADING_BLANK", 1, "Leading blank line; some SubRip readers are less tolerant.")
    cue_seen = False
    for block in blocks(lines, start, fmt):
        if fmt == "vtt":
            heading = block[0][1]
            if heading == "NOTE" or heading.startswith(("NOTE ", "NOTE\t")):
                continue
            if heading in ("STYLE", "REGION"):
                if cue_seen:
                    report.add("error", "LATE_BLOCK", block[0][0], f"{heading} block appears after the first cue.")
                continue
        for section in split_missing_separators(block, fmt, report):
            if not section:
                continue
            if len(report.cues) >= MAX_CUES:
                report.add("error", "LIMIT", section[0][0], f"Stopped at {MAX_CUES} parsed cues.")
                return report
            first_line, first_text = section[0]
            identifier = None
            timing_index = 0
            if fmt == "srt":
                if re.fullmatch("[0-9]+", first_text):
                    identifier = first_text
                    timing_index = 1
                else:
                    report.add("warning", "INDEX_MISSING", first_line, "Expected a numeric SubRip cue index.")
            elif "-->" not in first_text:
                identifier = first_text
                timing_index = 1
            if timing_index >= len(section):
                report.add("error", "TIMING_MISSING", first_line, "Expected a cue timing line; check blank separators.")
                continue
            line, value = section[timing_index]
            regex = SRT_TIMING if fmt == "srt" else VTT_TIMING
            match = regex.fullmatch(value)
            if not match:
                report.add("error", "TIMING_SYNTAX", line, "Invalid timing line; check timestamp punctuation, spacing and cue settings.")
                continue
            try:
                start_ms, end_ms = map(timestamp, match.groups())
            except ValueError as exc:
                report.add("error", "TIMING_RANGE", line, str(exc))
                continue
            payload = tuple(value for _, value in section[timing_index + 1:])
            for payload_line, value in section[timing_index + 1:]:
                if fmt == "vtt" and "-->" in value:
                    report.add("error", "PAYLOAD_ARROW", payload_line, "WebVTT cue text cannot contain the literal timing arrow.")
                if fmt == "vtt" and not value.strip():
                    report.add("warning", "WHITESPACE_LINE", payload_line, "Whitespace-only line is not an empty WebVTT separator.")
            cue_seen = True
            report.cues.append(Cue(line, identifier, start_ms, end_ms, payload))
    if not report.cues:
        report.add("error", "NO_CUES", 1, "No timing-valid cue was found.")
    return report


def visible(line: str) -> str:
    return unescape(TAG_RE.sub("", line))


def cps_count(lines: tuple[str, ...]) -> int:
    # Excludes whitespace, Unicode combining marks and format controls. Not grapheme segmentation.
    return sum(1 for line in lines for c in visible(line)
               if not c.isspace() and unicodedata.category(c) not in {"Mn", "Mc", "Me", "Cf"})


def lint(report: Report, *, max_cps: float | None = 20.0,
         min_ms: int = 500, max_ms: int = 7000, media_ms: int | None = None,
         overlap: str = "warning") -> None:
    previous_start = -1
    prior_index: int | None = None
    for cue in report.cues:
        if report.format == "srt" and cue.identifier is not None:
            # Avoid arbitrary-length integer conversion; indexes over six digits are unusual.
            if len(cue.identifier) > 9:
                report.add("warning", "INDEX_RANGE", cue.line, "Unusually long SubRip index.")
            else:
                index = int(cue.identifier)
                if index != (1 if prior_index is None else prior_index + 1):
                    report.add("warning", "INDEX_SEQUENCE", cue.line, "SubRip cue index does not follow the previous index.")
                prior_index = index
        if cue.start < previous_start:
            report.add("error", "ORDER", cue.line, "Cue start is earlier than a preceding cue start.")
        previous_start = max(previous_start, cue.start)
        duration = cue.end - cue.start
        if duration <= 0:
            report.add("error", "DURATION", cue.line, "Cue end must be later than cue start.")
        if not any(visible(line).strip() for line in cue.payload):
            report.add("warning", "EMPTY_PAYLOAD", cue.line, "Cue has no visible subtitle text.")
        if duration > 0:
            if min_ms and duration < min_ms:
                report.add("warning", "SHORT_CUE", cue.line, f"Duration {duration} ms is below {min_ms} ms.")
            if max_ms and duration > max_ms:
                report.add("warning", "LONG_CUE", cue.line, f"Duration {duration} ms exceeds {max_ms} ms.")
            rate = cps_count(cue.payload) * 1000 / duration
            if max_cps and rate > max_cps:
                report.add("warning", "READING_SPEED", cue.line,
                           f"Estimated {rate:.1f} character units/s exceeds {max_cps:g}; review for language and audience.")
        if media_ms is not None and cue.end > media_ms:
            report.add("error", "PAST_MEDIA", cue.line,
                       f"Cue ends at {stamp(cue.end)}, after supplied media duration {stamp(media_ms)}.")
    if overlap != "ignore":
        # Sorted timeline with furthest-reaching active cue catches nested overlaps in O(n log n).
        active = None
        for cue in sorted((c for c in report.cues if c.end > c.start), key=lambda c: (c.start, c.line)):
            if active and cue.start < active.end:
                amount = min(cue.end, active.end) - cue.start
                report.add(overlap, "OVERLAP", cue.line,
                           f"Overlaps cue at line {active.line} by at least {amount} ms; may be intentional in WebVTT.")
            if active is None or cue.end > active.end:
                active = cue


def coverage(cues: Iterable[Cue]) -> list[tuple[int, int]]:
    intervals = sorted((c.start, c.end) for c in cues if c.end > c.start
                       and any(visible(s).strip() for s in c.payload))
    union: list[tuple[int, int]] = []
    for start, end in intervals:
        if union and start <= union[-1][1]:
            union[-1] = (union[-1][0], max(end, union[-1][1]))
        else:
            union.append((start, end))
    return union


def subtract(source: list[tuple[int, int]], target: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sorted disjoint intervals, linear sweep."""
    result: list[tuple[int, int]] = []
    j = 0
    for start, end in source:
        cursor = start
        while j < len(target) and target[j][1] <= start:
            j += 1
        while j < len(target) and target[j][0] < end:
            a, b = target[j]
            if a > cursor:
                result.append((cursor, min(a, end)))
            cursor = max(cursor, b)
            if b >= end:
                break
            j += 1
        if cursor < end:
            result.append((cursor, end))
    return result


def compare(reference: Report, target: Report, *, gap_ms: int = 1000, exact: bool = False) -> None:
    if any(f.severity == "error" for f in reference.findings + target.findings):
        target.add("warning", "COMPARE_INCOMPLETE", 1, "Comparison is based on parsed cues only; fix existing errors before relying on it.")
    src, dst = coverage(reference.cues), coverage(target.cues)
    for code, intervals, phrase in (
        ("COVERAGE_MISSING", subtract(src, dst), "Reference has visible captions but target has none"),
        ("COVERAGE_EXTRA", subtract(dst, src), "Target has visible captions outside reference coverage"),
    ):
        for a, b in intervals:
            if b - a >= gap_ms:
                target.add("warning", code, 1, f"{phrase} from {stamp(a)} to {stamp(b)} ({b-a} ms).")
    if exact:
        if len(reference.cues) != len(target.cues):
            target.add("error", "TEMPLATE_COUNT", 1,
                       f"Reference has {len(reference.cues)} parsed cues; target has {len(target.cues)}.")
        for i, (a, b) in enumerate(zip(reference.cues, target.cues), 1):
            if (a.start, a.end) != (b.start, b.end):
                target.add("error", "TEMPLATE_TIME", b.line,
                           f"Template cue {i} expected {stamp(a.start)}–{stamp(a.end)}; got {stamp(b.start)}–{stamp(b.end)}.")


def load(path: Path) -> Report:
    fmt = {".srt": "srt", ".vtt": "vtt"}.get(path.suffix.lower())
    if fmt is None:
        raise ValueError(f"Unsupported extension: {path}; use .srt or .vtt.")
    if not path.is_file():
        raise ValueError(f"Not a regular file: {path}")
    with path.open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{path} exceeds {MAX_BYTES} bytes.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path} is not UTF-8. Convert a copy to UTF-8 before checking.") from exc
    return parse(text, fmt, str(path))


def nonnegative_ms(value: str) -> int:
    try:
        d = Decimal(value)
        if not d.is_finite() or d < 0 or d > 1_000_000_000 or d * 1000 != (d * 1000).to_integral_value():
            raise ValueError
        return int(d * 1000)
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError("Use seconds (0–1000000000) with up to three decimal places.")


def max_speed(value: str) -> float:
    try:
        d = Decimal(value)
        if not d.is_finite() or not 0 <= d <= 1000:
            raise ValueError
        return float(d)
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError("Use a finite number from 0 to 1000.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--reference", type=Path, help="Reference track for cross-language coverage comparison.")
    ap.add_argument("--exact-template", action="store_true", help="Also require identical cue count and timings.")
    ap.add_argument("--coverage-gap", type=nonnegative_ms, default=1000, metavar="SECONDS")
    ap.add_argument("--media-duration", type=nonnegative_ms, metavar="SECONDS")
    ap.add_argument("--min-duration", type=nonnegative_ms, default=500, metavar="SECONDS")
    ap.add_argument("--max-duration", type=nonnegative_ms, default=7000, metavar="SECONDS")
    ap.add_argument("--max-cps", type=max_speed, default=20.0, help="0 disables reading speed warnings.")
    ap.add_argument("--overlap", choices=("warning", "error", "ignore"), default="warning")
    ap.add_argument("--strict", action="store_true", help="Fail on warnings as well as errors.")
    ap.add_argument("--json", action="store_true", help="Print JSON; does not write any files.")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args(argv)
    if args.exact_template and args.reference is None:
        ap.error("--exact-template requires --reference")
    if args.max_duration and args.min_duration > args.max_duration:
        ap.error("--min-duration exceeds --max-duration")
    reports: list[Report] = []
    options = dict(max_cps=args.max_cps, min_ms=args.min_duration, max_ms=args.max_duration,
                   media_ms=args.media_duration, overlap=args.overlap)
    try:
        reference = load(args.reference) if args.reference else None
        if reference:
            lint(reference, **options)
            reports.append(reference)
        for path in args.files:
            report = load(path)
            lint(report, **options)
            if reference:
                compare(reference, report, gap_ms=args.coverage_gap, exact=args.exact_template)
            reports.append(report)
    except (OSError, ValueError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"version": VERSION, "reports": [r.serial() for r in reports]}, ensure_ascii=True, indent=2))
    else:
        for report in reports:
            summary = report.serial()
            print(f"{report.path}: {summary['cue_count']} cues, {summary['errors']} errors, {summary['warnings']} warnings")
            for finding in sorted(report.findings, key=lambda f: (f.line, f.code)):
                print(f"  line {finding.line}: {finding.severity.upper()} {finding.code}: {finding.message}")
    return int(any(f.severity == "error" or args.strict for r in reports for f in r.findings))


if __name__ == "__main__":
    sys.exit(main())

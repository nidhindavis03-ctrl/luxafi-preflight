#!/usr/bin/env python3
"""Read-only, manifest-driven preflight for still-image delivery folders."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import stat
import struct
import sys
import unicodedata
import warnings
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

VERSION = "0.1.0"
FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP",
           ".tif": "TIFF", ".tiff": "TIFF", ".bmp": "BMP", ".gif": "GIF"}
DECODERS = sorted(set(FORMATS.values()))
COLUMNS = {"path", "width", "height", "mode", "max_bytes", "sha256"}
MAX_MANIFEST = 2 * 1024**2
MAX_ENTRIES = 20_000
MAX_FILE = 512 * 1024**2
MAX_TOTAL = 2 * 1024**3
MAX_PIXELS = 40_000_000
RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{n}" for prefix in ("COM", "LPT") for n in "123456789¹²³"
}

@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    path: str
    message: str

@dataclass(frozen=True)
class Expected:
    path: str
    width: int | None = None
    height: int | None = None
    mode: str | None = None
    max_bytes: int | None = None
    sha256: str | None = None

def portable_key(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()

def path_problem(path: str) -> str | None:
    if not path or path.startswith("/") or "\\" in path:
        return "use a relative slash-separated file path"
    for part in path.split("/"):
        if part in ("", ".", ".."):
            return "empty, dot or parent-directory path segment"
        if any(ord(c) < 32 or ord(c) == 127 or c in '<>:"|?*' for c in part):
            return "contains a character not portable to Windows"
        if part.endswith((" ", ".")):
            return "path segment ends with space or dot"
        if part.split(".", 1)[0].rstrip(" ").upper() in RESERVED:
            return "reserved Windows device name"
        if len(part.encode("utf-8", errors="surrogateescape")) > 255:
            return "path segment exceeds 255 UTF-8 bytes"
    return None

def read_manifest(path: Path, findings: list[Finding]) -> dict[str, Expected]:
    def fail(code: str, location: str, message: str) -> None:
        findings.append(Finding("error", code, location, message))
    result: dict[str, Expected] = {}
    normalized: dict[str, str] = {}
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            raise ValueError("manifest exceeds 2 MiB")
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        headers = reader.fieldnames or []
        if "path" not in headers or len(headers) != len(set(headers)) or set(headers) - COLUMNS:
            raise ValueError("header must contain path and only unique supported column names")
        for row in reader:
            line = f"manifest line {reader.line_num}"
            if None in row or any(v is None for v in row.values()):
                fail("MANIFEST_ROW", line, "column count differs from header")
                continue
            asset = row["path"]
            if problem := path_problem(asset):
                fail("MANIFEST_PATH", line, f"{asset!r}: {problem}")
                continue
            if Path(asset).suffix.lower() not in FORMATS:
                fail("MANIFEST_FORMAT", line, f"unsupported still image extension: {asset!r}")
                continue
            if asset in result:
                fail("DUPLICATE_EXPECTED", asset, "same file listed more than once")
                continue
            key = portable_key(asset)
            if key in normalized:
                fail("EXPECTED_COLLISION", asset, f"conflicts with {normalized[key]!r}")
            normalized[key] = asset
            try:
                nums = {}
                for k in ("width", "height", "max_bytes"):
                    value = row.get(k, "").strip()
                    if value and (not re.fullmatch(r"[0-9]{1,12}", value) or int(value) <= 0):
                        raise ValueError(f"{k} must be a positive integer")
                    nums[k] = int(value) if value else None
                mode = row.get("mode", "").strip() or None
                digest = row.get("sha256", "").strip().lower() or None
                if digest and not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ValueError("sha256 must have 64 hexadecimal characters")
                result[asset] = Expected(asset, mode=mode, sha256=digest, **nums)
            except ValueError as exc:
                fail("MANIFEST_VALUE", line, str(exc))
        if not result:
            fail("EMPTY_MANIFEST", "manifest", "no valid expected image rows")
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        fail("MANIFEST_READ", "manifest", str(exc))
    return result

def scan(root: Path, findings: list[Finding]) -> dict[str, Path]:
    files: dict[str, Path] = {}
    normalized: dict[str, str] = {}
    count = 0
    def handle_error(exc: OSError) -> None:
        findings.append(Finding("error", "SCAN_ERROR", "delivery", str(exc)))
    for parent, dirs, names in os.walk(root, topdown=True, followlinks=False, onerror=handle_error):
        dirs.sort()
        names.sort()
        for name in dirs + names:
            count += 1
            if count > MAX_ENTRIES:
                findings.append(Finding("error", "SCAN_LIMIT", "delivery", "more than 20,000 entries; audit incomplete"))
                return files
            path = Path(parent) / name
            rel = path.relative_to(root).as_posix()
            if problem := path_problem(rel):
                findings.append(Finding("error", "UNPORTABLE_PATH", rel, problem))
            key = portable_key(rel)
            if key in normalized:
                findings.append(Finding("error", "PATH_COLLISION", rel, f"conflicts with {normalized[key]!r}"))
            else:
                normalized[key] = rel
            try:
                st = path.lstat()
                # Windows reparse points, including NTFS junctions, may redirect traversal.
                if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                    findings.append(Finding("error", "LINK_SKIPPED", rel, "symbolic links/reparse points are not followed"))
                    if name in dirs:
                        dirs.remove(name)
                elif stat.S_ISREG(st.st_mode):
                    if path.suffix.lower() in FORMATS:
                        files[rel] = path
                elif not stat.S_ISDIR(st.st_mode):
                    findings.append(Finding("error", "NONREGULAR_FILE", rel, "not a regular file or directory"))
                    if name in dirs:
                        dirs.remove(name)
            except OSError as exc:
                handle_error(exc)
                if name in dirs:
                    dirs.remove(name)
    return files

def audit(root: Path, manifest: Path, max_bytes: int | None = None) -> tuple[list[Finding], int, int]:
    from PIL import Image, ImageFile
    findings: list[Finding] = []
    def error(code: str, path: str, message: str) -> None:
        findings.append(Finding("error", code, path, message))
    def warn(code: str, path: str, message: str) -> None:
        findings.append(Finding("warning", code, path, message))
    expected = read_manifest(manifest, findings)
    try:
        st = root.lstat()
        if root.is_symlink() or not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise ValueError("delivery root must be a directory, not a link")
    except (OSError, ValueError) as exc:
        error("ROOT", "delivery", str(exc))
        return findings, len(expected), 0
    files = scan(root, findings)
    norm_files: dict[str, list[str]] = defaultdict(list)
    for rel in files:
        norm_files[portable_key(rel)].append(rel)
    for rel in expected:
        if rel not in files:
            alternatives = norm_files.get(portable_key(rel), [])
            if alternatives:
                error("EXPECTED_CASE", rel, f"exact path not found; found {', '.join(alternatives)}")
            else:
                error("MISSING_FILE", rel, "expected image is absent")
    for rel in files:
        if rel not in expected:
            warn("UNEXPECTED_FILE", rel, "not listed in manifest")
    hashes: dict[str, list[str]] = defaultdict(list)
    total = 0
    old_truncated = ImageFile.LOAD_TRUNCATED_IMAGES
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    try:
        for rel, path in sorted(files.items()):
            spec = expected.get(rel)
            try:
                size = path.stat().st_size
                thresholds = [v for v in (max_bytes, spec.max_bytes if spec else None) if v is not None]
                if thresholds and size > min(thresholds):
                    error("SIZE", rel, f"{size} bytes exceeds limit of {min(thresholds)}")
                if size > MAX_FILE or total + size > MAX_TOTAL:
                    error("AUDIT_LIMIT", rel, "file or cumulative read safety budget exceeded; content not checked")
                    continue
                total += size
                hasher = hashlib.sha256()
                with path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        hasher.update(chunk)
                digest = hasher.hexdigest()
                hashes[digest].append(rel)
                if spec and spec.sha256 and digest != spec.sha256:
                    error("HASH_MISMATCH", rel, "SHA-256 differs from manifest")
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    with Image.open(path, formats=DECODERS) as img:
                        if img.format != FORMATS[path.suffix.lower()]:
                            error("FORMAT_MISMATCH", rel, f"extension requires {FORMATS[path.suffix.lower()]}, detected {img.format}")
                        width, height = img.size
                        if width * height > MAX_PIXELS:
                            error("PIXEL_LIMIT", rel, "image exceeds 40 megapixel safety budget; not decoded")
                            continue
                        if getattr(img, "n_frames", 1) != 1:
                            error("MULTIFRAME", rel, "animated or multipage content not supported; not decoded")
                            continue
                        img.verify()
                    with Image.open(path, formats=DECODERS) as img:
                        img.load()
                        width, height = img.size
                        if spec:
                            if spec.width is not None and width != spec.width:
                                error("WIDTH", rel, f"expected {spec.width}, found {width}")
                            if spec.height is not None and height != spec.height:
                                error("HEIGHT", rel, f"expected {spec.height}, found {height}")
                            if spec.mode and img.mode != spec.mode:
                                error("MODE", rel, f"expected {spec.mode!r}, found {img.mode!r}")
            except (OSError, ValueError, SyntaxError, EOFError, OverflowError, IndexError, struct.error, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
                error("DECODE_ERROR", rel, f"could not read/verify/decode: {exc}")
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = old_truncated
    for group in hashes.values():
        if len(group) > 1:
            warn("DUPLICATE_CONTENT", group[0], f"byte-identical files: {', '.join(group)}")
    findings.sort(key=lambda f: (f.path, f.severity, f.code, f.message))
    return findings, len(expected), len(files)

def positive_int(value: str) -> int:
    try:
        number = int(value)
        if number > 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("must be a positive integer")

def cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("delivery", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--max-bytes", type=positive_int, help="global image size limit")
    parser.add_argument("--strict", action="store_true", help="warnings also fail audit")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON on stdout")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    try:
        findings, expected, discovered = audit(args.delivery, args.manifest, args.max_bytes)
    except ImportError:
        print("Pillow is required. Install it in an isolated Python environment (see README).", file=sys.stderr)
        return 2
    count = {level: sum(f.severity == level for f in findings) for level in ("error", "warning")}
    code = 1 if count["error"] or args.strict and count["warning"] else 0
    if args.json:
        print(json.dumps({"version": VERSION, "expected": expected, "discovered": discovered,
                          "errors": count["error"], "warnings": count["warning"],
                          "findings": [asdict(f) for f in findings]}, ensure_ascii=True, indent=2))
    else:
        for f in findings:
            print(f"{f.severity.upper()} {f.code} {f.path!r}: {f.message}")
        print(f"{expected} expected; {discovered} discovered; {count['error']} errors; {count['warning']} warnings")
    return code

if __name__ == "__main__":
    raise SystemExit(cli())

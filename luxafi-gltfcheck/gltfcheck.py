#!/usr/bin/env python3
"""Local glTF delivery-package audit. Does not render or modify assets."""
import argparse
import base64
import binascii
import json
import os
import re
import stat
import struct
import sys
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

VERSION = "0.1.0"
MAX_FILES = 20000
MAX_JSON = 16 * 1024 * 1024
MAX_REPORT = 3000
MAX_MODELS = 1000
MAX_TOTAL_JSON = 128 * 1024 * 1024
_BAD_WIN = re.compile(r'[<>:"|?*\\\x00-\x1f]')
_RESERVED_WIN = re.compile(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$', re.I)
_BAD_ESCAPE = re.compile(r'%(?![0-9A-Fa-f]{2})')


class AuditError(Exception):
    pass


def portable_key(s):
    return unicodedata.normalize("NFC", s).casefold()


def safe_member(name):
    if name.startswith("/") or "\\" in name or not name:
        return False
    return all(p not in ("", ".", "..") and not _BAD_WIN.search(p)
               and not p.endswith((" ", ".")) and not _RESERVED_WIN.fullmatch(p.split(".")[0])
               for p in name.split("/"))


class Findings:
    def __init__(self):
        self.items = []
        self.omitted = 0

    def add(self, severity, code, path, message):
        if len(self.items) < MAX_REPORT:
            self.items.append(dict(severity=severity, code=code, path=path, message=message))
        else:
            self.omitted += 1


class Package:
    def __init__(self, path, findings):
        self.path = Path(path)
        self.files = {}
        self.json_bytes = 0
        self.keys = {}
        self.directory_keys = {}
        self.findings = findings
        self.zip = None
        try:
            if self.path.is_dir():
                self._index_directory()
            elif self.path.suffix.lower() == ".zip":
                self.zip = zipfile.ZipFile(self.path)
                self._index_zip()
            elif self.path.suffix.lower() in (".gltf", ".glb") and self.path.is_file():
                # A single input still resolves dependencies against its parent.
                self.single = self.path.name
                self.path = self.path.parent
                self._index_directory()
            else:
                raise AuditError("Expected a directory, .zip, .gltf, or .glb.")
        except Exception:
            self.close()
            raise

    def close(self):
        if self.zip:
            self.zip.close()
            self.zip = None

    def _register(self, name, size, handle):
        if len(self.files) >= MAX_FILES:
            raise AuditError("Package contains too many files (limit: 20,000).")
        if not safe_member(name):
            self.findings.add("error", "NONPORTABLE_PATH", name, "Unsafe or nonportable package filename.")
            return
        if name in self.files:
            self.findings.add("error", "DUPLICATE_PATH", name, "Duplicate path in package.")
            return
        prefixes = name.split("/")[:-1]
        for i in range(1, len(prefixes) + 1):
            prefix = "/".join(prefixes[:i])
            key = portable_key(prefix)
            old = self.directory_keys.get(key)
            if old is not None and old != prefix:
                self.findings.add("error", "DIRECTORY_CASE_COLLISION", name, f"Directory {prefix!r} collides with {old!r}.")
            elif key in self.keys:
                self.findings.add("error", "FILE_DIRECTORY_COLLISION", name, f"Directory {prefix!r} collides with file {self.keys[key]!r}.")
            self.directory_keys[key] = prefix
        key = portable_key(name)
        if key in self.directory_keys:
            self.findings.add("error", "FILE_DIRECTORY_COLLISION", name, f"File collides with directory {self.directory_keys[key]!r}.")
        if key in self.keys:
            self.findings.add("error", "CASE_COLLISION", name, f"Collides with {self.keys[key]!r} on case-insensitive or Unicode-normalizing filesystems.")
        else:
            self.keys[key] = name
        self.files[name] = (size, handle)

    def _index_directory(self):
        errors = []
        for directory, dirs, files in os.walk(self.path, followlinks=False, onerror=errors.append):
            dirs.sort()
            files.sort()
            for d in list(dirs):
                child = Path(directory) / d
                if child.is_symlink():
                    self.findings.add("error", "SYMLINK", child.relative_to(self.path).as_posix(), "Directory symlink not followed.")
                    dirs.remove(d)
            for f in files:
                child = Path(directory) / f
                name = child.relative_to(self.path).as_posix()
                try:
                    mode = child.lstat().st_mode
                    if not stat.S_ISREG(mode):
                        self.findings.add("error", "NOT_REGULAR_FILE", name, "Symlink or other non-regular file is not portable.")
                        continue
                    self._register(name, child.lstat().st_size, child)
                except OSError as exc:
                    self.findings.add("error", "UNREADABLE", name, type(exc).__name__)
        for exc in errors:
            self.findings.add("error", "UNREADABLE_DIRECTORY", ".", type(exc).__name__)

    def _index_zip(self):
        entries = self.zip.infolist()
        if len(entries) > MAX_FILES:
            raise AuditError("ZIP contains too many entries (limit: 20,000).")
        for info in entries:
            name = info.orig_filename.rstrip("/")
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                self.findings.add("error", "SYMLINK", name, "ZIP symlink not followed.")
                continue
            if not safe_member(name):
                self.findings.add("error", "NONPORTABLE_PATH", name, "Unsafe or nonportable ZIP member.")
                continue
            if info.is_dir():
                continue
            if info.flag_bits & 1:
                self.findings.add("error", "ENCRYPTED_MEMBER", name, "Encrypted files cannot be audited.")
                continue
            self._register(name, info.file_size, info)

    def open(self, name):
        return self.zip.open(self.files[name][1]) if self.zip else self.files[name][1].open("rb")

    def size(self, name):
        return self.files[name][0]


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise AuditError("Unexpected end of file.")
    return data


def json_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise AuditError(f"Duplicate JSON property: {key!r}.")
        obj[key] = value
    return obj


def json_constant(value):
    raise AuditError(f"Invalid JSON number: {value}.")


def load_model(package, name):
    """Read JSON only. For GLB verify chunks using bounded headers, no BIN decoding."""
    bin_size = None
    with package.open(name) as stream:
        total = package.size(name)
        if name.lower().endswith(".glb"):
            magic, version, length = struct.unpack("<4sII", read_exact(stream, 12))
            if magic != b"glTF" or version != 2 or length != total:
                raise AuditError("Invalid GLB 2 header, version or declared file length.")
            json_size, chunk = struct.unpack("<I4s", read_exact(stream, 8))
            if chunk != b"JSON" or json_size % 4 or json_size > MAX_JSON or 20 + json_size > total:
                raise AuditError("Missing, malformed, or oversized GLB JSON chunk.")
            package.json_bytes += json_size
            if package.json_bytes > MAX_TOTAL_JSON:
                raise AuditError("Aggregate JSON audit limit exceeded (128 MiB).")
            raw = read_exact(stream, json_size)
            remainder = total - (20 + json_size)
            if remainder:
                # We intentionally inspect only the first chunk after JSON.
                # Extra extension chunks (if any) are not decoded.
                chunk_size, chunk = struct.unpack("<I4s", read_exact(stream, 8))
                if chunk_size % 4 or chunk_size + 8 > remainder:
                    raise AuditError("Invalid GLB chunk length.")
                if chunk == b"BIN\0":
                    bin_size = chunk_size
        else:
            if total > MAX_JSON:
                raise AuditError("JSON exceeds the 16 MiB audit limit.")
            package.json_bytes += total
            if package.json_bytes > MAX_TOTAL_JSON:
                raise AuditError("Aggregate JSON audit limit exceeded (128 MiB).")
            raw = read_exact(stream, total)
    result = json.loads(raw.decode("utf-8"), object_pairs_hook=json_object, parse_constant=json_constant)
    if not isinstance(result, dict):
        raise AuditError("Root JSON value must be an object.")
    return result, bin_size


def resolve_uri(uri, model, package, findings, location):
    """Return (name, byte length) when safe/readable; otherwise report a finding."""
    if not isinstance(uri, str) or not uri:
        findings.add("error", "INVALID_URI", location, "URI must be a non-empty string.")
        return None, None
    if uri.startswith("data:"):
        header, sep, payload = uri.partition(",")
        if not sep or not header.endswith(";base64"):
            findings.add("error", "INVALID_DATA_URI", location, "Expected a base64 data URI.")
            return None, None
        try:
            return None, len(base64.b64decode(payload, validate=True))
        except (ValueError, binascii.Error):
            findings.add("error", "INVALID_DATA_URI", location, "Invalid base64 data URI.")
            return None, None
    if any(ord(x) < 32 or x == " " or x == "\\" for x in uri) or _BAD_ESCAPE.search(uri):
        findings.add("error", "INVALID_URI", location, "URI must use forward slashes and valid escaping, including percent-encoded spaces.")
        return None, None
    try:
        parts = urlsplit(uri)
    except ValueError:
        findings.add("error", "INVALID_URI", location, "Cannot parse URI.")
        return None, None
    if parts.scheme or parts.netloc or parts.path.startswith("/"):
        findings.add("error", "NONLOCAL_URI", location, "Absolute or remote URI is not a self-contained delivery dependency; no network access performed.")
        return None, None
    if "?" in uri or "#" in uri or not parts.path:
        findings.add("error", "URI_QUERY_FRAGMENT", location, "Query or fragment is not a portable local asset path.")
        return None, None
    if re.search(r"%2f|%5c", parts.path, re.I):
        findings.add("error", "INVALID_URI", location, "Encoded path separators are ambiguous across loaders.")
        return None, None
    try:
        decoded = unquote(parts.path, encoding="utf-8", errors="strict")
    except UnicodeError:
        findings.add("error", "INVALID_URI", location, "URI cannot be decoded as UTF-8.")
        return None, None
    path = list(PurePosixPath(model).parts[:-1])
    for piece in decoded.split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            if not path:
                findings.add("error", "ESCAPES_PACKAGE", location, "Relative resource escapes the delivered package.")
                return None, None
            path.pop()
        else:
            path.append(piece)
    name = "/".join(path)
    if not safe_member(name):
        findings.add("error", "NONPORTABLE_URI", location, "Resource name is unsafe or nonportable.")
        return None, None
    if name not in package.files:
        match = package.keys.get(portable_key(name))
        if match:
            findings.add("error", "CASE_MISMATCH", location, f"Expected {name!r}, package contains {match!r}.")
        else:
            findings.add("error", "MISSING_RESOURCE", location, f"Package does not contain {name!r}.")
        return None, None
    return name, package.size(name)


def positive_int(v, allow_zero=False):
    return type(v) is int and v >= (0 if allow_zero else 1)


def audit_model(package, name, findings):
    deps = set()
    try:
        root, bin_size = load_model(package, name)
    except (AuditError, OSError, RuntimeError, ValueError, UnicodeError, zipfile.BadZipFile, RecursionError) as exc:
        findings.add("error", "MODEL_READ", name, str(exc))
        return deps
    asset = root.get("asset")
    if not isinstance(asset, dict) or asset.get("version") != "2.0":
        findings.add("error", "MODEL_VERSION", name, "Expected glTF asset.version 2.0.")
    if root.get("extensionsRequired"):
        findings.add("warning", "EXTENSIONS_REQUIRED", name, "Extension-specific dependency semantics are outside this audit.")
    lengths = {}
    for field in ("buffers", "images", "bufferViews"):
        if field not in root:
            root[field] = []
        if not isinstance(root[field], list):
            findings.add("error", "INVALID_ARRAY", f"{name}#{field}", "Expected an array.")
            root[field] = []
    for i, buf in enumerate(root["buffers"]):
        where = f"{name}#buffers/{i}"
        if not isinstance(buf, dict):
            findings.add("error", "INVALID_OBJECT", where, "Expected an object.")
            continue
        length = buf.get("byteLength")
        if not positive_int(length):
            findings.add("error", "INVALID_BUFFER_LENGTH", where, "Expected a positive integer byteLength.")
        else:
            lengths[i] = length
        if "uri" not in buf:
            if i == 0 and bin_size is not None:
                if positive_int(length) and not length <= bin_size <= length + 3:
                    findings.add("error", "GLB_BIN_SIZE", where, f"BIN chunk size {bin_size} is incompatible with byteLength {length}.")
            else:
                findings.add("warning" if root.get("extensionsRequired") else "error", "MISSING_BUFFER_URI", where, "No URI or first GLB BIN chunk; may require extension-specific semantics.")
            continue
        dependency, size = resolve_uri(buf["uri"], name, package, findings, where + "/uri")
        if dependency:
            deps.add(dependency)
        if size is not None and positive_int(length) and length > size:
            findings.add("error", "TRUNCATED_BUFFER", where, f"Declared {length} bytes, only {size} available.")
    for i, view in enumerate(root["bufferViews"]):
        where = f"{name}#bufferViews/{i}"
        if not isinstance(view, dict):
            findings.add("error", "INVALID_OBJECT", where, "Expected an object.")
            continue
        index = view.get("buffer")
        offset = view.get("byteOffset", 0)
        length = view.get("byteLength")
        if not positive_int(index, True) or index >= len(root["buffers"]):
            findings.add("error", "INVALID_VIEW_BUFFER", where, "buffer index is outside buffers array.")
        elif not positive_int(offset, True) or not positive_int(length):
            findings.add("error", "INVALID_VIEW_RANGE", where, "Expected nonnegative offset and positive length.")
        elif index in lengths and offset + length > lengths[index]:
            findings.add("error", "VIEW_OUT_OF_RANGE", where, "Byte range exceeds declared buffer length.")
    for i, image in enumerate(root["images"]):
        where = f"{name}#images/{i}"
        if not isinstance(image, dict):
            findings.add("error", "INVALID_OBJECT", where, "Expected an object.")
            continue
        if ("uri" in image) == ("bufferView" in image):
            findings.add("error", "IMAGE_SOURCE", where, "Expected exactly one URI or bufferView.")
            continue
        if "uri" in image:
            dependency, _ = resolve_uri(image["uri"], name, package, findings, where + "/uri")
            if dependency:
                deps.add(dependency)
        else:
            v = image["bufferView"]
            if not positive_int(v, True) or v >= len(root["bufferViews"]):
                findings.add("error", "IMAGE_VIEW", where, "Image bufferView is out of range.")
            if not isinstance(image.get("mimeType"), str) or not image["mimeType"]:
                findings.add("error", "IMAGE_MIME", where, "Embedded image requires mimeType.")
    return deps


def run(path):
    findings = Findings()
    try:
        package = Package(path, findings)
    except (AuditError, OSError, RuntimeError, zipfile.BadZipFile, ValueError) as exc:
        findings.add("error", "PACKAGE_READ", ".", str(exc))
        return {"version": VERSION, "models": [], "findings": findings.items, "omitted": findings.omitted}
    try:
        names = sorted(n for n in package.files if n.lower().endswith((".gltf", ".glb")))
        if hasattr(package, "single"):
            names = [n for n in names if n == package.single]
        if not names:
            findings.add("error", "NO_MODELS", ".", "No portable .gltf or .glb model found.")
        models = []
        if len(names) > MAX_MODELS:
            findings.add("error", "MODEL_LIMIT", ".", f"Package has {len(names)} models; audit limited to {MAX_MODELS}.")
        for name in names[:MAX_MODELS]:
            deps = sorted(audit_model(package, name, findings))
            models.append({"model": name, "dependency_count": len(deps),
                           "dependency_bytes": sum(package.size(n) for n in deps), "dependencies": deps})
        return {"version": VERSION, "models": models, "findings": findings.items, "omitted": findings.omitted}
    finally:
        package.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", help="Directory, ZIP, glTF, or GLB to audit")
    parser.add_argument("--json", action="store_true", help="Render machine-readable findings and dependency manifest")
    parser.add_argument("--strict", action="store_true", help="Return nonzero for warnings as well as errors")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    report = run(args.package)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        for model in report["models"]:
            print(f'{model["model"]!r}: {model["dependency_count"]} local assets, {model["dependency_bytes"]:,} bytes')
            for dep in model["dependencies"]:
                print(f'  {dep!r}')
        for item in report["findings"]:
            print(f'{item["severity"].upper()} {item["code"]} {item["path"]!r}: {item["message"]!r}')
        if report["omitted"]:
            print(f'WARNING: {report["omitted"]} additional findings omitted.')
        print(f'{len(report["models"])} model(s); {len(report["findings"])} finding(s).')
    return 1 if report["omitted"] or any(i["severity"] == "error" or args.strict for i in report["findings"]) else 0


if __name__ == "__main__":
    sys.exit(main())

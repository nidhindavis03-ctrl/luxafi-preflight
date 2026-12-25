#!/usr/bin/env python3
"""Offline CSV producer/consumer contract validation."""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
import io
import json
from pathlib import Path
import re
import sys

VERSION = "0.1.0"
MAX_CSV_BYTES = 20 * 1024 * 1024
MAX_SCHEMA_BYTES = 256 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 512
MAX_FINDINGS = 500
MAX_FIELD = 131_072
TYPES = {"string", "integer", "decimal", "date", "boolean"}
INT = re.compile(r"[+-]?[0-9]+\Z")
DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)\Z")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
DELIMITERS = {",", ";", "\t", "|"}

class ContractError(ValueError):
    pass

def bounded_read(path, limit):
    if path.is_symlink() or not path.is_file():
        raise ContractError("Input must be a regular non-symlink file.")
    if path.stat().st_size > limit:
        raise ContractError(f"Input exceeds {limit} byte limit.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ContractError(f"Input exceeds {limit} byte limit.")
    return data.decode("utf-8-sig")

def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("Duplicate JSON object key.")
        result[key] = value
    return result

def load_contract(path):
    try:
        schema = json.loads(bounded_read(path, MAX_SCHEMA_BYTES), object_pairs_hook=no_duplicates,
                            parse_constant=lambda _: (_ for _ in ()).throw(ContractError("Nonfinite JSON number.")))
    except (json.JSONDecodeError, RecursionError) as e:
        raise ContractError("Invalid or over-nested JSON contract.") from e
    allowed = {"columns", "delimiter", "allow_extra", "exact_order", "spreadsheet_risk"}
    if not isinstance(schema, dict) or set(schema) - allowed:
        raise ContractError("Contract must be an object containing only documented keys.")
    delimiter = schema.get("delimiter", ",")
    if not isinstance(delimiter, str) or delimiter not in DELIMITERS:
        raise ContractError("Delimiter must be comma, semicolon, tab or pipe.")
    for key in ("allow_extra", "exact_order", "spreadsheet_risk"):
        if key in schema and type(schema[key]) is not bool:
            raise ContractError(f"{key} must be boolean.")
    columns = schema.get("columns")
    if not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS:
        raise ContractError(f"columns must contain 1–{MAX_COLUMNS} entries.")
    names = set()
    for col in columns:
        if not isinstance(col, dict) or set(col) - {"name", "type", "required", "unique"}:
            raise ContractError("Column must be an object containing only documented keys.")
        name = col.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 256 or any(c in name for c in "\r\n\x00"):
            raise ContractError("Column name must be nonempty text, <=256 characters, without linebreaks/NUL.")
        if name in names:
            raise ContractError("Duplicate contract column.")
        names.add(name)
        kind = col.get("type", "string")
        if not isinstance(kind, str) or kind not in TYPES:
            raise ContractError("Unsupported column type.")
        for key in ("required", "unique"):
            if key in col and type(col[key]) is not bool:
                raise ContractError(f"Column {key} must be boolean.")
    return schema

def lexical_error(text, delimiter):
    """A narrow quote dialect: double quotes, doubled escapes, CR/LF/CRLF."""
    state = "start"
    line = 1
    i = 0
    while i < len(text):
        c = text[i]
        if c == "\x00":
            return line, "NUL byte is not allowed."
        if c in "\r\n":
            if state != "quoted":
                state = "start"
            if c == "\r" and i + 1 < len(text) and text[i+1] == "\n":
                i += 1
            line += 1
        elif state == "quoted":
            if c == '"':
                state = "after_quote"
        elif state == "after_quote":
            if c == '"':
                state = "quoted"
            elif c == delimiter:
                state = "start"
            else:
                return line, "Expected delimiter or record end after closing quote."
        elif c == delimiter:
            state = "start"
        elif c == '"':
            if state != "start":
                return line, "Quote inside an unquoted field."
            state = "quoted"
        else:
            state = "unquoted"
        i += 1
    if state == "quoted":
        return line, "Unclosed quoted field."
    return None

def valid_type(value, kind):
    if kind == "string":
        return True
    if kind == "boolean":
        return value in {"true", "false"}
    if kind == "integer":
        return bool(INT.fullmatch(value))
    if kind == "decimal":
        if not DECIMAL.fullmatch(value):
            return False
        try:
            return Decimal(value).is_finite()
        except InvalidOperation:
            return False
    if kind == "date":
        if not DATE.fullmatch(value):
            return False
        try:
            date.fromisoformat(value)
            return True
        except ValueError:
            return False
    return False

def spreadsheet_like(value):
    # Conservative warning only; never evaluates or changes a value.
    return bool(value) and (
        value[0] in "\t\r\n" or
        value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
    )

def check(data_path, schema):
    findings = []
    counts = Counter()
    rows = 0
    width = 0
    def add(severity, code, message, line=None, column=None):
        counts[severity] += 1
        if len(findings) < MAX_FINDINGS:
            entry = dict(severity=severity, code=code, message=message)
            if line is not None:
                entry["line"] = line
            if column is not None:
                entry["column"] = column
            findings.append(entry)

    def report():
        return dict(version=VERSION, rows=rows, header_columns=width, errors=counts["error"],
                    warnings=counts["warning"], findings=findings,
                    omitted_findings=sum(counts.values()) - len(findings))

    text = bounded_read(data_path, MAX_CSV_BYTES)
    delimiter = schema.get("delimiter", ",")
    error = lexical_error(text, delimiter)
    if error:
        add("error", "malformed-quote", error[1], error[0])
        return report()
    # Explicit newline handling preserves embedded quoted line breaks.
    old_limit = csv.field_size_limit(MAX_FIELD)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        try:
            headers = next(reader)
        except StopIteration:
            add("error", "missing-header", "CSV header is missing.")
            return report()
        width = len(headers)
        if not headers or width > MAX_COLUMNS:
            add("error", "header-width", "Invalid header column count.", 1)
            return report()
        counts_headers = Counter(headers)
        if any(not h.strip() for h in headers):
            add("error", "blank-header", "Header names must not be blank.", 1)
        if any(n > 1 for n in counts_headers.values()):
            add("error", "duplicate-header", "A header is present more than once.", 1)
        col_defs = schema["columns"]
        expected = [col["name"] for col in col_defs]
        if any(name not in counts_headers for name in expected):
            add("error", "missing-column", "One or more contract columns are missing.", 1)
        if not schema.get("allow_extra", False) and any(h not in expected for h in headers):
            add("error", "unexpected-column", "One or more extra columns are not allowed.", 1)
        if schema.get("exact_order", True):
            common = [h for h in headers if h in expected]
            if common != [n for n in expected if n in counts_headers]:
                add("error", "column-order", "Contract columns appear in the wrong relative order.", 1)
        if schema.get("spreadsheet_risk", False):
            for idx, value in enumerate(headers, 1):
                if spreadsheet_like(value):
                    add("warning", "spreadsheet-risk", "Formula-like header; review spreadsheet import.", 1, idx)
        positions = {h: i for i,h in enumerate(headers) if counts_headers[h] == 1}
        checks = [(positions[col["name"]], col) for col in col_defs if col["name"] in positions]
        unique = {idx: set() for idx,col in checks if col.get("unique", False)}
        for row in reader:
            line = reader.line_num
            rows += 1
            if rows > MAX_ROWS:
                rows -= 1
                add("error", "row-limit", f"Row limit {MAX_ROWS} exceeded.", line)
                break
            if len(row) != width:
                add("error", "row-width", "A record has a different number of fields than the header.", line)
                continue
            if schema.get("spreadsheet_risk", False):
                for idx, value in enumerate(row, 1):
                    if spreadsheet_like(value):
                        add("warning", "spreadsheet-risk", "Formula-like value; review spreadsheet import.", line, idx)
            for idx, col in checks:
                value = row[idx]
                if not value.strip():
                    if col.get("required", False):
                        add("error", "required-value", "Required value is blank.", line, idx+1)
                    continue
                if not valid_type(value, col.get("type", "string")):
                    add("error", "wrong-type", f"Expected {col.get('type','string')} value.", line, idx+1)
                if idx in unique:
                    if value in unique[idx]:
                        add("error", "duplicate-value", "Unique value occurs more than once.", line, idx+1)
                    unique[idx].add(value)
    except csv.Error:
        add("error", "parse-error", "CSV parsing failed or field exceeds limit.", reader.line_num)
    finally:
        csv.field_size_limit(old_limit)
    return report()

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("contract", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Return failure on warnings as well as errors")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    try:
        schema = load_contract(args.contract)
        report = check(args.csv, schema)
    except (OSError, UnicodeError, ContractError) as e:
        # Avoid printing data/error input values in reports.
        message = str(e) if isinstance(e, ContractError) else "Input unavailable or invalid UTF-8."
        print(f"CSVContract input error: {message}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        print(f"CSVContract {VERSION}: {report['rows']} records, {report['errors']} errors, {report['warnings']} warnings")
        for item in report["findings"]:
            place = f"line {item['line']}" if "line" in item else "input"
            if "column" in item:
                place += f", column {item['column']}"
            print(f"{item['severity'].upper()} {item['code']} ({place}): {item['message']}")
        if report["omitted_findings"]:
            print(f"{report['omitted_findings']} more findings omitted.")
    return 1 if report["errors"] or (args.strict and report["warnings"]) else 0

if __name__ == "__main__":
    raise SystemExit(main())

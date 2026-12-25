# CSVContract 0.1.0

A dependency-free, read-only preflight for a CSV file passed between a producer and a consumer who agree that specific columns, values and types must be present. This tool checks the handoff before import; it is not a data cleaning or conversion tool.

## Motivation

- [Apache DataFusion #12852](https://github.com/apache/datafusion/issues/12852) reported duplicate header handling dropping duplicate columns from the expected schema, making record widths inconsistent. CSVContract rejects duplicate headers before silent interpretation.
- [pandas #47718](https://github.com/pandas-dev/pandas/issues/47718) discusses inconsistent duplicate column behavior and the need to reject accidental duplicate columns introduced by preprocessing.
- [CsvHelper #1953](https://github.com/JoshClose/CsvHelper/issues/1953) describes quotes inside unquoted values being rejected by a strict consumer. This demonstrates why explicitly agreeing a dialect is important; CSVContract reports stray or unclosed quotes rather than attempting automatic repair.
- [OWASP CSV Injection](https://community.owasp.org/attacks/CSV_Injection) explains spreadsheet formula interpretation risks. Optional warnings identify formula-like prefixes; they are **not** a security guarantee or sanitization.

These are reported workflow problems, not evidence that upstream bugs remain open, that CSVContract fixes another project, or that CSVContract has users. [Frictionless Framework validate](https://framework.frictionlessdata.io/docs/console/validate.html) has more comprehensive schema/data validation and [csvkit csvclean](https://csvkit.readthedocs.io/en/latest/scripts/csvclean.html) handles common CSV length errors and repairs. CSVContract focuses on dependency-free local command-line contract gates, with no raw field values in findings.

## Quick start

Python 3.10+ (tested on Python 3.12.16 on Linux). No network, account, external package or installation required.

```sh
python csvcontract.py examples/valid.csv examples/contract.json --strict
python csvcontract.py examples/broken.csv examples/contract.json --json
python -m unittest discover -s tests -v
```

Both example datasets contain entirely fictional sample IDs, mathematical constants and dates. They have no customer or order records. The first command should return exit 0; the second should return exit 1 with five errors and one warning.

## Contract format

```json
{
  "delimiter": ",",
  "allow_extra": false,
  "exact_order": true,
  "spreadsheet_risk": false,
  "columns": [
    {"name": "id", "required": true, "unique": true, "type": "string"},
    {"name": "iteration_count", "required": true, "type": "integer"},
    {"name": "fictional_date", "type": "date"}
  ]
}
```

All listed column names must exist in the header, including those whose values may be blank. Header names are exact and case-sensitive. Defaults shown above apply if omitted. Extra columns are rejected by default; when allowed, order validation considers only listed columns. Required values must contain non-whitespace text. Blank optional values skip type and uniqueness checks. Uniqueness is based on exact source text, not normalized or converted values (e.g. 001 differs from 1).

Types:
- string: any nonblank text (blank accepted if optional)
- integer: ASCII decimal digits with optional leading sign
- decimal: plain finite decimal digits, optional sign/decimal point (not exponent notation or grouping separators)
- date: YYYY-MM-DD calendar date
- boolean: exactly true or false

Input is UTF-8, optional initial BOM, standard doubled quotes and quoted multiline fields, with LF/CRLF/CR line endings. Explicit supported delimiters: comma, semicolon, tab, pipe. The strict double-quote dialect is inspired by [RFC 4180](https://www.rfc-editor.org/rfc/rfc4180), an informational common format description; accepting other delimiters, Unicode and LF/CR means this is not a formal compliance validator. See also [Python csv documentation](https://docs.python.org/3/library/csv.html). Quoting does not protect a cell from spreadsheet formula evaluation. The optional heuristic warns even for some benign negative numbers; review cell handling in the actual consumer. It deliberately does not execute formulas, modify, repair or upload files.

## Output and limits

exit 0: no errors, or warnings only without strict mode. exit 1: invalid data, or warnings with --strict. exit 2: invalid/unreadable contract or non-UTF-8/unreadable input, CLI misuse, or file size limit. JSON output includes record counts, total errors/warnings, up to 500 findings and number omitted. For multiline records the line is the physical line where parsing ends; quote errors report the physical error line. Raw data and filenames are not emitted in the report. Width-mismatched rows are not type-checked. Duplicate header columns are not mapped ambiguously.

Limitations: 20 MiB CSV and 256 KiB contract, 100,000 records, 512 header columns, 131,072 characters per field. Input must be a stable regular local file, not a symlink, live stream, archive, or changing/untrusted filesystem. Files within limits are read into memory; this is not a large-data streaming validator. No schema inference, cross-file or compound-key validation, locale-aware date/numeric validation, arbitrary escape dialects, spreadsheet app simulation, or actual importer integration. A pass proves only the listed contract rules, not accuracy or safety of the data. A header-only dataset may pass. Validate actual downstream behavior separately.

## Review and maintenance

60 regression tests cover clean and malformed quoting, header boundaries, schema semantics, Unicode and BOM, line endings, required/unique values, date/number types, bounded input, warning/strict behavior, and CLI JSON/read-only hashes. Run these on supported environments before release. Report bugs using synthetic inputs; do not share client data.

Licensed under the MIT License; see the repository LICENSE.

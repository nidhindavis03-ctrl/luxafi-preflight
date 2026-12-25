# MediaHandoffCheck 0.1.0

A small, read-only command-line preflight for **still-image delivery folders**:
product photography, designer exports, real-estate visuals and other jobs with a
known list of required output assets. Compare the delivery against a CSV checklist
before sending it to a client or another production workstation.

## Why this exists

- An actual [Pillow issue #6342](https://github.com/python-pillow/Pillow/issues/6342)
  reported a PNG that passed the library's file integrity check but failed pixel
  decoding. This checker runs both operations, rather than treating a readable
  header as proof of a decodable image.
- [Doxygen issue #8129](https://github.com/doxygen/doxygen/issues/8129)
  describes failures caused by image-path casing. Exact path matching and
  case/Unicode collision checks help catch mismatches before an asset folder
  crosses operating systems.
- [Pillow Image reference](https://pillow.readthedocs.io/en/stable/reference/Image.html)
  and [Microsoft filename rules](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)
  inform decoder and filename checks. These issues are examples of real workflows,
  not evidence of demand for this particular tool or claims to fix the upstream projects.

Pillow already provides image inspection and decoding, and tools such as ImageMagick
provide image metadata and inspection. MediaHandoffCheck wraps still-image
inspection into a delivery checklist, with exact expected filenames, per-file
requirements and automation-friendly pass/fail output.

## Installation

Python 3.10+ and Pillow, with Python 3.12.16 and Pillow 13.0.0 used in our test.
Create an isolated virtual environment.

```sh
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Once the dependency is installed, the tool itself makes no network requests and
does not modify the manifest, images or folders. It reads from the input paths
and outputs findings to stdout.

## Usage

Prepare a UTF-8 CSV with `path` as a required column; other columns are optional.
Paths are relative to the delivery root and use forward slashes. Column order
does not matter; omit a constraint or leave its cell empty if not applicable.

```csv
path,width,height,mode,max_bytes,sha256
hero.png,320,180,RGB,100000,
details/detail.png,160,160,RGBA,100000,
```

Then run:

```sh
python mediahandoff.py examples/delivery examples/manifest.csv --strict
python mediahandoff.py examples/delivery examples/manifest.csv --json
python mediahandoff.py examples/delivery examples/manifest.csv --max-bytes 100000
```

The example contains synthetic images, not customer material.

- `width` and `height`: exact stored pixel sizes, positive integers. The tool does not rotate according to EXIF orientation.
- `mode`: exact Pillow color mode (e.g. RGB, RGBA, CMYK, L, P, I;16); not a color-space/ICC profile certification.
- `max_bytes`: positive integer per-file ceiling; global `--max-bytes` uses the stricter limit.
- `sha256`: optional known byte-level digest of a specific completed export, exactly 64 hex characters. Useful when independent checksums are available.

### Result

Errors fail the command (exit 1). Warnings include extra image files and groups
of byte-identical files, because duplicates/extras can be intentional. With
`--strict`, any warning also fails. Exit 2 denotes command-line usage error or
missing Pillow. JSON output has counts and a structured findings array.

### What it validates

- Missing expected files, duplicate manifest paths, extra recognized image files.
- Exact case/normalization mismatches and conservative cross-platform path collisions.
- Absolute, parent-directory, reserved-device, or Windows-unsafe path names.
- Symlink/junction and nonregular-file entries are refused; ordinary folders only.
- Recognized PNG, JPEG, WebP, BMP, GIF, TIFF; actual image format must match extension.
- Decoder validation via Pillow verify and subsequent full pixel load for single-frame images.
- Dimensions, color mode, optional byte size and expected SHA-256.
- Exact duplicate content via SHA-256. This is not visual similarity detection.

### Limitations and safety

- This is a preview, not a comprehensive security scanner or quality guarantee.
  It does not assess the visual composition, color fidelity, EXIF/IPTC/ICC profiles,
  blur, edit quality, licensing, animation, or assess layered/RAW formats.
  Multi-frame files produce an error rather than a misleading pass.
- Non-image files with unrecognized extensions are ignored by default (unless
  incorrectly named in the manifest). Supported format availability depends on
  Pillow's build. Modern Windows/macOS behavior has not been directly tested.
- Intended for a trusted, stable local directory. Do not audit a directory being
  concurrently modified. It cannot guarantee all filesystem normalization,
  reserved-name and path-length behavior across operating systems, especially
  when a destination root is substantially longer than the local root.
- Limits: 2 MiB manifest, 20,000 directory entries, 512 MiB per file, 2 GiB
  cumulative input size, 40 million pixels per image; limits yield an error.
  They reduce accidental resource exhaustion but are not a security sandbox.

## Run regression tests

```sh
python -m unittest discover -s tests -v
```

## Publication status

Early open-source release. Licensed under MIT; see the repository LICENSE.

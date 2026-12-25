import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import mediahandoff as m

class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.delivery = self.base / "delivery"
        self.delivery.mkdir()
        self.manifest = self.base / "manifest.csv"

    def tearDown(self):
        self.tmp.cleanup()

    def image(self, rel="photo.png", format=None, mode="RGB", size=(12, 10), color=None):
        path = self.delivery / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new(mode, size, color=color).save(path, format=format)
        return path

    def write(self, rows, headers=("path", "width", "height", "mode", "max_bytes", "sha256")):
        with self.manifest.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            writer.writerows(rows)

    def check(self, max_bytes=None):
        return m.audit(self.delivery, self.manifest, max_bytes)[0]

    def codes(self, *args):
        return {f.code for f in self.check(*args)}

    def test_valid_nested_with_hash(self):
        photo = self.image("unit 1/hero.png")
        self.write([["unit 1/hero.png", 12, 10, "RGB", 1000, hashlib.sha256(photo.read_bytes()).hexdigest()]])
        self.assertEqual(self.check(), [])

    def test_missing(self):
        self.write([["missing.png"]], ("path",))
        self.assertIn("MISSING_FILE", self.codes())

    def test_unexpected(self):
        self.image("one.png")
        self.image("two.png", color="blue")
        self.write([["one.png"]], ("path",))
        self.assertIn("UNEXPECTED_FILE", self.codes())

    def test_duplicate_expected(self):
        self.image()
        self.write([["photo.png"], ["photo.png"]], ("path",))
        self.assertIn("DUPLICATE_EXPECTED", self.codes())

    def test_duplicate_bytes(self):
        self.image("photo.png")
        self.image("copy.png")
        self.write([["photo.png"], ["copy.png"]], ("path",))
        self.assertIn("DUPLICATE_CONTENT", self.codes())

    def test_corrupt_header(self):
        (self.delivery / "photo.png").write_bytes(b"Not a PNG")
        self.write([["photo.png"]], ("path",))
        self.assertIn("DECODE_ERROR", self.codes())

    def test_truncated_jpeg(self):
        p = self.image("photo.jpg", size=(100, 100))
        p.write_bytes(p.read_bytes()[:-50])
        self.write([["photo.jpg"]], ("path",))
        self.assertIn("DECODE_ERROR", self.codes())

    def test_truncated_png(self):
        p = self.image("photo.png", size=(100, 100))
        p.write_bytes(p.read_bytes()[:60])
        self.write([["photo.png"]], ("path",))
        self.assertIn("DECODE_ERROR", self.codes())

    def test_format_mismatch(self):
        self.image("photo.jpg", format="PNG")
        self.write([["photo.jpg"]], ("path",))
        self.assertIn("FORMAT_MISMATCH", self.codes())

    def test_dimension_and_mode(self):
        self.image()
        self.write([["photo.png",12,11,"RGBA","",""]])
        self.assertTrue({"HEIGHT","MODE"} <= self.codes())

    def test_global_and_row_limits(self):
        self.image()
        self.write([["photo.png","","","",3,""]])
        self.assertIn("SIZE", self.codes(1000))
        self.write([["photo.png","","","",1000,""]])
        self.assertIn("SIZE", self.codes(3))

    def test_hash_mismatch(self):
        self.image()
        self.write([["photo.png","","","","","a"*64]])
        self.assertIn("HASH_MISMATCH", self.codes())

    def test_case_mismatch(self):
        self.image("PHOTO.png")
        self.write([["photo.png"]], ("path",))
        self.assertIn("EXPECTED_CASE", self.codes())

    def test_case_collision(self):
        self.image("Photo.png")
        self.image("photo.png", color="blue")
        if len(list(self.delivery.iterdir())) != 2:
            self.skipTest("case-insensitive file system")
        self.write([["Photo.png"],["photo.png"]], ("path",))
        self.assertTrue({"PATH_COLLISION","EXPECTED_COLLISION"} <= self.codes())

    def test_manifest_escape(self):
        self.write([["../photo.png"],["/photo.png"],["C:/photo.png"]], ("path",))
        self.assertIn("MANIFEST_PATH", self.codes())

    def test_reserved_manifest(self):
        self.write([["AUX.png"],["COM¹/photo.png"]], ("path",))
        self.assertIn("MANIFEST_PATH", self.codes())

    def test_schema_error(self):
        self.write([["photo.png", "x"]], ("path","unknown"))
        self.assertIn("MANIFEST_READ", self.codes())

    def test_invalid_dimension(self):
        self.write([["photo.png", "-1"]], ("path","width"))
        self.assertIn("MANIFEST_VALUE", self.codes())

    def test_symlink_is_not_read(self):
        other = self.base / "outside.png"
        Image.new("RGB",(12,10)).save(other)
        try:
            (self.delivery / "photo.png").symlink_to(other)
        except OSError:
            self.skipTest("symlinks not available")
        self.write([["photo.png"]], ("path",))
        self.assertTrue({"LINK_SKIPPED","MISSING_FILE"} <= self.codes())

    def test_directory_symlink_is_not_followed(self):
        other = self.base / "outside"
        other.mkdir()
        Image.new("RGB",(12,10)).save(other / "photo.png")
        try:
            (self.delivery / "link").symlink_to(other, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks not available")
        self.write([["link/photo.png"]], ("path",))
        self.assertTrue({"LINK_SKIPPED","MISSING_FILE"} <= self.codes())

    def test_no_multiframe(self):
        p = self.delivery / "photo.gif"
        Image.new("RGB",(12,10), "red").save(p, save_all=True,
                                            append_images=[Image.new("RGB",(12,10),"blue")])
        self.write([["photo.gif"]], ("path",))
        self.assertIn("MULTIFRAME", self.codes())

    def test_safety_size_cap(self):
        self.image()
        self.write([["photo.png"]], ("path",))
        with patch.object(m, "MAX_FILE", 1):
            self.assertIn("AUDIT_LIMIT", self.codes())

    def test_safety_pixel_cap(self):
        self.image()
        self.write([["photo.png"]], ("path",))
        with patch.object(m, "MAX_PIXELS", 1):
            self.assertIn("PIXEL_LIMIT", self.codes())

    def test_non_image_not_unexpected(self):
        self.image()
        (self.delivery / "notes.txt").write_text("Delivery note")
        self.write([["photo.png"]], ("path",))
        self.assertEqual(self.check(), [])

    def test_unicode_normalization_collision(self):
        original = "caf\u00e9.png"
        decomposed = "cafe\u0301.png"
        self.image(original)
        self.image(decomposed, color="blue")
        if len(list(self.delivery.iterdir())) != 2:
            self.skipTest("file system normalizes Unicode")
        self.write([[original], [decomposed]], ("path",))
        self.assertTrue({"PATH_COLLISION", "EXPECTED_COLLISION"} <= self.codes())

    def test_unicode_normalization_mismatch(self):
        original = "caf\u00e9.png"
        decomposed = "cafe\u0301.png"
        self.image(original)
        self.write([[decomposed]], ("path",))
        self.assertIn("EXPECTED_CASE", self.codes())

    def test_unsafe_manifest_characters(self):
        self.write([["path/invalid?.png"],["font ./photo.png"],["dir\\photo.png"]], ("path",))
        self.assertEqual(sum(f.code == "MANIFEST_PATH" for f in self.check()), 3)

    def test_malformed_csv(self):
        self.manifest.write_text('path,width\n"photo.png,20', encoding="utf-8")
        self.assertIn("MANIFEST_READ", self.codes())

    def test_wrong_csv_column_count(self):
        self.write([["photo.png", "12", "10"]], ("path", "width"))
        self.assertIn("MANIFEST_ROW", self.codes())

    def test_manifest_size_budget(self):
        self.write([["photo.png"]], ("path",))
        with patch.object(m, "MAX_MANIFEST", 2):
            self.assertIn("MANIFEST_READ", self.codes())

    def test_scan_entry_budget(self):
        self.image("one.png")
        self.image("two.png")
        self.write([["one.png"],["two.png"]], ("path",))
        with patch.object(m, "MAX_ENTRIES", 1):
            self.assertIn("SCAN_LIMIT", self.codes())

    def test_total_input_budget(self):
        p = self.image("one.png")
        self.image("two.png")
        self.write([["one.png"],["two.png"]], ("path",))
        with patch.object(m, "MAX_TOTAL", p.stat().st_size):
            self.assertIn("AUDIT_LIMIT", self.codes())

    def test_unsupported_decoder_not_used(self):
        (self.delivery / "photo.png").write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 100\n")
        self.write([["photo.png"]], ("path",))
        self.assertIn("DECODE_ERROR", self.codes())

    def test_root_symlink_rejected(self):
        link = self.base / "link"
        try:
            link.symlink_to(self.delivery, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks not available")
        self.image()
        self.write([["photo.png"]], ("path",))
        found, _, _ = m.audit(link, self.manifest)
        self.assertIn("ROOT", {f.code for f in found})

    def cli(self, *flags):
        return subprocess.run([sys.executable, str(Path(m.__file__)), str(self.delivery), str(self.manifest), *flags],
                              capture_output=True, text=True)

    def test_cli_json_pass(self):
        self.image()
        self.write([["photo.png"]], ("path",))
        p = self.cli("--json", "--strict")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["errors"], 0)

    def test_cli_strict_warn_nonzero(self):
        self.image("one.png")
        self.image("two.png")
        self.write([["one.png"]], ("path",))
        self.assertEqual(self.cli().returncode, 0)
        self.assertEqual(self.cli("--strict").returncode, 1)

    def test_cli_missing_nonzero(self):
        self.write([["photo.png"]], ("path",))
        p = self.cli("--json")
        self.assertEqual(p.returncode, 1)
        self.assertIn("MISSING_FILE", [f["code"] for f in json.loads(p.stdout)["findings"]])

if __name__ == "__main__":
    unittest.main()

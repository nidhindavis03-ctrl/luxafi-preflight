import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile
from pathlib import Path

import gltfcheck


def model(**kwargs):
    return {"asset": {"version": "2.0"}, **kwargs}


def glb(obj, bin_data=None):
    data = json.dumps(obj).encode()
    data += b" " * (-len(data) % 4)
    chunks = struct.pack("<I4s", len(data), b"JSON") + data
    if bin_data is not None:
        bin_data += b"\x00" * (-len(bin_data) % 4)
        chunks += struct.pack("<I4s", len(bin_data), b"BIN\0") + bin_data
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def save(self, filename, content):
        path = self.root / filename
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        return path

    def report(self, path=None):
        return gltfcheck.run(path or self.root)

    def codes(self, path=None):
        return {x["code"] for x in self.report(path)["findings"]}

    def test_valid_directory_manifest(self):
        self.save("models/a.gltf", model(buffers=[{"uri": "../mesh.bin", "byteLength": 4}],
                                         images=[{"uri": "../images/a%20b.png"}]))
        self.save("mesh.bin", b"ABCD")
        self.save("images/a b.png", b"example header not decoded")
        r = self.report()
        self.assertFalse(r["findings"])
        self.assertEqual(r["models"][0]["dependencies"], ["images/a b.png", "mesh.bin"])
        self.assertEqual(r["models"][0]["dependency_count"], 2)

    def test_missing_buffer_and_image(self):
        self.save("a.gltf", model(buffers=[{"uri": "x.bin", "byteLength": 4}],
                                  images=[{"uri": "y.png"}]))
        self.assertEqual([f["code"] for f in self.report()["findings"]], ["MISSING_RESOURCE"] * 2)

    def test_case_mismatch(self):
        self.save("a.gltf", model(images=[{"uri": "Image.PNG"}]))
        self.save("image.png", b"blob")
        self.assertIn("CASE_MISMATCH", self.codes())

    def test_case_and_directory_collisions_zip(self):
        with zipfile.ZipFile(self.root / "a.zip", "w") as z:
            z.writestr("a.gltf", json.dumps(model()))
            z.writestr("Image/a.png", b"one")
            z.writestr("image/b.png", b"two")
            z.writestr("Image/A.PNG", b"three")
        codes = self.codes(self.root / "a.zip")
        self.assertTrue({"CASE_COLLISION", "DIRECTORY_CASE_COLLISION"} <= codes)

    def test_zip_file_directory_collision(self):
        with zipfile.ZipFile(self.root / "a.zip", "w") as z:
            z.writestr("a.gltf", json.dumps(model()))
            z.writestr("data", b"one")
            z.writestr("Data/b.png", b"two")
        self.assertIn("FILE_DIRECTORY_COLLISION", self.codes(self.root / "a.zip"))

    def test_missing_buffer_uri(self):
        self.save("a.gltf", model(buffers=[{"byteLength": 1}]))
        finding, = self.report()["findings"]
        self.assertEqual(finding["code"], "MISSING_BUFFER_URI")
        self.assertEqual(finding["severity"], "error")

    def test_extension_uri_absence_warns(self):
        self.save("a.gltf", model(buffers=[{"byteLength": 1}], extensionsRequired=["EXT_meshopt_compression"]))
        self.assertIn("MISSING_BUFFER_URI", self.codes())
        self.assertTrue(all(f["severity"] == "warning" for f in self.report()["findings"]))

    def test_path_traversal(self):
        self.save("a.gltf", model(images=[{"uri": "%2e%2e/out.png"}]))
        self.assertIn("ESCAPES_PACKAGE", self.codes())

    def test_remote_paths_no_fetch(self):
        self.save("a.gltf", model(images=[{"uri": "https://example.invalid/x.png"},
                                         {"uri": "file:///tmp/a.png"}, {"uri": "/x.png"}]))
        self.assertEqual([f["code"] for f in self.report()["findings"]], ["NONLOCAL_URI"] * 3)

    def test_uri_escape_validation(self):
        self.save("a.gltf", model(images=[{"uri": "x#y.png"}, {"uri": "a b.png"},
                                         {"uri": "x%ZZ.png"}, {"uri": "x%2Fy.png"},
                                         {"uri": "x%FF.png"}, {"uri": "//[bad"}]))
        self.assertEqual(len(self.report()["findings"]), 6)

    def test_external_buffer_short(self):
        self.save("a.gltf", model(buffers=[{"byteLength": 8, "uri": "a.bin"}]))
        self.save("a.bin", b"ABCD")
        self.assertIn("TRUNCATED_BUFFER", self.codes())

    def test_buffer_view_bounds(self):
        self.save("a.gltf", model(buffers=[{"byteLength": 3, "uri": "data:application/octet-stream;base64,QUJD"}],
                                  bufferViews=[{"buffer":0, "byteOffset":2, "byteLength":2}]))
        self.assertEqual(self.codes(), {"VIEW_OUT_OF_RANGE"})

    def test_bad_buffer_metadata(self):
        self.save("a.gltf", model(buffers=[{"byteLength": True, "uri": "data:application/octet-stream;base64,QUJD"}],
                                  bufferViews=[{"buffer":99, "byteLength":1}]))
        self.assertEqual(self.codes(), {"INVALID_BUFFER_LENGTH", "INVALID_VIEW_BUFFER"})

    def test_invalid_base64(self):
        self.save("a.gltf", model(buffers=[{"byteLength":4,"uri":"data:application/octet-stream;base64,NOT!"}]))
        self.assertIn("INVALID_DATA_URI", self.codes())

    def test_image_view_errors(self):
        self.save("a.gltf", model(images=[{"bufferView": 2}, {"uri": "x", "bufferView":0}]))
        self.assertEqual(self.codes(), {"IMAGE_VIEW", "IMAGE_MIME", "IMAGE_SOURCE"})

    def test_valid_glb_with_padding(self):
        self.save("a.glb", glb(model(buffers=[{"byteLength": 5}]), b"ABCDE"))
        self.assertFalse(self.codes())

    def test_glb_external_dependency(self):
        self.save("a.glb", glb(model(images=[{"uri":"a.png"}])))
        self.assertIn("MISSING_RESOURCE", self.codes())

    def test_glb_invalid_binary_length(self):
        self.save("a.glb", glb(model(buffers=[{"byteLength": 12}]), b"1234"))
        self.assertIn("GLB_BIN_SIZE", self.codes())

    def test_glb_header_length(self):
        self.save("a.glb", glb(model())[:-1])
        self.assertIn("MODEL_READ", self.codes())

    def test_duplicate_json(self):
        self.save("a.gltf", b'{"asset":{"version":"2.0"},"images":[],"images":[]}')
        self.assertEqual(self.codes(), {"MODEL_READ"})

    def test_nonfinite_json(self):
        self.save("a.gltf", b'{"asset":{"version":"2.0"},"bad":NaN}')
        self.assertEqual(self.codes(), {"MODEL_READ"})

    def test_wrong_version(self):
        self.save("a.gltf", {"asset":{"version":"1.0"}, "buffers":{}})
        self.assertEqual(self.codes(), {"MODEL_VERSION", "INVALID_ARRAY"})

    def test_zip_traversal_unsafe_and_duplicate(self):
        path = self.root / "a.zip"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("a.gltf", json.dumps(model()))
                z.writestr("../bad", b"x")
                z.writestr("AUX.txt", b"x")
                z.writestr("a.gltf", json.dumps(model()))
        self.assertEqual(self.codes(path), {"NONPORTABLE_PATH", "DUPLICATE_PATH"})

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink not supported")
    def test_symlink_not_followed(self):
        self.save("a.gltf", model(images=[{"uri":"link.png"}]))
        self.save("actual.png", b"x")
        try:
            (self.root / "link.png").symlink_to(self.root / "actual.png")
        except OSError:
            self.skipTest("symlink unavailable")
        self.assertEqual(self.codes(), {"NOT_REGULAR_FILE", "MISSING_RESOURCE"})

    def test_zip_manifest_valid(self):
        path = self.root / "handoff.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("scene/a.gltf", json.dumps(model(buffers=[{"uri":"../mesh.bin", "byteLength":4}])))
            z.writestr("mesh.bin", b"1234")
        self.assertEqual(self.report(path)["models"][0]["dependencies"], ["mesh.bin"])
        self.assertFalse(self.codes(path))

    def test_single_input_filters_multiple_models(self):
        good = self.save("a.gltf", model())
        self.save("b.gltf", model(images=[{"uri":"absent.png"}]))
        self.assertFalse(self.codes(good))

    def test_malformed_utf8_and_json(self):
        self.save("a.gltf", b"\xff")
        self.save("b.gltf", b'{"asset":')
        self.save("c.gltf", b'[]')
        self.assertEqual([f["code"] for f in self.report()["findings"]], ["MODEL_READ"] * 3)

    def test_invalid_array_member_types_never_crash(self):
        self.save("a.gltf", model(buffers=[None, 42], images=[[], {"uri":17}], bufferViews=[{}, "x"]))
        self.assertEqual(self.codes(), {"INVALID_OBJECT", "INVALID_VIEW_BUFFER", "INVALID_URI"})

    def test_unicode_uri_and_normalization_mismatch(self):
        self.save("a.gltf", model(images=[{"uri":"caf%C3%A9.png"}, {"uri":"na%C3%AFve.png"}]))
        self.save("café.png", b"ok")
        self.save("naïve.png", b"ok")
        report = self.report()
        self.assertEqual(report["models"][0]["dependencies"], ["café.png"])
        self.assertEqual(self.codes(), {"CASE_MISMATCH"})

    def test_control_and_windows_reserved_paths(self):
        self.save("a.gltf", model(images=[{"uri": "con.txt"}, {"uri": "x%00.png"}, {"uri": "x%3C.png"}]))
        self.assertEqual([f["code"] for f in self.report()["findings"]], ["NONPORTABLE_URI"] * 3)

    def test_zip_symlink(self):
        path = self.root / "a.zip"
        info = zipfile.ZipInfo("link.png")
        info.create_system = 3
        info.external_attr = (0o120777 << 16)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a.gltf", json.dumps(model(images=[{"uri":"link.png"}])))
            z.writestr(info, "/outside.png")
        self.assertEqual(self.codes(path), {"SYMLINK", "MISSING_RESOURCE"})

    def test_zip_corrupt_package(self):
        path = self.save("bad.zip", b"not a zip")
        self.assertEqual(self.codes(path), {"PACKAGE_READ"})

    def test_zip_oversized_entry_count(self):
        path = self.root / "a.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a.gltf", json.dumps(model()))
            z.writestr("other", b"x")
        with patch.object(gltfcheck, "MAX_FILES", 1):
            self.assertEqual(self.codes(path), {"PACKAGE_READ"})

    def test_maximum_json_size_enforced(self):
        path = self.save("a.gltf", model())
        with patch.object(gltfcheck, "MAX_JSON", 5):
            self.assertEqual(self.codes(path), {"MODEL_READ"})

    def test_aggregate_json_limit_enforced(self):
        payload = json.dumps(model()).encode()
        self.save("a.gltf", payload)
        self.save("b.gltf", payload)
        with patch.object(gltfcheck, "MAX_TOTAL_JSON", len(payload)):
            self.assertEqual(self.codes(), {"MODEL_READ"})

    def test_model_limit_reported(self):
        self.save("a.gltf", model())
        self.save("b.gltf", model())
        with patch.object(gltfcheck, "MAX_MODELS", 1):
            self.assertEqual(self.codes(), {"MODEL_LIMIT"})
            self.assertEqual(len(self.report()["models"]), 1)

    def test_report_limit_is_nonzero(self):
        gltfcheck_path = self.save("a.gltf", model(images=[{"uri":"missing.png"},{"uri":"absent.png"}]))
        with patch.object(gltfcheck, "MAX_REPORT", 1):
            self.assertEqual(self.report(gltfcheck_path)["omitted"], 1)
            with patch("builtins.print"):
                self.assertEqual(gltfcheck.main([str(gltfcheck_path)]), 1)

    def test_glb_invalid_json_chunk_type(self):
        data = bytearray(glb(model()))
        data[16:20] = b"ABCD"
        self.save("a.glb", bytes(data))
        self.assertEqual(self.codes(), {"MODEL_READ"})

    def test_cli_input_missing_fails(self):
        path = self.root / "missing.gltf"
        result = subprocess.run([sys.executable, str(Path(gltfcheck.__file__)), str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("PACKAGE_READ", result.stdout)

    def test_cli_json_and_exit(self):
        path = self.save("a.gltf", model(images=[{"uri":"absent.png"}]))
        result = subprocess.run([sys.executable, str(Path(gltfcheck.__file__)), str(path), "--json"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["findings"][0]["code"], "MISSING_RESOURCE")

    def test_cli_strict_warning(self):
        path = self.save("a.gltf", model(extensionsRequired=["EXT_example"]))
        args = [sys.executable, str(Path(gltfcheck.__file__)), str(path)]
        self.assertEqual(subprocess.run(args, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(args + ["--strict"], capture_output=True).returncode, 1)


if __name__ == "__main__":
    unittest.main()

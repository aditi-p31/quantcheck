"""All inputs are local, all changes are synthetic."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "harness"))
import check_digests as check


class HistoricalDigests(unittest.TestCase):
    def setUp(self):
        self.fixture = check.read(check.HERE / "seven-tags.json", check.FIXTURE_HASH)
        self.known = {r["tag"]: r["model_digest"] for r in self.fixture["rows"]}
        self.first = next(iter(self.known))
        self.digest = self.known[self.first]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "case.json"

    def cli(self, obj, *params):
        self.file.write_text(json.dumps(obj))
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            rc = check.main([*params, str(self.file)])
        return rc, json.loads(out.getvalue() or "{}")

    def test_full(self):
        rc, out = self.cli(self.known, "--snapshot")
        self.assertEqual((rc, len(out["observations"]), len(set(self.known.values()))), (0, 7, 7))
        self.assertEqual(out["unobserved_fixture_tags"], [])
        self.assertEqual(out["functional_status"], "not_evaluated")

    def test_changed(self):
        rc, out = self.cli({self.first: "sha256:" + "0"*64}, "--snapshot")
        self.assertEqual(rc, 1)
        self.assertEqual(out["observations"][0]["tag_comparison"], "model_digest_changed")
        self.assertEqual(len(out["unobserved_fixture_tags"]), 6)

    def test_alias(self):
        rc, out = self.cli({"other:tag": self.digest}, "--snapshot")
        self.assertEqual(rc, 1)
        self.assertEqual(out["observations"][0]["historical_tag_for_observed_digest"], self.first)
        self.assertEqual(out["observations"][0]["tag_comparison"], "outside_fixture")

    def test_manifest(self):
        rc, out = self.cli({"layers": [{"mediaType": "config", "digest": "skip"},
                                      {"mediaType": check.MODEL, "digest": self.digest}]},
                           "--tag", self.first, "--manifest")
        self.assertEqual(rc, 0)
        self.assertEqual(len(out["unobserved_fixture_tags"]), 6)

    def test_same_bytes_can_still_be_a_flagged_build(self):
        directory = check.HERE.parent / "intoto" / "qwen2.5-coder-3b-instruct-q2_K"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = check.main(["--screen-dir", str(directory)])
        report = json.loads(out.getvalue())
        self.assertEqual(rc, 0)
        self.assertEqual(report["observations"][0]["tag_comparison"], "same_model_digest")
        self.assertEqual(report["recorded_screen"]["decision"], "review_required")
        self.assertEqual(report["current_retest"], "unknown")
        self.assertIsNone(report["historical_template_sha256"])

    def test_bad_manifest(self):
        model = {"mediaType": check.MODEL, "digest": self.digest}
        for layers in (None, [], [model, model], [123], [{"mediaType": check.MODEL}]):
            self.assertEqual(self.cli({"layers": layers}, "--tag", self.first, "--manifest")[0], 2)

    def test_duplicate_key(self):
        self.file.write_text('{"tag":1,"tag":2}')
        with self.assertRaises(ValueError):
            check.read(self.file)

    def test_bad_input(self):
        for bad in ([], {}, {"": self.digest}, {self.first: self.digest[7:]}, {"x": 1}, {"x": self.digest[:-1]}):
            self.assertEqual(self.cli(bad, "--snapshot")[0], 2)

    def test_rebuild_from_repository(self):
        source = check.HERE.parents[1] / "rerun-2026-10" / "serial"
        self.assertEqual(check.derive(source), self.fixture)

    def test_source_mismatch(self):
        self.file.write_text("{}")
        with self.assertRaises(ValueError):
            check.read(self.file, check.FIXTURE_HASH)


if __name__ == "__main__":
    unittest.main()

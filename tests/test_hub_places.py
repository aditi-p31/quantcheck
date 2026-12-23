"""Files of the user near the cache stay as they are, and the file list comes from the pinned commit. No network."""
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from test_hub import COMMIT, F16, OTHER, Q2, HubCase, digest, hub

SPEC = "hf:maker/model/m-f16.gguf"
WEB_PAGE = b"<html>Please sign in</html>"


class PlaceCase(HubCase):
    def setUp(self):
        super().setUp()
        self.folder = self.cache / ("maker--model@" + COMMIT[:12])
        self.model, self.part = self.folder / "m-f16.gguf", self.folder / "m-f16.gguf.part"

    def tree(self):
        return {p.relative_to(self.work).as_posix(): p.read_bytes() for p in self.work.rglob("*") if p.is_file()}


class CachedPlaceTests(PlaceCase):
    def in_the_way(self, *more):
        before = self.tree()
        line = self.refused("fetch", SPEC, *more)
        self.assertIn("m-f16.gguf is in the way. It is not the wanted file", line)
        after = self.tree()
        after.pop("cache/.lock")
        before.pop("cache/.lock", None)
        self.assertEqual(after, before)
        self.assertEqual(self.downloads(), [])

    def test_a_file_without_a_record_is_not_replaced(self):
        self.folder.mkdir(parents=True)
        self.model.write_bytes(b"GGUF my own build")
        self.in_the_way()
        for text in ("[]", "{}", json.dumps({"schema": hub.SCHEMA})):
            (self.folder / "m-f16.gguf.json").write_text(text)
            self.in_the_way()
        self.model.unlink()
        self.model.mkdir()
        (self.model / "mine").write_text("mine")
        self.in_the_way()

    def test_nothing_is_downloaded_before_all_places_are_known_to_be_free(self):
        self.folder.mkdir(parents=True)
        self.model.write_bytes(b"GGUF my own build")
        before = self.model.read_bytes()
        self.assertIn("is in the way", self.refused("fetch", "hf:maker/model/sub/m-q2_k.gguf", SPEC))
        self.assertEqual((self.downloads(), self.model.read_bytes()), ([], before))

    def test_the_wanted_file_without_a_record_is_used(self):
        self.folder.mkdir(parents=True)
        self.model.write_bytes(F16)
        self.assertEqual((self.call("fetch", SPEC)[0], self.downloads()), (0, []))

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_a_link_that_leads_out_of_the_cache(self):
        mine = self.work / "mine"
        mine.mkdir()
        self.cache.mkdir()
        self.folder.symlink_to(mine)
        self.in_the_way()  # also if nothing is there yet
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf@v1")[0], 0)  # another folder of the cache
        for path in self.cache.glob("*@" + OTHER[:12] + "/m-f16.gguf*"):  # a file with a good record, but outside
            facts = path.read_bytes().replace(OTHER.encode(), COMMIT.encode())
            (mine / path.name).write_bytes(facts if path.suffix == ".json" else b"GGUF my own build")
        self.fake.front.seen.clear()
        self.in_the_way()
        # The wanted bytes are used, but no record is written outside the cache.
        for path in mine.iterdir():
            path.unlink()
        (mine / "m-f16.gguf").write_bytes(F16)
        self.assertEqual(self.call("fetch", SPEC)[0], 0)
        self.assertEqual([p.name for p in mine.iterdir()], ["m-f16.gguf"])

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_the_cache_folder_can_be_a_link(self):
        real = self.work / "real"
        real.mkdir()
        self.cache.symlink_to(real)
        self.assertEqual(self.call("fetch", SPEC)[0], 0)
        self.model.write_bytes(F16[:-1])
        self.assertIn("was changed, so it is fetched again", self.call("fetch", SPEC)[2])
        self.assertEqual(self.model.read_bytes(), F16)


class PartFileTests(PlaceCase):
    def stopped_at(self, number):
        self.fake.cuts = [number] + [0] * 10
        self.assertIn("stopped at %d of" % number, self.refused("fetch", SPEC))
        self.fake.cuts = []
        self.assertEqual(self.part.read_bytes(), F16[:number])

    def answers(self, *replies):
        """The storage host sends these first, one for each request, and then the file."""
        plain, left = self.fake.storage.answer, list(replies)

        def answer(request):
            return left.pop(0)(request) if left else plain(request)
        self.fake.storage.answer = answer

    def test_a_web_page_does_not_touch_what_was_kept(self):
        page = lambda r: r.reply(200, WEB_PAGE)  # noqa: E731
        self.stopped_at(8000)
        self.answers(*[page] * 4)
        self.assertIn("stopped at 8000 of %d bytes: the storage host sent something else than the file." % len(F16),
                      self.refused("fetch", SPEC))
        self.assertEqual(self.part.read_bytes(), F16[:8000])
        self.answers(page)
        self.assertEqual(self.call("fetch", SPEC)[0], 0)
        self.assertEqual(self.fake.storage.seen[-1][2], "bytes=8000-")
        self.assertEqual(self.model.read_bytes(), F16)

    def test_a_part_with_a_wrong_length(self):
        self.stopped_at(8000)
        for length in (len(F16) - 8001, len(F16) - 7999, 0):
            wrong = lambda r, n=length: r.reply(206, b"x" * n, [("Content-Range", "bytes 8000-")])  # noqa: E731
            self.answers(*[wrong] * 4)
            self.assertIn("sent something else than the file", self.refused("fetch", SPEC))
            self.assertEqual(self.part.read_bytes(), F16[:8000])

    @unittest.skipIf(os.name == "nt", "looks at the links of the file system")
    def test_a_link_that_appears_while_the_request_is_sent(self):
        mine = self.work / "mine.bin"
        for link in (os.symlink, os.link):
            for kept in (8000, 0):
                with self.subTest(link=link.__name__, kept=kept):
                    if kept:
                        self.stopped_at(kept)
                    data = b"p" * kept or b"precious"
                    mine.write_bytes(data)

                    def swap(request, plain=self.fake.storage.answer):
                        if self.part.exists():
                            self.part.unlink()
                        link(str(mine), str(self.part))
                        plain(request)
                    self.answers(swap)
                    self.assertEqual(self.call("fetch", SPEC)[0], 0)
                    self.assertEqual((mine.read_bytes(), self.model.read_bytes()), (data, F16))
                    self.assertFalse(self.model.is_symlink())
                    for path in (self.model, self.folder / "m-f16.gguf.json", mine):
                        path.unlink()

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_a_link_that_appears_at_the_record_after_the_check(self):
        mine, pending = self.work / "mine.json", str(self.folder / "m-f16.gguf.json.part")
        mine.write_text("precious")
        plain = hub.linked

        def check(path):
            found = plain(path)
            if path == pending:
                os.symlink(mine, pending)
            return found
        unlink = os.unlink

        def remove(path, *args, **kwargs):
            try:
                unlink(path, *args, **kwargs)
            finally:
                if str(path) == pending:
                    os.symlink(mine, pending)
        with mock.patch.object(hub, "linked", check), mock.patch.object(os, "unlink", remove):
            self.call("fetch", SPEC)
        self.assertEqual(mine.read_text(), "precious")


class PinnedListTests(PlaceCase):
    def other_list(self, change):
        """The Hub answers the request for the file list of COMMIT with a page that leads to OTHER."""
        plain = self.fake.front.answer
        row = {"type": "file", "path": "m-f16.gguf", "size": len(Q2), "oid": "0" * 40,
               "lfs": {"oid": digest(Q2), "size": len(Q2)}}

        def answer(request):
            if "/tree/" + COMMIT in request.path:
                return change(request)
            if "/tree/" in request.path:
                return request.reply(200, json.dumps([row]).encode())
            return plain(request)
        self.fake.front.answer = answer

    def test_every_page_comes_from_the_commit(self):
        there = "/api/models/maker/model/tree/%s"
        for name in (OTHER, "main"):
            address = self.fake.url + there % name
            ways = {"redirect": lambda r: r.reply(307, headers=[("Location", address)]),
                    "next page": lambda r: r.reply(200, b"[]", [("Link", '<%s>; rel="next"' % address)])}
            for (way, change), revision in ((w, r) for w in ways.items() for r in ("", "@" + COMMIT)):
                with self.subTest(way=way, name=name, revision=revision):
                    self.other_list(change)
                    words = "the Hub answered the request for commit %s of maker/model with another commit, " % COMMIT
                    line = self.refused("fetch", SPEC + revision)
                    self.assertIn(words + (name if name == OTHER else ascii(name)) + ". Nothing was downloaded.", line)
                    self.assertIn(words, self.refused("hub", "ls", "hf:maker/model" + revision))
                    self.assertEqual((self.downloads(), self.models()), ([], []))

    def test_a_list_of_many_pages(self):
        self.fake.page = 1
        self.assertEqual(self.call("fetch", SPEC, "hf:maker/model/sub/m-q2_k.gguf")[0], 0)
        self.assertEqual(len([r for r in self.fake.front.seen if "/tree/" in r[0]]), 3)


del HubCase, PlaceCase  # they have no tests of their own


if __name__ == "__main__":
    unittest.main()

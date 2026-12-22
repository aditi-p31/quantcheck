"""Files from the Hugging Face Hub, checked against a stand-in Hub on this machine. No test uses the network."""
import contextlib
import errno
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from llm_quantcheck import cli, doctor, hub  # noqa: E402

COMMIT = "a1" * 20
OTHER = "b2" * 20
TOKEN = "test-value-for-the-fake-hub"
F16 = b"GGUF" + bytes(range(256)) * 40
Q2 = b"GGUF" + b"q2" * 3000
ECHO = """import json, sys
print(json.dumps(sys.argv[1:]))
sys.exit(3)
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, body=b"", headers=()):
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("Authorization"), self.headers.get("Range")))
        self.server.answer(self)


class FakeHub:
    """Answers like huggingface.co did on 2026-12-21, and a second server that holds the file contents."""

    def __init__(self):
        self.files = {"m-f16.gguf": F16, "sub/m-q2_k.gguf": Q2}
        self.rows = {}  # overrides for single listing rows
        self.commits = {"main": COMMIT, "v1": OTHER, COMMIT: COMMIT, OTHER: OTHER}
        self.name = "maker/model"
        self.refuse = None  # (status, error code) for file requests
        self.cuts = []  # byte counts after which a file reply is cut
        self.stall = 0  # seconds that a cut reply stays open and silent
        self.ranges = True
        self.page = 1000
        self.front, self.storage = self.serve(self.metadata), self.serve(self.content)
        self.url, self.storage_url = ("http://127.0.0.1:%d" % s.server_port for s in (self.front, self.storage))

    def serve(self, answer):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        server.answer, server.seen = answer, []
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return server

    def close(self):
        for server in (self.front, self.storage):
            server.shutdown()
            server.server_close()

    def metadata(self, request):
        parts = urlsplit(request.path)
        path = parts.path
        for prefix in ("/api/models/%s/" % self.name, "/%s/" % self.name):
            if path.startswith(prefix):
                break
        else:
            if path.startswith("/api/models/old/name/"):
                return request.reply(307, headers=[("Location", request.path.replace("old/name", self.name))])
            return request.reply(401, headers=[("X-Error-Message", "Invalid username or password.")])
        kind, _, rest = path[len(prefix):].partition("/")
        revision = unquote(rest.split("/")[0])
        if revision not in self.commits:
            return request.reply(404, headers=[("X-Error-Code", "RevisionNotFound")])
        if kind == "revision":
            return request.reply(200, json.dumps({"id": self.name, "sha": self.commits[revision]}).encode())
        if kind == "tree":
            rows = [{"type": "directory", "path": "sub", "oid": "0" * 40, "size": 0}]
            for name, data in sorted(self.files.items()):
                rows.append(self.rows.get(name) or {"type": "file", "path": name, "oid": "0" * 40, "size": len(data),
                                                    "lfs": {"oid": digest(data), "size": len(data)}})
            start = int(parts.query.partition("cursor=")[2] or 0)
            more = [("Link", '<%s%s?recursive=true&cursor=%d>; rel="next"' % (self.url, path, start + self.page))]
            return request.reply(200, json.dumps(rows[start:start + self.page]).encode(),
                                 more if start + self.page < len(rows) else [])
        if self.refuse:
            return request.reply(self.refuse[0], headers=[("X-Error-Code", self.refuse[1])])
        return request.reply(302, headers=[("Location", self.storage_url + "/" + rest.partition("/")[2])])

    def content(self, request):
        data = self.files[unquote(request.path[1:])]
        start = 0
        wanted = request.headers.get("Range")
        if wanted and self.ranges:
            start = int(wanted[len("bytes="):-1])
            request.send_response(206)
            request.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(data) - 1, len(data)))
        else:
            request.send_response(200)
        request.send_header("Content-Length", str(len(data) - start))
        request.end_headers()
        end = start + self.cuts.pop(0) if self.cuts else len(data)
        request.wfile.write(data[start:end])
        if end < len(data):
            time.sleep(self.stall)


class HubCase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeHub()
        self.addCleanup(self.fake.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.cache = self.work / "cache"
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy") and k != "HF_TOKEN"}
        env.update(QUANTCHECK_CACHE=str(self.cache), NO_PROXY="*")
        for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(hub, "ENDPOINT", self.fake.url),
                      mock.patch.object(hub, "SCHEMES", ("http",)), mock.patch.object(hub, "PAUSE", 0),
                      mock.patch.object(hub, "MARGIN", 0)):
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([str(a) for a in args])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def refused(self, *args):
        """The one line on stderr of a call that must exit 2 with nothing on stdout."""
        code, out, err = self.call(*args)
        self.assertEqual((code, out), (2, ""), err)
        line = err.splitlines()[-1]
        self.assertTrue(line.startswith("quantcheck hub: "), err)
        self.assertNotIn("Traceback", err)
        return line

    def models(self):
        """Files in the cache that carry a final model name."""
        return sorted(p.relative_to(self.cache).as_posix() for p in self.cache.rglob("*.gguf"))

    def downloads(self):
        return [r for r in self.fake.front.seen if "/resolve/" in r[0]]


class FetchTests(HubCase):
    folder = "maker--model@" + COMMIT[:12]

    def test_clean_download_records_what_was_fetched(self):
        code, out, err = self.call("fetch", "hf:maker/model/sub/m-q2_k.gguf")
        path = self.cache / self.folder / "sub/m-q2_k.gguf"
        self.assertEqual((code, out), (0, "path    %s\nsize    %d\nsha256  %s\ncommit  %s\n"
                                       % (path, len(Q2), digest(Q2), COMMIT)))
        self.assertEqual(path.read_bytes(), Q2)
        facts = json.loads(Path(str(path) + ".json").read_text(encoding="utf-8"))
        self.assertRegex(facts.pop("fetched_utc"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(facts, {"schema": hub.SCHEMA, "repository": "maker/model", "file": "sub/m-q2_k.gguf",
                                 "requested_revision": "main", "commit": COMMIT, "size": len(Q2), "sha256": digest(Q2)})
        self.assertIn("downloading sub/m-q2_k.gguf, %d bytes" % len(Q2), err)
        for fact in ("repository=maker/model", "file=sub/m-q2_k.gguf", "requested_revision=main", "commit=" + COMMIT,
                     "size=%d" % len(Q2), "sha256=" + digest(Q2), "fetched_utc=", "checked_against=hub\n"):
            self.assertIn(fact, err)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["m-q2_k.gguf", "m-q2_k.gguf.json"])

    def test_second_request_uses_the_cache(self):
        spec = "hf:maker/model/m-f16.gguf"
        first = self.call("fetch", spec, "--json")
        self.assertEqual(len(self.downloads()), 1)
        self.assertEqual(self.call("fetch", spec, "--json")[:2], first[:2])
        self.assertEqual(len(self.downloads()), 1)
        # A full commit id needs no request at all.
        before = len(self.fake.front.seen)
        with mock.patch.object(hub.Hub, "open", side_effect=AssertionError("request")):
            self.assertEqual(self.call("fetch", spec + "@" + COMMIT)[0], 0)
        self.assertEqual(len(self.fake.front.seen), before)
        # Another commit is another file, even with the same name.
        self.assertEqual(self.call("fetch", spec + "@v1")[0], 0)
        self.assertEqual(len(self.models()), 2)

    def test_changed_or_unfinished_cache_entries_are_never_used(self):
        spec = "hf:maker/model/m-f16.gguf@" + COMMIT
        self.call("fetch", spec)
        path = self.cache / self.folder / "m-f16.gguf"
        path.write_bytes(F16[:-1] + b"x")
        code, _, err = self.call("fetch", spec)
        self.assertEqual((code, path.read_bytes()), (0, F16))
        self.assertIn("was changed, so it is fetched again", err)
        # A file without its facts, or with damaged ones, is checked against the Hub and not downloaded.
        count = len(self.downloads())
        for text in (None, "[]", "{}"):
            facts = Path(str(path) + ".json")
            facts.unlink()
            if text:
                facts.write_text(text)
            self.assertEqual(self.call("fetch", spec)[0], 0)
            self.assertEqual(json.loads(facts.read_text())["sha256"], digest(F16))
        self.assertEqual(len(self.downloads()), count)

    def test_each_damaged_field_of_the_facts_is_a_cache_miss(self):
        """The Hub is asked again, the bytes are checked against its values, and the facts are written anew."""
        spec = "hf:maker/model/m-f16.gguf@" + COMMIT
        self.call("fetch", spec)
        path = self.cache / self.folder / "m-f16.gguf.json"
        good = json.loads(path.read_text())
        wrong = {"schema": "quantcheck.hub.v0", "repository": "maker/other", "file": "sub/m-q2_k.gguf", "commit": OTHER,
                 "size": len(F16) + 1, "sha256": digest(Q2), "fetched_utc": "today checked_against=hub",
                 "requested_revision": "a b"}
        self.assertEqual(wrong.keys(), good.keys())
        cases = [({k: v for k, v in good.items() if k != key}, key) for key in good]
        cases += [(dict(good, **{key: value}), key) for key in good for value in (None, 7, [], {}, True, "", wrong[key])]
        for facts, key in cases:
            with self.subTest(key=key, value=facts.get(key, "missing")):
                path.write_text(json.dumps(facts))
                code, _, err = self.call("fetch", spec)
                self.assertEqual(code, 0, err)
                self.assertIn("checked_against=hub\n", err)
                self.assertRegex(json.loads(path.read_text())["fetched_utc"], hub.TIME)
        self.assertEqual(len(self.downloads()), 1)
        path.write_bytes(b"")
        self.assertIn("checked_against=hub\n", self.call("fetch", spec)[2])
        self.assertIn("checked_against=saved_record\n", self.call("fetch", spec)[2])
        model = path.with_name("m-f16.gguf")
        model.write_bytes(F16[:-1])
        self.assertIn("was changed, so it is fetched again", self.call("fetch", spec)[2])
        self.assertEqual((model.read_bytes(), len(self.downloads())), (F16, 2))

    def test_a_full_commit_must_be_the_commit_that_the_hub_returns(self):
        spec = "hf:maker/model/m-f16.gguf@"
        self.fake.commits[COMMIT] = self.fake.commits[COMMIT.upper()] = OTHER
        for pin in (COMMIT, COMMIT.upper()):
            for args in (("fetch", spec + pin), ("hub", "ls", "hf:maker/model@" + pin)):
                self.assertIn("the request for commit %s of maker/model with another commit, %s. Nothing was downloaded."
                              % (pin, OTHER), self.refused(*args))
        self.assertEqual([r[0] for r in self.fake.front.seen if "/revision/" not in r[0]], [])  # no list and no file
        self.assertFalse(self.cache.exists())
        self.fake.commits[COMMIT.upper()] = COMMIT
        self.assertEqual((self.call("fetch", spec + COMMIT.upper())[0], self.models()), (0, [self.folder + "/m-f16.gguf"]))
        # Everything else is a name. The line on stderr shows the commit that it became.
        for name in (COMMIT[:7], COMMIT[:39], COMMIT + "0"):
            self.fake.commits[name] = OTHER
            code, _, err = self.call("fetch", spec + name)
            self.assertEqual(code, 0, err)
            self.assertIn("requested_revision=%s commit=%s " % (name, OTHER), err)

    def test_a_commit_or_checksum_of_another_type(self):
        spec = "hf:maker/model/m-f16.gguf@"
        for commit in ("", COMMIT[:39], COMMIT + "0", COMMIT.upper(), COMMIT + "\n", None, True, [COMMIT], int("1" * 40)):
            self.fake.commits.update({"main": commit, COMMIT: commit})
            for revision in ("main", COMMIT):
                self.assertIn("the Hub gave no usable commit for maker/model", self.refused("fetch", spec + revision))
        self.fake.commits["main"] = COMMIT
        self.fake.rows["m-f16.gguf"] = {"type": "file", "path": "m-f16.gguf", "size": len(F16), "oid": "0" * 40,
                                        "lfs": {"oid": int("1" * 64), "size": len(F16)}}
        self.assertIn("lists no SHA-256 for m-f16.gguf", self.refused("fetch", spec + "main"))
        self.assertEqual(self.downloads(), [])

    def test_cut_connection_is_continued(self):
        self.fake.cuts = [1000, 2000]
        code, _, err = self.call("fetch", "hf:maker/model/m-f16.gguf")
        self.assertEqual(code, 0, err)
        self.assertEqual([r[2] for r in self.fake.storage.seen], [None, "bytes=1000-", "bytes=3000-"])
        self.assertIn("continuing m-f16.gguf at byte 1000 of %d" % len(F16), err)
        self.assertEqual((self.cache / self.folder / "m-f16.gguf").read_bytes(), F16)

    def test_stalled_connection_keeps_what_arrived(self):
        self.fake.cuts, self.fake.stall = [3000, 3000], 1
        with mock.patch.object(hub, "TIMEOUT", 0.3):
            code, _, err = self.call("fetch", "hf:maker/model/m-f16.gguf")
        self.assertEqual(code, 0, err)
        self.assertEqual([r[2] for r in self.fake.storage.seen], [None, "bytes=3000-", "bytes=6000-"])
        self.assertEqual((self.cache / self.folder / "m-f16.gguf").read_bytes(), F16)

    def test_names_that_differ_only_in_case(self):
        self.fake.files = {"m-Q4_K_M.gguf": F16, "m-q4_k_m.gguf": Q2, "Sub/x.gguf": F16 + b"1", "sub/x.gguf": Q2 + b"1",
                           "alone.gguf": F16 + b"2"}
        names = sorted(self.fake.files)
        for revision in ("", "@" + COMMIT):  # the second round uses only the cache
            code, out, err = self.call("fetch", *("hf:maker/model/%s%s" % (n, revision) for n in names), "--json")
            self.assertEqual(code, 0, err)
            items = json.loads(out)["files"]
            self.assertEqual([i["file"] for i in items], names)
            for item in items:
                self.assertEqual(Path(item["path"]).read_bytes(), self.fake.files[item["file"]], item)
            self.assertEqual(len({i["path"].lower() for i in items}), len(names))
            self.assertNotIn("was changed", err)
        self.assertEqual(len(self.downloads()), len(names))
        self.assertIn(self.folder + "/alone.gguf", self.models())

    def test_two_files_in_one_place_are_refused(self):
        shared = str(self.cache / "same.gguf")
        with mock.patch.object(hub, "cached_path", return_value=shared):
            line = self.refused("fetch", "hf:maker/model/m-f16.gguf", "hf:maker/model/sub/m-q2_k.gguf")
        self.assertIn("two different files share one place", line)

    def test_the_facts_line_says_what_the_copy_was_checked_against(self):
        spec = "hf:maker/model/m-f16.gguf"
        self.call("fetch", spec)
        self.assertIn("checked_against=saved_record\n", self.call("fetch", spec + "@" + COMMIT)[2])
        self.assertIn("checked_against=hub\n", self.call("fetch", spec)[2])

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_planted_links_are_not_followed(self):
        folder = self.cache / self.folder
        folder.mkdir(parents=True)
        for suffix in (".part", ".json.part"):
            (self.work / suffix).write_text("precious")
            (folder / ("m-f16.gguf" + suffix)).symlink_to(self.work / suffix)
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf")[0], 0)
        self.assertEqual([(self.work / s).read_text() for s in (".part", ".json.part")], ["precious"] * 2)
        self.assertEqual((folder / "m-f16.gguf").read_bytes(), F16)

    @unittest.skipIf(os.name == "nt", "looks at the links of the file system")
    def test_a_partial_file_that_is_also_another_file_is_not_written_to(self):
        folder = self.cache / self.folder
        folder.mkdir(parents=True)
        for suffix in (".part", ".json.part"):
            (self.work / suffix).write_text("precious")
            os.link(self.work / suffix, folder / ("m-f16.gguf" + suffix))
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf")[0], 0)
        self.assertEqual([(self.work / s).read_text() for s in (".part", ".json.part")], ["precious"] * 2)
        self.assertEqual((folder / "m-f16.gguf").read_bytes(), F16)

    def test_unreadable_redirect(self):
        for address in ("http://127.0.0.1:abc/", "http://[bad/", "http://127.0.0.1:99999/"):
            answer = self.fake.front.answer
            self.fake.storage_url = address
            self.assertIn("cannot be read", self.refused("fetch", "hf:maker/model/m-f16.gguf"))
            self.fake.front.answer = lambda r, a=address: r.reply(302, headers=[("Location", a)])
            self.assertIn("cannot be read", self.refused("hub", "ls", "hf:maker/model"))
            self.fake.front.answer = lambda r, a=address: r.reply(200, b"[]", [("Link", '<%s>; rel="next"' % a)])
            self.assertIn("cannot be read", self.refused("hub", "ls", "hf:maker/model"))
            self.fake.front.answer = answer

    def test_next_run_continues_a_stopped_download(self):
        self.fake.cuts = [1000] + [0] * 10
        line = self.refused("fetch", "hf:maker/model/m-f16.gguf")
        self.assertIn("stopped at 1000 of %d bytes" % len(F16), line)
        self.assertIn("Run the same command again", line)
        self.assertEqual(self.models(), [])
        self.fake.cuts = []
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf")[0], 0)
        self.assertEqual(self.fake.storage.seen[-1][2], "bytes=1000-")
        self.assertEqual((self.cache / self.folder / "m-f16.gguf").read_bytes(), F16)

    def test_storage_without_ranges_starts_again(self):
        self.fake.cuts, self.fake.ranges = [1000], False
        code, _, err = self.call("fetch", "hf:maker/model/m-f16.gguf")
        self.assertEqual(code, 0)
        self.assertIn("cannot continue, so starting again", err)
        self.assertEqual((self.cache / self.folder / "m-f16.gguf").read_bytes(), F16)

    def test_wrong_checksum_is_refused_and_deleted(self):
        self.fake.rows["m-f16.gguf"] = {"type": "file", "path": "m-f16.gguf", "size": len(F16), "oid": "0" * 40,
                                        "lfs": {"oid": "c" * 64, "size": len(F16)}}
        line = self.refused("fetch", "hf:maker/model/m-f16.gguf")
        self.assertIn("checksum mismatch for m-f16.gguf", line)
        self.assertIn(digest(F16), line)
        self.assertEqual(list((self.cache / self.folder).iterdir()), [])

    def test_missing_checksum_is_refused_before_a_download(self):
        for lfs in (None, {"oid": "short", "size": 5}):
            self.fake.rows["m-f16.gguf"] = {"type": "file", "path": "m-f16.gguf", "size": 5, "oid": "0" * 40, "lfs": lfs}
            self.assertIn("lists no SHA-256 for m-f16.gguf", self.refused("fetch", "hf:maker/model/m-f16.gguf"))
        self.assertEqual(self.downloads(), [])
        self.assertIn("no SHA-256 on the Hub", self.call("hub", "ls", "hf:maker/model")[1])

    def test_token_never_leaves_the_hub(self):
        with mock.patch.dict(os.environ, HF_TOKEN=TOKEN + "\n"):
            code, out, err = self.call("fetch", "hf:maker/model/m-f16.gguf")
            self.assertEqual(code, 0, err)
            self.assertEqual({r[1] for r in self.fake.front.seen}, {"Bearer " + TOKEN})
            self.assertEqual([r[1] for r in self.fake.storage.seen], [None])
            written = b"".join(p.read_bytes() for p in self.cache.rglob("*") if p.is_file())
            self.assertNotIn(TOKEN, out + err)
            self.assertNotIn(TOKEN.encode(), written)
            # The storage host sends the client back to the Hub: the token stays away.
            self.fake.storage.answer = lambda r: r.reply(302, headers=[("Location", self.fake.url + "/back")])
            del self.fake.front.seen[:]
            self.refused("fetch", "hf:maker/model/sub/m-q2_k.gguf")
            self.assertEqual({r[1] for r in self.fake.front.seen if r[0] == "/back"}, {None})
        with mock.patch.dict(os.environ, HF_TOKEN="two words"):
            line = self.refused("fetch", "hf:maker/model/m-f16.gguf")
            self.assertIn("HF_TOKEN has characters", line)
            self.assertNotIn("two words", line)

    def test_facts_must_come_from_the_hub_itself(self):
        self.fake.front.answer = lambda r: r.reply(302, headers=[("Location", self.fake.storage_url + "/x")])
        self.assertIn("must come from the Hub itself", self.refused("fetch", "hf:maker/model/m-f16.gguf"))
        self.assertEqual(self.fake.storage.seen, [])

    def test_only_https_is_used(self):
        with mock.patch.object(hub, "SCHEMES", ("https",)):
            self.assertIn("not https", self.refused("fetch", "hf:maker/model/m-f16.gguf"))
        self.assertEqual(self.fake.front.seen, [])
        code = "from llm_quantcheck import hub; print(hub.ENDPOINT, hub.SCHEMES)"
        proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True,
                              env=dict(os.environ, PYTHONPATH=str(ROOT / "src"), HF_ENDPOINT="http://example.invalid"))
        self.assertEqual(proc.stdout, "https://huggingface.co ('https',)\n")

    def test_missing_and_closed_repositories(self):
        spec = "hf:maker/model/m-f16.gguf"
        line = self.refused("fetch", "hf:maker/none/m-f16.gguf")
        self.assertIn("repository maker/none not found, or it is private (HTTP 401)", line)
        self.assertIn("set HF_TOKEN", line)
        self.assertIn("revision v9 not found in maker/model", self.refused("fetch", spec + "@v9"))
        self.assertIn("file nope.gguf not found in maker/model at revision main",
                      self.refused("fetch", "hf:maker/model/nope.gguf"))
        for status in (401, 403):
            self.fake.refuse = status, "GatedRepo"
            line = self.refused("fetch", spec)
            self.assertIn("maker/model is a gated repository. Ask for access at https://huggingface.co/maker/model", line)
            self.assertIn("then set HF_TOKEN", line)
        with mock.patch.dict(os.environ, HF_TOKEN=TOKEN):
            self.assertIn("HF_TOKEN has no access yet", self.refused("fetch", spec))
        self.fake.refuse = 404, "EntryNotFound"
        self.assertIn("(HTTP 404)", self.refused("fetch", spec))
        self.fake.refuse = 429, ""
        self.assertIn("limits requests", self.refused("fetch", spec))
        self.fake.refuse = 503, ""
        self.assertIn("HTTP 503", self.refused("fetch", spec))

    def test_hidden_checksum_means_gated(self):
        # Seen on google/gemma-2b on 2026-12-21: the listing is public, but the SHA-256 is all asterisks.
        self.fake.rows["m-f16.gguf"] = {"type": "file", "path": "m-f16.gguf", "size": len(F16), "oid": "0" * 40,
                                        "lfs": {"oid": "*" * 64, "size": len(F16)}}
        self.assertIn("is a gated repository", self.refused("fetch", "hf:maker/model/m-f16.gguf"))
        self.assertIn("m-f16.gguf  (gated: needs access and HF_TOKEN)", self.call("hub", "ls", "hf:maker/model")[1])
        rows = json.loads(self.call("hub", "ls", "hf:maker/model", "--json")[1])["files"]
        self.assertEqual([r["sha256"] for r in rows], [None, digest(Q2)])

    def test_no_network(self):
        with mock.patch.object(hub, "ENDPOINT", "http://127.0.0.1:%d" % self.closed_port()):
            self.assertIn("cannot reach 127.0.0.1 (ConnectionRefusedError)",
                          self.refused("fetch", "hf:maker/model/m-f16.gguf"))

    @staticmethod
    def closed_port():
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def test_unreadable_answers(self):
        for body in (b"<html>", b"[]", b'{"id": "../x", "sha": "%s"}' % COMMIT.encode(), b'{"id": "a/b", "sha": "x"}'):
            self.fake.front.answer = lambda r, body=body: r.reply(200, body)
            self.refused("fetch", "hf:maker/model/m-f16.gguf")
        self.assertFalse(self.cache.exists())

    def test_malformed_file_list(self):
        good = {"type": "file", "path": "m-f16.gguf", "size": 5}
        for rows in ([good, "text"], [None], [dict(good, lfs="text")], [dict(good, lfs=[1])], {"error": "x"}):
            tree = json.dumps(rows).encode()
            answer = self.fake.metadata
            self.fake.front.answer = lambda r: r.reply(200, tree) if "/tree/" in r.path else answer(r)
            for args in (("fetch", "hf:maker/model/m-f16.gguf"), ("hub", "ls", "hf:maker/model")):
                self.assertIn("sent a file list that cannot be read", self.refused(*args))
        self.assertEqual(self.downloads(), [])

    def test_size_limit(self):
        line = self.refused("fetch", "hf:maker/model/m-f16.gguf", "--max-size", "5K")
        self.assertIn("more than the limit of 5.0 KB", line)
        self.assertIn("quantcheck fetch --max-size 1G hf:maker/model/m-f16.gguf@" + COMMIT, line)
        self.assertEqual(self.downloads(), [])
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf", "--max-size", "0.1M")[0], 0)
        # The limit is about downloads. A cached file is used.
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf", "--max-size", "1")[0], 0)
        self.assertEqual([hub.read_size(t) for t in ("7", "500M", "20GB", "1.5g")], [7, 5 * 10**8, 2 * 10**10, 15 * 10**8])
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf", "--max-size", "big")[0], 2)

    def test_full_disk(self):
        need = len(F16) + len(Q2)
        specs = "hf:maker/model/m-f16.gguf", "hf:maker/model/sub/m-q2_k.gguf"
        with mock.patch.object(hub, "MARGIN", 1000):
            with mock.patch.object(hub, "free_space", return_value=need + 999):
                self.assertIn("not enough disk space", self.refused("fetch", *specs))
                self.assertEqual(self.downloads(), [])
            with mock.patch.object(hub, "free_space", return_value=need + 1000):
                self.assertEqual(self.call("fetch", *specs)[0], 0)
        full = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        with mock.patch.object(hub.Hub, "download", side_effect=full):
            self.assertIn("cannot use the cache folder (%s)" % full.strerror, self.refused("fetch", specs[0] + "@v1"))

    def test_names_that_try_to_leave_the_cache(self):
        bad = ["hf:maker/model/../../x.gguf", "hf:maker/model//etc/x.gguf", "hf:../model/x.gguf", "hf:maker/../x.gguf",
               "hf:/maker/model/x.gguf", "hf:maker/model/a\\b.gguf", "hf:maker/model/C:x.gguf", "hf:maker/model/con.gguf",
               "hf:maker/model/NUL/x.gguf", "hf:maker/model/a./x.gguf", "hf:maker/model/ x.gguf", "hf:maker/model/x\n.gguf",
               "hf:maker/model/%2e%2e/x.gguf", "hf:maker/model/x?.gguf", "hf:maker/model/x.gguf@../y",
               "hf:maker/model/x.gguf@", "hf:maker/model/x.gguf@a b", "hf:maker/model", "hf:maker/model/x.bin",
               "hf:maker/model@main/x.gguf", "hf:ma--ker/model/x.gguf", "maker/model/x.gguf", "hf:maker/model/\u00e9.gguf"]
        for spec in bad:
            with self.subTest(spec=spec):
                self.assertIn("Use hf:OWNER/REPO/FILE.gguf", self.refused("fetch", spec))
        self.assertEqual((self.fake.front.seen, self.cache.exists()), ([], False))
        self.assertEqual(hub.parse_spec("hf:a/b/x (1).gguf@refs/pr/1"), ("a/b", "x (1).gguf", "refs/pr/1"))

    def test_split_model(self):
        names = ["big-0000%d-of-00003.gguf" % i for i in (1, 2, 3)]
        self.fake.files.update({n: F16 + bytes([i]) for i, n in enumerate(names)})
        code, out, err = self.call("fetch", "hf:maker/model/" + names[0])
        self.assertEqual((code, out.count("path ")), (0, 3))
        self.assertIn("is a split model. All 3 parts are needed", err)
        self.assertEqual(self.models(), ["%s/%s" % (self.folder, n) for n in names])
        self.assertIn("Name the first part, " + names[0], self.refused("fetch", "hf:maker/model/" + names[1]))
        self.assertIn("more than the limit", self.refused("fetch", "hf:maker/model/%s@v1" % names[0], "--max-size", "20K"))
        del self.fake.files[names[2]]
        self.assertIn("file %s not found" % names[2], self.refused("fetch", "hf:maker/model/%s@v1" % names[0]))

    def test_renamed_repository(self):
        code, _, err = self.call("fetch", "hf:old/name/m-f16.gguf")
        self.assertEqual((code, self.models()), (0, [self.folder + "/m-f16.gguf"]))
        self.assertIn("old/name is named maker/model on the Hub", err)

    def test_same_file_twice_is_downloaded_once(self):
        self.assertEqual(self.call("fetch", "hf:maker/model/m-f16.gguf", "hf:maker/model/m-f16.gguf@" + COMMIT)[0], 0)
        self.assertEqual(len(self.downloads()), 1)

    def test_same_file_twice_needs_its_space_once(self):
        specs = ["hf:maker/model/m-f16.gguf" + revision for revision in ("", "@main", "@" + COMMIT)]
        with mock.patch.object(hub, "free_space", return_value=len(F16) - 1):
            self.assertIn("not enough disk space: 10.2 KB to download", self.refused("fetch", *specs))
        self.assertEqual(self.downloads(), [])
        said = []
        with mock.patch.object(hub, "free_space", return_value=len(F16)), contextlib.redirect_stderr(io.StringIO()):
            hub.fetch(specs, tell=said.append)
        self.assertEqual((said, len(self.downloads())), (["quantcheck hub: downloading 1 of 1 model files, 10.2 KB"], 1))

    def test_two_processes_take_turns(self):
        waiting = threading.Event()
        with mock.patch.object(hub, "note", side_effect=lambda *lines: waiting.set() if "waiting" in lines[0] else None):
            thread = threading.Thread(target=hub.fetch, args=(["hf:maker/model/m-f16.gguf"],))
            with hub.only_one(str(self.cache)):
                thread.start()
                self.assertTrue(waiting.wait(10))
                self.assertEqual(self.downloads(), [])
            thread.join(10)
        self.assertEqual(len(self.models()), 1)

    def test_ctrl_c_keeps_the_partial_file(self):
        with mock.patch.object(hub, "file_sha256", side_effect=KeyboardInterrupt):
            code, out, err = self.call("fetch", "hf:maker/model/m-f16.gguf")
        self.assertEqual((code, out), (130, ""))
        self.assertIn("Run the same command again to continue", err)
        self.assertTrue((self.cache / self.folder / "m-f16.gguf.part").exists())

    def test_cache_folder(self):
        with mock.patch.dict(os.environ, QUANTCHECK_CACHE=str(cli.PACKAGE / "cache")):
            self.assertIn("inside the installed package", self.refused("fetch", "hf:maker/model/m-f16.gguf"))
        report = doctor.hub_cache()
        self.assertEqual((report["path"], report["detail"], self.cache.exists()), (str(self.cache), None, False))
        self.assertGreater(report["free_bytes"], 0)
        del os.environ["QUANTCHECK_CACHE"]
        with mock.patch.object(sys, "platform", "linux"), mock.patch.dict(os.environ, HOME="/h", XDG_CACHE_HOME="/x"):
            if os.name != "nt":
                self.assertEqual(hub.cache_folder(), "/x/quantcheck/hub")
                os.environ["XDG_CACHE_HOME"] = "relative"
                self.assertEqual(hub.cache_folder(), "/h/.cache/quantcheck/hub")


class ListTests(HubCase):
    def test_list(self):
        code, out, err = self.call("hub", "ls", "hf:maker/model")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("commit      " + COMMIT, out)
        self.assertIn("   10.2 KB  m-f16.gguf\n    6.0 KB  sub/m-q2_k.gguf\n", out)
        self.assertEqual(self.downloads(), [])
        self.fake.page = 1  # the Hub sends long lists in pages
        self.assertEqual(self.call("hub", "ls", "hf:maker/model")[1], out)

    def test_refusals(self):
        self.assertIn("only a repository", self.refused("hub", "ls", "hf:maker/model/m-f16.gguf"))
        self.assertIn("not found", self.refused("hub", "ls", "hf:maker/none"))
        self.fake.files = {"a\x1b[31m.gguf": b"x"}
        out = self.call("hub", "ls", "hf:maker/model")[1]
        self.assertIn("unusual file name", out)
        self.assertNotIn("\x1b", out)
        self.fake.files = {}
        self.assertIn("no GGUF files", self.refused("hub", "ls", "hf:maker/model"))


class ScriptInputTests(HubCase):
    """What the unchanged scripts receive when an input is on the Hub."""

    def setUp(self):
        super().setUp()
        self.repo = self.work / "repo"
        for name in ("compare", "text"):
            path = self.repo / cli.COMMANDS[name].script
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(ECHO)
        self.f16 = str(self.cache / FetchTests.folder / "m-f16.gguf")
        self.q2 = str(self.cache / FetchTests.folder / "sub" / "m-q2_k.gguf")

    def stand_in(self, blockers=()):
        stack = contextlib.ExitStack()
        for name, value in (("find_root", (self.repo, False)), ("compare_problems", []), ("hub_blockers", blockers)):
            stack.enter_context(mock.patch.object(cli, name, return_value=value))
        return stack

    def test_compare_gets_local_paths_and_its_other_arguments(self):
        with self.stand_in():
            code, out, err = self.call("compare", "--reference", "hf:maker/model/m-f16.gguf",
                                       "--quantized=low=hf:maker/model/sub/m-q2_k.gguf@main", "--quantized", "local.gguf",
                                       "--text", "hf:not/a/model.gguf", "--out-dir", "o", "--chunks=3")
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out), ["--reference", self.f16, "--quantized=low=" + self.q2, "--quantized",
                                           "local.gguf", "--text", "hf:not/a/model.gguf", "--out-dir", "o", "--chunks=3"])
        self.assertEqual(err.count("quantcheck hub: verified "), 2)
        self.assertEqual([Path(p).read_bytes() for p in (self.f16, self.q2)], [F16, Q2])

    def test_text_gets_a_local_path(self):
        with self.stand_in():
            code, out, _ = self.call("text", "--tasks", "t", "--model", "hf:maker/model/m-f16.gguf")
        self.assertEqual((code, json.loads(out)), (3, ["--tasks", "t", "--model", self.f16]))

    def test_the_script_never_runs_without_a_verified_file(self):
        self.fake.rows["m-f16.gguf"] = {"type": "file", "path": "m-f16.gguf", "size": len(F16),
                                        "lfs": {"oid": "c" * 64, "size": len(F16)}}
        with self.stand_in():
            self.assertIn("checksum mismatch", self.refused("compare", "--reference", "hf:maker/model/m-f16.gguf"))
            self.assertIn("one GGUF for each build",
                          self.refused("text", "--model", "hf:maker/model/m-00001-of-00002.gguf"))

    def test_share_only_prints_no_names(self):
        with self.stand_in():
            _, _, err = self.call("compare", "--reference", "hf:maker/model/m-f16.gguf", "--share-only")
            self.assertEqual(err, "quantcheck hub: downloading 1 of 1 model files, 10.2 KB\n")
            code, out, err = self.call("compare", "--reference", "hf:maker/secret/m-f16.gguf", "--share-only")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("a file from the Hub is not available", err)
        self.assertNotIn("secret", err)

    def test_local_arguments_send_no_request(self):
        args = ["--reference", "a", "--quantized", "x=b", "--text", "hf:a/b/c.gguf"]
        with self.stand_in(), mock.patch.object(hub, "fetch", side_effect=AssertionError):
            self.assertEqual(json.loads(self.call("compare", *args)[1]), args)

    def test_share_only_says_that_it_waits(self):
        def fetch(specs, single, tell):
            tell("quantcheck hub: waiting")
            raise hub.HubError("secret")
        with self.stand_in(), mock.patch.object(hub, "fetch", side_effect=fetch):
            err = self.call("compare", "--reference", "hf:maker/secret/m-f16.gguf", "--share-only")[2]
        self.assertIn("quantcheck hub: waiting\n", err)
        self.assertNotIn("secret", err)

    def test_compare_of_names_that_differ_only_in_case(self):
        self.fake.files = {"m-Q4_K_M.gguf": F16, "m-q4_k_m.gguf": Q2}
        with self.stand_in():
            _, out, err = self.call("compare", "--reference", "A=hf:maker/model/m-Q4_K_M.gguf",
                                    "--quantized", "B=hf:maker/model/m-q4_k_m.gguf")
        paths = [a.partition("=")[2] for a in json.loads(out)[1::2]]
        self.assertEqual([Path(p).read_bytes() for p in paths], [F16, Q2])
        self.assertTrue(digest(F16) in err and digest(Q2) in err)

    def test_nothing_is_downloaded_for_a_run_that_cannot_work(self):
        spec, empty = "hf:maker/model/m-f16.gguf", self.work / "empty"
        other = "hf:maker/model/sub/m-q2_k.gguf"
        empty.mkdir()
        tasks = self.work / "tasks.jsonl"
        tasks.write_text('{"id":"a","prompt":"p","checks":{"exact":"x"}}\n', encoding="utf-8")
        programs = self.work / "bin"
        programs.mkdir()
        for name in ("llama-server", "llama-perplexity"):
            (programs / name).write_text("#!/bin/sh\n")
            (programs / name).chmod(0o755)
        used, broken, blank = self.work / "used", self.work / "broken.jsonl", self.work / "blank.txt"
        used.mkdir()
        (used / "report.md").write_text("old")
        broken.write_text("not JSON\n")
        blank.write_text("")
        start = ["compare", "--reference", spec, "--text", tasks, "--llama-bin", programs]
        whole = [*start, "--quantized", other]
        compare = ["compare", "--reference", spec, "--quantized", other, "--out-dir", self.work / "out"]
        text = ["text", "--model", spec, "--llama-bin", programs, "--tasks"]
        cases = [
            (["text", "--tasks", tasks, "--model", spec, "--llama-bin", empty], "llama-server not found"),
            (["text", "--tasks", "none", "--model", spec, "--llama-bin", programs], "--tasks: file not found"),
            (["text", "--model", spec], "--help for the options"),
            ([*compare, "--text", tasks, "--llama-bin", empty], "llama-perplexity not found"),
            ([*compare, "--text", "none", "--llama-bin", programs], "file not found: none"),
            ([*compare, "--text", tasks, "--llama-bin", programs, "--bogus"], "unrecognized arguments"),
            ([*compare, "--text", tasks, "--llama-bin", programs, "--chunks", "0"], "must be at least 1"),
            ([*compare, "--text", blank, "--llama-bin", programs], "text is empty"),
            ([*compare, "--text", tasks, "--llama-bin", programs, "--prompts", broken], "needs valid JSON"),
            ([*whole, "--out-dir", used], "must be a new or empty folder"),
            ([*whole, "--out-dir", used / "report.md" / "x"], "must be a new or empty folder"),
            ([*start, "--quantized", "nope.gguf", "--out-dir", self.work / "out"], "file not found: nope.gguf"),
            ([*start, "--quantized", spec, "--out-dir", self.work / "out"], "same label"),
            ([*compare, "--text", tasks, "--llama-bin", empty, "--share-only"], "llama.cpp binaries not found"),
            ([*whole, "--out-dir", used, "--share-only"], "must be a new or empty folder"),
            ([*start, "--quantized", "nope.gguf", "--out-dir", self.work / "out", "--share-only"], "cannot start"),
            ([*text, tasks, "--bogus"], '"reason":"arguments"'),
            ([*text, tasks, "--answers", tasks], '"reason":"arguments"'),
            ([*text, broken], "check_inputs_or_output"),
            ([*text, tasks, "--min-passed", "2"], "invalid_minimum"),
            ([*text, tasks, "--baseline", broken], "check_inputs_or_output"),
            ([*text, tasks, "--save", used / "report.md"], "new_outputs_required"),
        ]
        for args, reason in cases:
            with self.subTest(reason=reason):
                code, out, err = self.call(*args)
                self.assertEqual(code, 2)
                self.assertIn(reason, out + err)
                self.assertNotIn("quantcheck-", out + err)  # the name of a temporary folder
                if "--share-only" in args:
                    self.assertFalse([n for n in ("nope", "maker", "m-f16", "used", "empty/") if n in out + err], err)
        self.assertEqual(sorted(p.name for p in used.iterdir()), ["report.md"])
        self.assertEqual((self.fake.front.seen, self.cache.exists(), (self.work / "out").exists()), ([], False, False))

    def test_a_run_that_can_work_passes_the_checks(self):
        tasks, programs = self.work / "tasks.jsonl", self.work / "bin"
        tasks.write_text('{"id":"a","prompt":"p","checks":{"exact":"x"}}\n', encoding="utf-8")
        programs.mkdir()
        for name in ("llama-server", "llama-perplexity"):
            (programs / name).write_text("#!/bin/sh\n")
            (programs / name).chmod(0o755)
        spec, new = "hf:maker/model/m-f16.gguf", self.work / "a" / "out"
        other = "low=hf:maker/model/sub/m-q2_k.gguf@v1"
        for name, args in (("text", ["--tasks", tasks, "--model", spec, "--llama-bin", programs]),
                           ("compare", ["--reference", spec, "--quantized", other, "--text", tasks, "--prompts", tasks,
                                        "--llama-bin", programs, "--out-dir", new])):
            args = [str(a) for a in args]
            self.assertEqual(cli.hub_blockers(ROOT, name, args, cli.hub_inputs(name, args)), [])
        self.assertFalse(new.parent.exists())
        self.assertEqual(self.fake.front.seen, [])

    def test_help_names_the_hub_form(self):
        for name in ("compare", "text"):
            code, out, err = self.call(name, "--help")
            self.assertEqual(code, 0)
            self.assertIn("hf:OWNER/REPO/FILE.gguf. quantcheck then downloads it", err)
            self.assertNotIn("hf:", out)
        self.assertIn("fetch", self.call("--help")[1])


if __name__ == "__main__":
    unittest.main()

"""Fetch GGUF files from the Hugging Face Hub, check them and record exactly what was fetched.

An input is written as hf:OWNER/REPO/PATH/FILE.gguf, with an optional @REVISION at the end.
A file reaches its final name only after its size and SHA-256 match the values the Hub lists.
"""
import argparse
from collections import Counter, namedtuple
import contextlib
import datetime
import errno
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import ssl
import stat
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlsplit
import urllib.request

from llm_quantcheck import __version__
from llm_quantcheck.cli import PACKAGE, inside, note

ENDPOINT = "https://huggingface.co"
SCHEMES = ("https",)
TIMEOUT = 30  # seconds for one connection or read
TRIES = 4  # attempts in a row that bring no new bytes
PAUSE = 1  # seconds before the next attempt, multiplied by the number of failures
BLOCK = 1 << 20
JSON_LIMIT = 64 << 20
MAX_SIZE = 10 * 10**9  # for one model
MARGIN = 10**9  # bytes that must stay free on the disk
UNITS = {"": 1, "K": 10**3, "M": 10**6, "G": 10**9, "T": 10**12}
SCHEMA = "quantcheck.hub.v1"
FACTS = ("repository", "file", "commit", "size", "sha256")

SPEC_FORM = "hf:OWNER/REPO/FILE.gguf, with an optional @REVISION at the end"
REPO_PART = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9._-]{0,94}[A-Za-z0-9_.])?")
# Of 21,535 GGUF names in the 1,000 most downloaded GGUF repositories (2026-12-21), none has another character.
FILE_PART = re.compile(r"[A-Za-z0-9._+,()\[\] -]{1,200}")
WINDOWS_NAMES = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])\s*(\..*)?")
REVISION = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/+-]{0,199}")
COMMIT = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
HIDDEN = "*" * 64  # what the Hub lists for a gated file if the reader has no access
# The pattern llama.cpp uses to find the other parts of a model.
SPLIT = re.compile(r"(.*)-([0-9]{5})-of-([0-9]{5})\.gguf")

Spec = namedtuple("Spec", "repository file revision")


class HubError(Exception):
    """A one-line reason why a file cannot be used."""


class Retry(HubError):
    """A failure that another attempt may fix."""


def safe_file(name):
    """True if every part of the name is a normal file name on macOS, Linux and Windows."""
    return all(FILE_PART.fullmatch(p) and p.strip(" ") == p and not p.endswith(".") and not WINDOWS_NAMES.fullmatch(p)
               for p in name.split("/")) and len(name) <= 400


def safe_repository(name):
    parts = name.split("/")
    return len(parts) == 2 and all(REPO_PART.fullmatch(p) and "--" not in p and ".." not in p for p in parts)


def parse_spec(text, want_file=True):
    """Read hf:OWNER/REPO/FILE.gguf@REVISION. Nothing is sent before the whole text is accepted."""
    form = SPEC_FORM if want_file else "hf:OWNER/REPO, with an optional @REVISION at the end"

    def bad(reason):
        return HubError("%s: %s. Use %s." % (ascii(text), reason, form))

    if not text.startswith("hf:"):
        raise bad("this is not a Hub input")
    name, at, revision = text[3:].partition("@")
    parts = name.split("/")
    repository, file = "/".join(parts[:2]), "/".join(parts[2:])
    if at and not (REVISION.fullmatch(revision) and ".." not in revision and "//" not in revision):
        raise bad("the revision is not usable")
    if not safe_repository(repository):
        raise bad("the repository name is not usable")
    if not want_file:
        if file:
            raise bad("only a repository is expected here")
        return Spec(repository, None, revision or "main")
    if not file:
        raise bad("no file is named")
    if not safe_file(file):
        raise bad("the file name is not usable")
    if not file.lower().endswith(".gguf"):
        raise bad("the file is not a .gguf file")
    return Spec(repository, file, revision or "main")


def split_parts(file):
    """All file names of a split model, or just this one. Loading starts at the first part."""
    match = SPLIT.fullmatch(file)
    if not match or int(match.group(3)) < 2:
        return [file]
    stem, number, count = match.group(1), int(match.group(2)), int(match.group(3))
    names = ["%s-%05d-of-%05d.gguf" % (stem, i + 1, count) for i in range(count)]
    if number != 1:
        raise HubError("%s is part %d of %d. Name the first part, %s, to get all of them."
                       % (file, number, count, names[0]))
    return names


def cache_folder():
    """The folder for fetched files: QUANTCHECK_CACHE, or a folder for this user."""
    chosen = os.environ.get("QUANTCHECK_CACHE")
    if chosen:
        folder = chosen
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        folder = os.path.join(os.environ["LOCALAPPDATA"], "quantcheck", "hub")
    elif sys.platform == "darwin":
        folder = "~/Library/Caches/quantcheck/hub"
    else:
        base = os.environ.get("XDG_CACHE_HOME", "")
        folder = os.path.join(base if os.path.isabs(base) else "~/.cache", "quantcheck", "hub")
    folder = os.path.expanduser(folder)
    if folder.startswith("~"):
        raise HubError("no home folder found. Set QUANTCHECK_CACHE to a folder for fetched files.")
    if inside(folder, PACKAGE):
        raise HubError("QUANTCHECK_CACHE is inside the installed package. Set it to a folder outside.")
    return os.path.abspath(folder)


def free_space(folder):
    """Free bytes on the disk of a folder that may not exist yet."""
    while not os.path.isdir(folder) and os.path.dirname(folder) != folder:
        folder = os.path.dirname(folder)
    return shutil.disk_usage(folder).free


def show_size(count):
    for unit in "KMGT":
        count /= 1000
        if count < 999.95 or unit == "T":
            return "%.1f %sB" % (count, unit)


def read_size(text):
    match = re.fullmatch(r"(?i)([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?)B?", text.strip())
    if not match:
        raise argparse.ArgumentTypeError("use a number of bytes, or a form such as 500M or 20G")
    return int(float(match.group(1)) * UNITS[match.group(2).upper()])


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def read_address(base, target=""):
    """Return (full address, its parts, its origin). A server can send an address that has no valid form."""
    try:
        url = urljoin(base, target)
        parts = urlsplit(url)
        return url, parts, (parts.scheme, parts.hostname, parts.port)
    except ValueError:
        raise HubError("the Hub sent a redirect or page address that cannot be read.") from None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would copy the access token to the next host. Hub.open follows redirects itself."""

    def http_error_302(self, *_):
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class Hub:
    """Read-only requests to one Hub. Each revision is resolved once, so one run sees one commit."""

    def __init__(self):
        self.token = os.environ.get("HF_TOKEN", "").strip() or None
        # An invalid header value would show the token in the error of http.client.
        if self.token and not re.fullmatch("[!-~]+", self.token):
            raise HubError("HF_TOKEN has characters that an access token cannot have. Correct or unset it.")
        self.opener = urllib.request.build_opener(NoRedirect)
        self.revisions, self.listings = {}, {}

    def open(self, url, spec, headers=None, stay=True):
        """GET a page of the Hub. With stay=False a redirect may lead to a storage host.

        The token goes only to the Hub itself, and never again once a redirect has left it.
        """
        token = self.token
        for _ in range(6):
            _, parts, origin = read_address(url)
            own = origin == read_address(ENDPOINT)[2]
            if parts.scheme not in SCHEMES or not parts.hostname:
                raise HubError("refusing a redirect to an address that is not https.")
            if not own:
                token = None
                if stay:
                    raise HubError("refusing file facts from %s. They must come from the Hub itself." % parts.hostname)
            request = urllib.request.Request(url, headers=dict(headers or {}, **{
                "User-Agent": "quantcheck/" + __version__, "Accept-Encoding": "identity"}))
            if token:
                request.add_unredirected_header("Authorization", "Bearer " + token)
            try:
                return self.opener.open(request, timeout=TIMEOUT)
            except HTTPError as exc:
                exc.close()
                target = exc.headers.get("Location")
                if exc.code not in (301, 302, 303, 307, 308) or not target:
                    raise self.refusal(exc, spec, own, parts.hostname) from None
                url = read_address(url, target)[0]
            except (OSError, http.client.HTTPException, ValueError) as exc:
                raise self.unreachable(exc, parts.hostname) from None
        raise HubError("too many redirects from the Hub.")

    @staticmethod
    def unreachable(exc, host):
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, ssl.SSLCertVerificationError):
            return HubError("Python cannot check the certificate of %s. With Python from python.org on macOS, run "
                            "Install Certificates.command. Behind a company proxy, set SSL_CERT_FILE." % host)
        return Retry("cannot reach %s (%s). Check the network connection." % (host, type(reason).__name__))

    def gated(self, repository):
        page = "%s is a gated repository. Ask for access at https://huggingface.co/%s" % (repository, repository)
        return HubError(page + (". The account of the current HF_TOKEN has no access yet." if self.token else
                                ", then set HF_TOKEN to your access token."))

    def refusal(self, exc, spec, own, host):
        """Turn an HTTP error into one line that names the part that is wrong."""
        code, repo = exc.headers.get("X-Error-Code"), spec.repository
        if not own or exc.code >= 500:
            return Retry("%s answered with HTTP %d. Try again later." % (host, exc.code))
        if exc.code == 429:
            return HubError("the Hub limits requests from this address (HTTP 429). Wait some minutes, or set HF_TOKEN.")
        if code == "GatedRepo":
            return self.gated(repo)
        if code == "RevisionNotFound":
            return HubError("revision %s not found in %s (HTTP 404)." % (spec.revision, repo))
        if code == "EntryNotFound":
            return HubError("file %s not found in %s at revision %s (HTTP 404)." % (spec.file, repo, spec.revision))
        if exc.code in (401, 403, 404):
            return HubError("repository %s not found, or it is private (HTTP %d). Check the name. For a private one, %s."
                            % (repo, exc.code, "use an HF_TOKEN that can read it" if self.token else
                               "set HF_TOKEN to an access token that can read it"))
        return HubError("the Hub refused the request (HTTP %d)." % exc.code)

    def json(self, url, spec, check=None):
        """Return (data, address of the next page or None). check gets the address that the data came from."""
        with self.open(url, spec) as reply:
            if check:
                check(reply.geturl())
            try:
                body = reply.read(JSON_LIMIT + 1)
                if len(body) > JSON_LIMIT:
                    raise ValueError
                data = json.loads(body.decode("utf-8"))
            except (OSError, http.client.HTTPException, ValueError, RecursionError):
                raise HubError("the Hub sent an answer that cannot be read. Try again later.") from None
            following = re.search(r'<([^>]+)>;\s*rel="next"', reply.headers.get("Link") or "")
        return data, read_address(url, following.group(1))[0] if following else None

    def resolve(self, spec):
        """Return (current repository name, commit id) for a branch, tag or commit. A full commit id must stay as it is."""
        key = spec.repository, spec.revision
        if key not in self.revisions:
            data, _ = self.json("%s/api/models/%s/revision/%s" % (ENDPOINT, spec.repository, quote(spec.revision, safe="")),
                                spec)
            name, commit = (data.get("id"), data.get("sha")) if isinstance(data, dict) else (None, None)
            if (not isinstance(name, str) or not safe_repository(name) or not isinstance(commit, str)
                    or not COMMIT.fullmatch(commit)):
                raise HubError("the Hub gave no usable commit for %s." % spec.repository)
            if COMMIT.fullmatch(spec.revision.lower()) and spec.revision.lower() != commit:
                raise self.other_commit(spec.revision, spec.repository, commit)
            self.revisions[key] = name, commit
        return self.revisions[key]

    @staticmethod
    def other_commit(wanted, repository, got):
        return HubError("the Hub answered the request for commit %s of %s with another commit, %s. Nothing was "
                        "downloaded." % (wanted, repository, got))

    def files(self, spec, repository, commit):
        """All GGUF files of one commit as {name: (size, sha256, HIDDEN or None)}."""
        if (repository, commit) not in self.listings:
            found, url = {}, "%s/api/models/%s/tree/%s?recursive=true" % (ENDPOINT, repository, commit)
            wanted = urlsplit(url).path

            def check(address):  # a redirect or the link to the next page can lead to another commit
                path = unquote(urlsplit(address).path)
                if path != wanted:
                    other = path.rpartition("/")[2]
                    raise self.other_commit(commit, repository, other if COMMIT.fullmatch(other) else ascii(other))

            for _ in range(1000):
                rows, url = self.json(url, spec, check)
                if not isinstance(rows, list) or not all(
                        isinstance(row, dict) and isinstance(row.get("lfs"), (dict, type(None))) for row in rows):
                    raise HubError("the Hub sent a file list that cannot be read. Try again later.")
                for row in rows:
                    name, lfs = str(row.get("path")), row.get("lfs") or {}
                    if row.get("type") == "file" and name.lower().endswith(".gguf"):
                        # "oid" is a SHA-256 only inside "lfs". The outer one is a git id.
                        digest = lfs.get("oid")
                        if digest != HIDDEN and not (isinstance(digest, str) and SHA256.fullmatch(digest)):
                            digest = None
                        size = lfs.get("size") if digest else row.get("size")
                        if type(size) is not int or size < 0:
                            raise HubError("the Hub gave no usable size for %s." % ascii(name))
                        found[name] = size, digest
                if not url:
                    break
            self.listings[repository, commit] = found
        return self.listings[repository, commit]

    def download(self, item):
        """Bring item["path"].part to its full size. An earlier partial file is continued."""
        part, size = item["path"] + ".part", item["size"]
        url = "%s/%s/resolve/%s/%s" % (ENDPOINT, item["repository"], item["commit"], quote(item["file"]))
        spec = Spec(item["repository"], item["file"], item["commit"])
        best, failures = -1, 0
        while True:
            if linked(part):  # writing would change the other file
                os.unlink(part)
            done = os.path.getsize(part) if os.path.exists(part) else 0
            if done > size:
                os.unlink(part)
                done = 0
            if done == size and os.path.exists(part):
                return
            failures = 0 if done > best else failures + 1
            best = max(best, done)
            if failures:
                if failures >= TRIES:
                    raise HubError("the download of %s stopped at %d of %d bytes: %s Run the same command again to "
                                   "continue." % (item["file"], done, size, problem))
                time.sleep(PAUSE * failures)
            problem = "the connection was cut."
            try:
                reply = self.open(url, spec, {"Range": "bytes=%d-" % done} if done else None, stay=False)
            except Retry as exc:
                problem = str(exc)
                continue
            with reply:
                go_on = reply.status == 206
                if go_on and not (reply.headers.get("Content-Range") or "").startswith("bytes %d-" % done):
                    raise HubError("the storage host sent the wrong part of %s." % item["file"])
                length = reply.headers.get("Content-Length") or ""
                if length.isdigit() and int(length) != size - (done if go_on else 0):  # such as a web page. Keep the part
                    problem = "the storage host sent something else than the file."
                    continue
                stream = open_part(part, done if go_on else 0)
                if stream is None:
                    problem = "another program changed the .part file."
                    continue
                if done:
                    note("quantcheck hub: %s %s at byte %d of %d" % (
                        "continuing" if go_on else "the storage host cannot continue, so starting again with",
                        item["file"], done, size))
                with stream:
                    done = done if go_on else 0
                    while done < size:
                        try:
                            # read1 returns what has arrived, so a connection that stalls loses nothing.
                            block = reply.read1(min(BLOCK, size - done))
                        except (OSError, http.client.HTTPException) as exc:
                            problem = "the connection was cut (%s)." % type(exc).__name__
                            break
                        if not block:
                            break
                        stream.write(block)
                        done += len(block)
                        if 100 * done // size != 100 * (done - len(block)) // size:
                            progress(done, size)


def linked(path):
    """True if the content of this file also has another name, through a link of any kind."""
    return os.path.lexists(path) and (os.path.islink(path) or os.stat(path).st_nlink > 1)


def open_part(path, done):
    """Open a file of this tool to write from byte done on, without following a link. None if it is another file now."""
    if not done:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        return open(path, "xb")
    try:
        file = os.open(path, os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    info = os.fstat(file)
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == done:
        return open(file, "ab")
    os.close(file)
    return None


def progress(done, size):
    if sys.stderr is not None and sys.stderr.isatty():
        with contextlib.suppress(OSError):
            print("\r  %3d %% of %s " % (100 * done // size, show_size(size)), end="\n" if done == size else "",
                  file=sys.stderr, flush=True)


def cached_path(cache, repository, commit, file, twin=False):
    """compare uses the parent folder as the label when two files share a name, so it names the repository.

    twin is True if the commit has another file whose name differs only in letter case. Many disks
    cannot keep both names in one folder, so each such file gets a folder of its own.
    """
    folder = "%s@%s" % (repository.replace("/", "--"), commit[:12])
    if twin:
        folder += "-" + hashlib.sha256(file.encode("utf-8")).hexdigest()[:12]
    return os.path.join(cache, folder, *file.split("/"))


def read_facts(path):
    """The JSON file next to a cached file, or None if it or one of its fields is missing or not usable."""
    try:
        with open(path + ".json", encoding="utf-8") as stream:
            facts = json.load(stream)
        good = (facts["schema"] == SCHEMA and type(facts["size"]) is int and SHA256.fullmatch(facts["sha256"])
                and COMMIT.fullmatch(facts["commit"]) and TIME.fullmatch(facts["fetched_utc"])
                and REVISION.fullmatch(facts["requested_revision"]) and safe_repository(facts["repository"])
                and safe_file(facts["file"]))
        return facts if good else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def write_facts(item):
    facts = {"schema": SCHEMA, "requested_revision": item["requested_revision"], "fetched_utc": item["fetched_utc"],
             **{k: item[k] for k in FACTS}}
    pending = item["path"] + ".json.part"
    with open_part(pending, 0) as stream:
        stream.write((json.dumps(facts, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    os.replace(pending, item["path"] + ".json")


def outside(cache, path):
    """True if a link leads from this place in the cache to another folder."""
    return not os.path.realpath(path).startswith(os.path.join(os.path.realpath(cache), ""))


def is_cached(cache, item):
    """True if the final file is there and still has the right bytes. Hashed again on every use."""
    path = item["path"]
    if not os.path.isfile(path):
        return False
    if os.path.getsize(path) != item["size"] or file_sha256(path) != item["sha256"]:
        return False
    facts = read_facts(path)
    if facts and all(facts[k] == item[k] for k in FACTS):
        item["fetched_utc"] = facts["fetched_utc"]
    elif not outside(cache, path):  # an earlier run stopped before it wrote the facts
        write_facts(item)
    return True


def from_cache(cache, spec, names):
    """Items for a full commit id that was fetched before. This path sends no request.

    Their size and SHA-256 come from the JSON file that was written after the first download.
    """
    items = []
    for name in names if COMMIT.fullmatch(spec.revision) else []:
        for twin in (False, True):
            path = cached_path(cache, spec.repository, spec.revision, name, twin)
            facts = read_facts(path)
            if facts and os.path.isfile(path) and (facts.get("repository"), facts.get("file"), facts.get("commit")) == \
                    (spec.repository, name, spec.revision):
                break
        else:
            return None
        items.append(dict({k: facts[k] for k in FACTS}, path=path, requested_revision=spec.revision,
                          fetched_utc=facts["fetched_utc"], checked_against="saved_record"))
    return items or None


def locate(hub, cache, spec):
    """Return (facts for each file of one input, True if all of them are in the cache)."""
    names = split_parts(spec.file)
    if len(names) > 1:
        note("quantcheck hub: %s is a split model. All %d parts are needed." % (spec.file, len(names)))
    found = from_cache(cache, spec, names)
    if found and all(is_cached(cache, item) for item in found):
        return found, True
    repository, commit = hub.resolve(spec)
    if repository != spec.repository:
        note("quantcheck hub: %s is named %s on the Hub" % (spec.repository, repository))
    listed, items = hub.files(spec, repository, commit), []
    folded = Counter(name.lower() for name in listed)
    for name in names:
        if name not in listed:
            raise HubError("file %s not found in %s at revision %s. Run quantcheck hub ls hf:%s for the list."
                           % (name, repository, spec.revision, repository))
        size, digest = listed[name]
        if digest == HIDDEN:
            raise hub.gated(repository)
        if digest is None:
            raise HubError("the Hub lists no SHA-256 for %s, so it cannot be verified. It was not fetched." % name)
        items.append(dict(repository=repository, file=name, commit=commit, size=size, sha256=digest,
                          requested_revision=spec.revision, checked_against="hub",
                          path=cached_path(cache, repository, commit, name, folded[name.lower()] > 1),
                          fetched_utc=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    return items, all([is_cached(cache, item) for item in items])


@contextlib.contextmanager
def only_one(cache, tell=None):
    """Let one process at a time add files to the cache. The system drops the lock if it dies."""
    os.makedirs(cache, mode=0o700, exist_ok=True)
    with open(os.path.join(cache, ".lock"), "a+b") as stream:
        try:
            import fcntl

            def take():
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:  # Windows
            import msvcrt

            def take():
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        told = False
        while True:
            try:
                take()
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES, errno.EDEADLK):
                    raise
            if not told:
                (tell or note)("quantcheck hub: waiting for another quantcheck that uses this cache")
                told = True
            time.sleep(0.5)
        yield


def get(hub, item):
    """Download, verify and only then give the file its final name."""
    if os.path.exists(item["path"]):
        note("quantcheck hub: the cached copy of %s was changed, so it is fetched again" % item["file"])
    note("quantcheck hub: downloading %s, %d bytes (%s)" % (item["file"], item["size"], show_size(item["size"])))
    os.makedirs(os.path.dirname(item["path"]), exist_ok=True)
    hub.download(item)
    part = item["path"] + ".part"
    digest = file_sha256(part)
    if os.path.getsize(part) != item["size"] or digest != item["sha256"]:
        os.unlink(part)
        raise HubError("checksum mismatch for %s: the Hub lists SHA-256 %s, the download has %s. It was deleted."
                       % (item["file"], item["sha256"], digest))
    os.replace(part, item["path"])
    write_facts(item)


def check_room(cache, groups, max_size):
    """Refuse before the first byte if a model is over the limit or the files would fill the disk."""
    for items in groups:
        size = sum(i["size"] for i in items)
        if size > max_size:
            first = items[0]
            raise HubError("%s has %s, more than the limit of %s. To allow it, run quantcheck fetch --max-size %dG %s "
                           "first." % (first["file"], show_size(size), show_size(max_size), -(-size // 10**9),
                                       shlex.quote("hf:%s/%s@%s" % (first["repository"], first["file"], first["commit"]))))
    need = 0
    for path, size in {i["path"]: i["size"] for items in groups for i in items}.items():  # two inputs can be one file
        part = path + ".part"
        need += max(0, size - (os.path.getsize(part) if os.path.isfile(part) and not linked(part) else 0))
    free = free_space(cache)
    if free < need + MARGIN:
        raise HubError("not enough disk space: %s to download and %s to keep free, but the disk of the cache folder "
                       "has %s. Free some space or set QUANTCHECK_CACHE." % (show_size(need), show_size(MARGIN),
                                                                               show_size(free)))


def check_distinct(items):
    """Stop if two files with different contents ended up as one file on this disk."""
    seen = {}
    for item in items:
        info = os.stat(item["path"])
        if seen.setdefault((info.st_dev, info.st_ino), item["sha256"]) != item["sha256"]:
            raise HubError("two different files share one place in the cache folder. Use another QUANTCHECK_CACHE.")


def fetch(texts, max_size=MAX_SIZE, single=False, tell=None):
    """Return one list of verified files for each input. With single=True a split model is refused.

    tell gets the few messages that name no file. It is for callers that hide the others.
    """
    specs = [parse_spec(t) for t in texts]
    for spec in specs:
        if single and len(split_parts(spec.file)) > 1:
            raise HubError("%s is a split model, and this check needs one GGUF for each build. Get the parts with "
                           "quantcheck fetch and join them with llama-gguf-split --merge." % spec.file)
    try:
        cache, hub = cache_folder(), Hub()
        located = [locate(hub, cache, s) for s in specs]
        groups = [items for items, _ in located]
        if not all(ready for _, ready in located):
            with only_one(cache, tell):
                # Another process may have added a file while this one waited.
                missing = [[i for i in items if not is_cached(cache, i)] for items, ready in located if not ready]
                check_room(cache, [items for items in missing if items], max_size)
                queue = [i for items in missing for i in items]
                for item in queue:
                    path = item["path"]
                    if outside(cache, path) or (os.path.lexists(path) and not read_facts(path)):
                        raise HubError("%s is in the way. It is not the wanted file, and nothing shows that this command put "
                                       "it there, so it was not changed. Move it, or set QUANTCHECK_CACHE to another "
                                       "folder." % path)
                number, count = 0, len({i["path"] for i in queue})
                for item in queue:
                    if not is_cached(cache, item):  # two inputs can name the same file
                        number += 1
                        if tell:
                            tell("quantcheck hub: downloading %d of %d model files, %s"
                                 % (number, count, show_size(item["size"])))
                        get(hub, item)
        check_distinct(i for items in groups for i in items)
    except OSError as exc:
        raise HubError("cannot use the cache folder (%s). Set QUANTCHECK_CACHE to another one."
                       % (exc.strerror or type(exc).__name__)) from None
    for item in (i for items in groups for i in items):
        note("quantcheck hub: verified repository=%s file=%s requested_revision=%s commit=%s size=%d sha256=%s "
             "fetched_utc=%s checked_against=%s" % tuple(item[k] for k in (
                 "repository", "file", "requested_revision", "commit", "size", "sha256", "fetched_utc",
                 "checked_against")))
    return groups


def finish(work):
    """Run one Hub command. Every refusal is one line on stderr and exit code 2."""
    try:
        return work()
    except HubError as exc:
        note("quantcheck hub: %s" % exc)
        return 2
    except KeyboardInterrupt:
        note("", "quantcheck hub: stopped. A partial download is kept. Run the same command again to continue.")
        return 130


def fetch_main(argv):
    parser = argparse.ArgumentParser(
        prog="quantcheck fetch", description="Download GGUF files from the Hugging Face Hub, verify size and SHA-256, "
        "and print where they are. compare and text --model accept the same hf: inputs directly.",
        epilog="Files go to QUANTCHECK_CACHE or a cache folder for this user. HF_TOKEN is used if it is set. "
               "It is needed only for gated or private repositories.")
    parser.add_argument("inputs", nargs="+", metavar="hf:OWNER/REPO/FILE.gguf[@REVISION]",
                        help="file to fetch. For a split model, name the first part")
    parser.add_argument("--max-size", type=read_size, default=MAX_SIZE, metavar="SIZE",
                        help="refuse a larger download for one model, for example 500M or 20G (default 10G)")
    parser.add_argument("--json", action="store_true", help="print the facts as JSON")
    args = parser.parse_args(argv)

    def work():
        items = [i for items in fetch(args.inputs, args.max_size) for i in items]
        if args.json:
            print(json.dumps({"files": items}, indent=2, sort_keys=True))
        else:
            print("\n\n".join("path    %s\nsize    %d\nsha256  %s\ncommit  %s"
                              % (i["path"], i["size"], i["sha256"], i["commit"]) for i in items))
        return 0
    return finish(work)


def hub_main(argv):
    parser = argparse.ArgumentParser(prog="quantcheck hub", description="Look at a repository on the Hugging Face Hub.")
    actions = parser.add_subparsers(dest="action", metavar="ls")
    actions.required = True
    listing = actions.add_parser("ls", help="list the GGUF files of a repository with their sizes",
                                 description="List the GGUF files of a repository with their sizes. Downloads no file.")
    listing.add_argument("repository", metavar="hf:OWNER/REPO[@REVISION]")
    listing.add_argument("--json", action="store_true", help="print the list as JSON")
    args = parser.parse_args(argv)

    def work():
        hub, spec = Hub(), parse_spec(args.repository, want_file=False)
        repository, commit = hub.resolve(spec)
        files = sorted(hub.files(spec, repository, commit).items())
        if not files:
            raise HubError("no GGUF files in %s at revision %s." % (repository, spec.revision))
        if args.json:
            print(json.dumps({"repository": repository, "requested_revision": spec.revision, "commit": commit,
                              "files": [{"file": n, "size": s, "sha256": None if d == HIDDEN else d} for n, (s, d) in files]}, indent=2))
            return 0
        print("repository  %s\nrevision    %s\ncommit      %s\n" % (repository, spec.revision, commit))
        for name, (size, digest) in files:
            reason = ("  (cannot be fetched: unusual file name)" if not safe_file(name) else
                      "  (gated: needs access and HF_TOKEN)" if digest == HIDDEN else
                      "  (cannot be fetched: no SHA-256 on the Hub)" if digest is None else "")
            print("%10s  %s%s" % (show_size(size), name if safe_file(name) else ascii(name), reason))
        print("\nUse a file as hf:%s/FILE.gguf@%s" % (repository, commit))
        return 0
    return finish(work)

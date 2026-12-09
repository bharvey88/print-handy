"""Direct file links (#607): any public link straight at a .stl/.3mf file.

Fully offline with a fake transport (model_job._open_once) and fake DNS
(model_job._resolve_host_ips) — the guarded fetch, its redirect handling and
its destination checks are the code under test, never the network.
"""
import asyncio
import io
import ipaddress
import json
import socket
import urllib.error
import urllib.request
import urllib.response
from email.message import Message
from pathlib import Path
from types import SimpleNamespace as S

import pytest

from print_handy.core import intake_resources, link_intake, prepared_intake
from print_handy.jobs import common as jobs_common
from print_handy.jobs import sources as jobs_sources
from tests.bound_names import setattr_bound
from .test_color_intake import state  # noqa: F401  (used by the e2e flow)
from .test_prepared_intake import Adapter, env  # noqa: F401  (env is the shared harness fixture)

PUBLIC = {"93.184.216.34"}
STL = b"solid direct\nendsolid direct\n"
TMF = b"PK\x03\x04" + b"\x00" * 64
DIRECT_URL = "https://files.example/models/benchy.stl"
DROPBOX_URL = "https://www.dropbox.com/s/abc123/benchy.stl?dl=0"


class FakeResponse:
    def __init__(self, body=b"", headers=None, status=200):
        self._body = body
        self._pos = 0
        self.headers = headers if headers is not None else {}
        self.status = status

    def read(self, n=-1):
        if self._pos >= len(self._body):
            return b""
        step = n if n and n > 0 else len(self._body)
        chunk = self._body[self._pos:self._pos + step]
        self._pos += len(chunk)
        return chunk

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def public_dns(monkeypatch):
    monkeypatch.setattr(jobs_sources, "_resolve_host_ips", lambda host: set(PUBLIC))
    return PUBLIC


def serve(monkeypatch, handler):
    calls = []

    def fake_open(url):
        calls.append(url)
        return handler(url)

    monkeypatch.setattr(jobs_sources, "_open_once", fake_open)
    return calls


def redirect(location, code=302):
    headers = Message()
    headers["Location"] = location
    return urllib.error.HTTPError("https://files.example/x", code, "redirect", headers, io.BytesIO(b""))


def job_and_source(url=DIRECT_URL):
    job = jobs_sources.inventory_for_url(url)
    return job, job["sources"][0]


# --------------------------------------------------------------------- link recognition

@pytest.mark.parametrize("text", [
    DIRECT_URL,
    "https://cdn.example.org/a/b/MODEL.3MF?token=xyz",
    "please print this https://files.example/benchy.stl for me",
    DROPBOX_URL,
    "https://www.dropbox.com/scl/fi/xyz/part.3mf?rlkey=abc&dl=0",
    "https://dl.dropboxusercontent.com/s/abc123/benchy.stl",
])
def test_model_link_accepts_direct_file_links(text):
    assert link_intake.model_link(text)


@pytest.mark.parametrize("text", [
    "https://example.com/about",
    "https://example.com/model.zip",
    "https://example.com/model.stl.exe",
    "no link at all",
    f"{DIRECT_URL} and https://files.example/other.stl",
])
def test_model_link_rejects_non_file_links(text):
    assert link_intake.model_link(text) is None


# --------------------------------------------------------------------- inventory / registry

def test_inventory_routes_direct_url():
    job, source = job_and_source()
    assert job["site"] == "direct"
    assert job["title"] == "benchy"
    assert source["name"] == "benchy.stl"
    assert source["download_url"] == DIRECT_URL


def test_inventory_unknown_non_file_link_names_direct_links():
    with pytest.raises(ValueError) as caught:
        jobs_sources.inventory_for_url("https://example.com/model/123")
    assert "direct link to a .stl/.3mf file" in str(caught.value)


def test_dropbox_share_link_rewritten_to_download_form():
    job, source = job_and_source(DROPBOX_URL)
    assert job["site"] == "direct"
    assert source["name"] == "benchy.stl"
    assert "dl=1" in source["download_url"] and "dl=0" not in source["download_url"]


def test_dropbox_scl_link_keeps_rlkey_and_sets_dl1():
    fetch = jobs_sources.dropbox_fetch_url(
        "https://www.dropbox.com/scl/fi/xyz/part.3mf?rlkey=abc&dl=0")
    assert "rlkey=abc" in fetch and "dl=1" in fetch


def test_dropboxusercontent_link_used_as_is():
    url = "https://dl.dropboxusercontent.com/s/abc123/benchy.stl"
    assert jobs_sources.dropbox_fetch_url(url) == url


# --------------------------------------------------------------------- guarded download

def test_download_direct_stl(public_dns, monkeypatch, tmp_path):
    serve(monkeypatch, lambda url: FakeResponse(STL, {"Content-Type": "application/octet-stream"}))
    job, source = job_and_source()
    dest = jobs_sources.download_for_site(job, source, tmp_path / "source")
    assert dest.name == "benchy.stl" and dest.read_bytes() == STL


def test_download_direct_3mf(public_dns, monkeypatch, tmp_path):
    serve(monkeypatch, lambda url: FakeResponse(TMF, {"Content-Type": "application/octet-stream"}))
    job, source = job_and_source("https://files.example/part.3mf")
    dest = jobs_sources.direct_download(job, source, tmp_path / "source")
    assert dest.name == "part.3mf" and dest.read_bytes() == TMF


def test_download_names_file_from_content_disposition(public_dns, monkeypatch, tmp_path):
    headers = {"Content-Type": "application/octet-stream",
               "Content-Disposition": 'attachment; filename="big-model.stl"'}
    serve(monkeypatch, lambda url: FakeResponse(STL, headers))
    job = jobs_sources.inventory_for_url("https://www.dropbox.com/s/abc123?dl=0")
    dest = jobs_sources.direct_download(job, job["sources"][0], tmp_path / "source")
    assert dest.name == "big-model.stl"


def test_download_follows_public_redirect(public_dns, monkeypatch, tmp_path):
    def handler(url):
        if url == DIRECT_URL:
            raise redirect("https://cdn.example/final.stl")
        return FakeResponse(STL, {"Content-Type": "application/octet-stream"})

    calls = serve(monkeypatch, handler)
    job, source = job_and_source()
    dest = jobs_sources.direct_download(job, source, tmp_path / "source")
    assert dest.name == "final.stl" and len(calls) == 2


def test_download_redirect_to_private_address_refused(public_dns, monkeypatch, tmp_path):
    calls = serve(monkeypatch, lambda url: (_ for _ in ()).throw(
        redirect("http://127.0.0.1/evil.stl")))
    job, source = job_and_source()
    with pytest.raises(jobs_sources.DirectLinkError, match="not a public address"):
        jobs_sources.direct_download(job, source, tmp_path / "source")
    assert len(calls) == 1  # the private target was never opened


def test_download_redirect_loop_refused(public_dns, monkeypatch, tmp_path):
    serve(monkeypatch, lambda url: (_ for _ in ()).throw(redirect(DIRECT_URL)))
    job, source = job_and_source()
    with pytest.raises(jobs_sources.DirectLinkError, match="redirected too many times"):
        jobs_sources.direct_download(job, source, tmp_path / "source")


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/model.stl",
    "http://localhost/model.stl",
    "https://user:secret@files.example/model.stl",
])
def test_download_non_public_or_credentialed_refused(monkeypatch, tmp_path, url):
    calls = serve(monkeypatch, lambda u: FakeResponse(STL))
    job = jobs_sources.direct_inventory(url)
    with pytest.raises(jobs_sources.DirectLinkError):
        jobs_sources.direct_download(job, job["sources"][0], tmp_path / "source")
    assert calls == []


def test_download_private_hostname_refused_before_connect(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs_sources, "_resolve_host_ips", lambda host: {"192.168.0.9"})
    calls = serve(monkeypatch, lambda u: FakeResponse(STL))
    job, source = job_and_source()
    with pytest.raises(jobs_sources.DirectLinkError, match="not a public address"):
        jobs_sources.direct_download(job, source, tmp_path / "source")
    assert calls == []


def test_download_html_page_refused(public_dns, monkeypatch, tmp_path):
    serve(monkeypatch, lambda url: FakeResponse(
        b"<html><body>preview</body></html>", {"Content-Type": "text/html; charset=utf-8"}))
    job, source = job_and_source()
    target = tmp_path / "source"
    with pytest.raises(jobs_sources.DirectLinkError, match="web page instead of a print file"):
        jobs_sources.direct_download(job, source, target)
    assert list(target.iterdir()) == []


def test_download_html_bytes_at_stl_url_refused(public_dns, monkeypatch, tmp_path):
    serve(monkeypatch, lambda url: FakeResponse(
        b"<!DOCTYPE html><html>share page</html>", {"Content-Type": "application/octet-stream"}))
    job, source = job_and_source()
    target = tmp_path / "source"
    with pytest.raises(jobs_sources.DirectLinkError, match="web page instead of a print file"):
        jobs_sources.direct_download(job, source, target)
    assert list(target.iterdir()) == []  # the spoofed file was removed, not saved as a model


def test_download_non_zip_3mf_refused(public_dns, monkeypatch, tmp_path):
    serve(monkeypatch, lambda url: FakeResponse(STL, {"Content-Type": "application/octet-stream"}))
    job, source = job_and_source("https://files.example/part.3mf")
    with pytest.raises(jobs_sources.DirectLinkError, match="not a 3MF file"):
        jobs_sources.direct_download(job, source, tmp_path / "source")


def test_download_unsupported_type_refused(public_dns, monkeypatch, tmp_path):
    headers = {"Content-Type": "application/zip",
               "Content-Disposition": 'attachment; filename="model.zip"'}
    serve(monkeypatch, lambda url: FakeResponse(b"PK\x03\x04rest", headers))
    job, source = job_and_source()
    with pytest.raises(jobs_sources.DirectLinkError, match="not a print file"):
        jobs_sources.direct_download(job, source, tmp_path / "source")


def test_download_over_former_cap_succeeds(public_dns, monkeypatch, tmp_path):
    """A download larger than the former 200 MiB cap is accepted. (#1824)"""
    # 1 MiB is enough to show the old refusal path is gone; the unit test covers >200 MiB.
    serve(monkeypatch, lambda url: FakeResponse(b"x" * (1024 * 1024),
                                                {"Content-Type": "application/octet-stream"}))
    job, source = job_and_source()
    target = tmp_path / "source"
    result = jobs_sources.direct_download(job, source, target)
    assert result.exists()
    assert result.stat().st_size == 1024 * 1024


def test_download_host_unreachable_named(public_dns, monkeypatch, tmp_path):
    def handler(url):
        raise urllib.error.URLError("no route")

    serve(monkeypatch, handler)
    job, source = job_and_source()
    with pytest.raises(jobs_sources.DirectLinkError, match="could not reach the host"):
        jobs_sources.direct_download(job, source, tmp_path / "source")


def test_download_http_404_named(public_dns, monkeypatch, tmp_path):
    def handler(url):
        raise urllib.error.HTTPError(url, 404, "not found", Message(), io.BytesIO(b""))

    serve(monkeypatch, handler)
    job, source = job_and_source()
    with pytest.raises(jobs_sources.DirectLinkError, match="HTTP 404"):
        jobs_sources.direct_download(job, source, tmp_path / "source")


# --------------------------------------------------------------------- model site downloads

SITE_FILE_URL = "https://files.printables.example/media/benchy.stl"
THING_FILE_URL = "https://api.thingiverse.com/files/101/download"


def site_transport(monkeypatch, answers):
    """Answer model site downloads from ``answers`` (url -> (status, headers, body)).

    Only the socket layer is faked: urllib's opener and redirect handling run
    as in production, and urlopen gets the same fake so nothing reaches the
    network. Returns the (url, Authorization header) of every request opened."""
    opened = []

    def answer(req):
        opened.append((req.full_url, req.get_header("Authorization")))
        status, headers, body = answers[req.full_url]
        msg = Message()
        for key, value in headers.items():
            msg[key] = value
        response = urllib.response.addinfourl(io.BytesIO(body), msg, req.full_url, status)
        response.msg = "answer"
        return response

    class FakeHTTP(urllib.request.HTTPHandler):
        def http_open(self, req):
            return answer(req)

    class FakeHTTPS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return answer(req)

    real_build_opener = urllib.request.build_opener

    def build_opener(*handlers):
        return real_build_opener(urllib.request.ProxyHandler({}), FakeHTTP(), FakeHTTPS(), *handlers)

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: build_opener().open(req, timeout=timeout))
    return opened


def printables_file(monkeypatch, tmp_path, url):
    """A Printables job and source whose download-link answer is ``url`` (no sign-in)."""
    setattr_bound(monkeypatch, jobs_common, "ARCHIVE", tmp_path / "empty-archive")
    monkeypatch.setattr(jobs_sources, "gql", lambda query, variables: {
        "data": {"getDownloadLink": {"ok": True, "output": {"link": url}}}})
    return ({"site": "printables", "model_id": "3111"},
            {"id": 7, "name": "benchy.stl", "kind": "stls"})


def thingiverse_file(monkeypatch, tmp_path, url):
    """A Thingiverse job and source whose download_url is ``url`` (signed in)."""
    setattr_bound(monkeypatch, jobs_common, "ARCHIVE", tmp_path / "empty-archive")
    monkeypatch.setattr(jobs_sources, "thingiverse_headers",
                        lambda: {"Authorization": "Bearer test-token"})
    return ({"site": "thingiverse", "model_id": "763622"},
            {"id": 101, "name": "benchy.stl", "download_url": url})


def ipv4(*octets):
    """A dotted IPv4 address built from its octets, so the file names no private address."""
    return ".".join(str(octet) for octet in octets)


PRIVATE_LAN = ipv4(10, 0, 0, 5)
HOME_LAN = ipv4(192, 168, 0, 9)
CLOUD_METADATA = ipv4(169, 254, 169, 254)


@pytest.mark.parametrize("address", ["127.0.0.1", PRIVATE_LAN, CLOUD_METADATA])
def test_site_download_to_non_public_address_refused(monkeypatch, tmp_path, address):
    # The file URL comes from the site's API answer: it gets the direct-link check.
    monkeypatch.setattr(jobs_sources, "_resolve_host_ips", lambda host: {address})
    opened = site_transport(monkeypatch, {SITE_FILE_URL: (200, {}, STL)})
    job, source = printables_file(monkeypatch, tmp_path, SITE_FILE_URL)
    with pytest.raises(jobs_sources.DirectLinkError, match="not a public address"):
        jobs_sources.download_for_site(job, source, tmp_path / "source")
    assert opened == []
    assert not (tmp_path / "source").exists()


@pytest.mark.parametrize("site_file", [printables_file, thingiverse_file])
def test_site_download_redirect_to_non_public_address_refused(monkeypatch, tmp_path, site_file):
    start = SITE_FILE_URL if site_file is printables_file else THING_FILE_URL
    inside = "http://intranet.example/benchy.stl"
    monkeypatch.setattr(jobs_sources, "_resolve_host_ips",
                        lambda host: {HOME_LAN} if host == "intranet.example" else set(PUBLIC))
    opened = site_transport(monkeypatch, {
        start: (302, {"Location": inside}, b""),
        inside: (200, {}, STL)})
    job, source = site_file(monkeypatch, tmp_path, start)
    with pytest.raises(jobs_sources.DirectLinkError, match="not a public address"):
        jobs_sources.download_for_site(job, source, tmp_path / "source")
    assert [url for url, _ in opened] == [start]  # the redirect target was never opened


def test_site_download_public_file_still_downloads(public_dns, monkeypatch, tmp_path):
    site_transport(monkeypatch, {SITE_FILE_URL: (200, {}, STL)})
    job, source = printables_file(monkeypatch, tmp_path, SITE_FILE_URL)
    dest = jobs_sources.download_for_site(job, source, tmp_path / "source")
    assert dest == tmp_path / "source" / "benchy.stl" and dest.read_bytes() == STL


def test_site_download_public_redirect_still_downloads(public_dns, monkeypatch, tmp_path):
    storage = "https://storage.thingiverse.example/benchy.stl?signature=1"
    opened = site_transport(monkeypatch, {
        THING_FILE_URL: (302, {"Location": storage}, b""),
        storage: (200, {}, STL)})
    job, source = thingiverse_file(monkeypatch, tmp_path, THING_FILE_URL)
    dest = jobs_sources.download_for_site(job, source, tmp_path / "source")
    assert dest.read_bytes() == STL
    # The token still stays with the site and is not sent to the storage host.
    assert opened == [(THING_FILE_URL, "Bearer test-token"), (storage, None)]


REBOUND_HOST = "files.rebind.example"


def rebinding_network(monkeypatch, pages):
    """Fake DNS and sockets where REBOUND_HOST turns private after its first lookup.

    The first lookup of REBOUND_HOST answers a public address and every later
    one a private address (DNS rebinding); other names stay public. Each dial
    resolves the address it is handed, as socket.create_connection does, records
    the address it reached, and answers plain HTTP from ``pages`` (url -> (status,
    headers, body)). Returns the list of addresses reached."""
    lookups = {}
    reached = []

    def getaddrinfo(host, port, *args, **kwargs):
        try:
            ip = str(ipaddress.ip_address(host))
        except ValueError:
            lookups[host] = lookups.get(host, 0) + 1
            rebound = host == REBOUND_HOST and lookups[host] > 1
            ip = PRIVATE_LAN if rebound else next(iter(PUBLIC))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))]

    class Sock:
        def __init__(self):
            self.sent = b""

        def sendall(self, data):
            self.sent += data

        def makefile(self, mode):
            head = self.sent.decode("latin-1").split("\r\n")
            host = next(line.split(":", 1)[1].strip() for line in head
                        if line.lower().startswith("host:"))
            status, headers, body = pages[f"http://{host}{head[0].split()[1]}"]
            lines = [f"HTTP/1.1 {status} answer", f"Content-Length: {len(body)}"]
            lines += [f"{key}: {value}" for key, value in headers.items()]
            return io.BytesIO("\r\n".join(lines).encode() + b"\r\n\r\n" + body)

        def setsockopt(self, *args):
            pass

        def close(self):
            pass

    def create_connection(address, *args, **kwargs):
        reached.append(socket.getaddrinfo(address[0], address[1])[0][4][0])
        return Sock()

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    return reached


def test_site_download_refuses_a_host_that_rebinds_to_private(monkeypatch, tmp_path):
    # Public when checked, private when urllib would look it up again to connect.
    url = f"http://{REBOUND_HOST}/media/benchy.stl"
    reached = rebinding_network(monkeypatch, {url: (200, {}, STL)})
    job, source = printables_file(monkeypatch, tmp_path, url)
    with pytest.raises(jobs_sources.DirectLinkError, match="not a public address"):
        jobs_sources.download_for_site(job, source, tmp_path / "source")
    assert reached == []
    assert not (tmp_path / "source" / "benchy.stl").exists()


def test_site_download_refuses_a_redirect_host_that_rebinds_to_private(monkeypatch, tmp_path):
    start = "http://downloads.thingiverse.example/files/101"
    storage = f"http://{REBOUND_HOST}/benchy.stl?signature=1"
    reached = rebinding_network(monkeypatch, {
        start: (302, {"Location": storage}, b""),
        storage: (200, {}, STL)})
    job, source = thingiverse_file(monkeypatch, tmp_path, start)
    with pytest.raises(jobs_sources.DirectLinkError, match="not a public address"):
        jobs_sources.download_for_site(job, source, tmp_path / "source")
    assert reached == sorted(PUBLIC)  # only the site itself, never the rebound host


def test_site_download_dials_the_checked_address_and_keeps_the_host_name(public_dns, monkeypatch):
    # The socket goes to the checked address; TLS still names and verifies the host.
    dialed, tls_names = [], []

    class Context:
        def wrap_socket(self, sock, server_hostname=None):
            tls_names.append(server_hostname)
            return sock

    monkeypatch.setattr(socket, "create_connection",
                        lambda address, *args: dialed.append(address) or S(setsockopt=lambda *a: None))
    conn = jobs_sources._PublicDialHTTPSConnection("files.example", context=Context())
    conn.connect()
    assert dialed == [(next(iter(PUBLIC)), 443)]
    assert tls_names == ["files.example"]


# --------------------------------------------------------------------- prepared intake e2e

def test_prepared_intake_direct_link_html_refusal_names_cause(env, monkeypatch):
    monkeypatch.setattr(jobs_sources, "_resolve_host_ips", lambda host: set(PUBLIC))
    monkeypatch.setattr(jobs_sources, "_open_once", lambda url: FakeResponse(
        b"<html><body>share page</body></html>", {"Content-Type": "text/html"}))

    async def fake_preview(*args, **kw):
        pass

    monkeypatch.setattr(prepared_intake, "send_preview", fake_preview)
    event = S(source=S(chat_id="c1", thread_id=None, user_id="u"),
              message_id="direct1", text=DIRECT_URL)
    adapter = Adapter([])
    asyncio.run(prepared_intake.prepare_link(event, adapter, state(), env.root, timeout=1))
    receipt = json.loads(next(env.root.glob("*.json")).read_text())
    assert receipt["status"] == "FAILED"
    posts = [c for c in adapter.sent if "web page instead of a print file" in c]
    assert posts and posts[0].startswith("That file could not be fetched.")

"""The firewall header reaches the store, and only the store."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from src.woocommerce.client import ACCESS_HEADER, WooCommerceClient, site_access_headers


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.headers["Host"].split(":")[0], self.headers.get(ACCESS_HEADER)))
            if "redirect" in self.path:
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_port}/elsewhere")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")


def client(url):
    return WooCommerceClient(url, "k", "s", "", "")


def test_sent_to_store_but_not_after_redirect_to_another_host(server, monkeypatch):
    url, seen = server
    monkeypatch.setenv("SITE_ACCESS_TOKEN", " tok\n")
    client(url).get("products")
    client(url).get("redirect")
    assert seen == [("127.0.0.1", "tok"), ("127.0.0.1", "tok"), ("localhost", None)]


def test_absent_when_not_configured(server, monkeypatch):
    url, seen = server
    monkeypatch.delenv("SITE_ACCESS_TOKEN", raising=False)
    client(url).get("products")
    assert site_access_headers() == {} and seen == [("127.0.0.1", None)]

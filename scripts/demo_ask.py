"""Run the incident Q&A demo with synthetic records and server-side OpenAI access."""

import argparse
import os
import re
import shutil
import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import handler
from domain.investigation import Evidence, InMemoryEvidenceRepository, InMemoryIncidentRepository
from services.incidents import IncidentQueryService


def seed_incident():
    investigation = "INV-INVENTORY-DEMO"
    evidence = InMemoryEvidenceRepository()
    evidence.add(Evidence(
        "DEMO-E1", investigation, "activity_record",
        "The inventory activity record identifies the requesting role.",
        {"principal": "inventory-reader-demo"},
    ))
    evidence.add(Evidence(
        "DEMO-E2", investigation, "request_record",
        "The request log records the region of the inventory request.",
        {"region": "ca-central-1"},
    ))
    incidents = InMemoryIncidentRepository()
    record = incidents.create({
        "investigation_id": investigation,
        "title": "Inventory request review",
        "summary": "Two synthetic records describe an inventory request and the role that issued it.",
        "severity": "low", "status": "open", "occurred_at": "2026-11-17T15:00:00Z",
        "evidence_ids": ["DEMO-E1", "DEMO-E2"],
    })
    return record["id"], IncidentQueryService(incidents, evidence)


def build_frontend(directory):
    node = shutil.which("node")
    if not node or not (ROOT / "node_modules/vite").is_dir():
        raise SystemExit("Install Node.js and run npm ci in the repository before starting the demo.")
    # Pass only OS essentials to the build. Vite also skips project .env files.
    names = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
    env = {name: os.environ[name] for name in names if name in os.environ}
    env.update(VITE_API_URL="/api", VITE_USE_MOCK="false")
    build = (
        "import { build } from 'vite'; "
        "await build({ envDir: false, build: { outDir: process.argv[1], emptyOutDir: false } });"
    )
    subprocess.run([node, "--input-type=module", "-e", build, directory],
                   cwd=ROOT, env=env, check=True)


class DemoHTTPHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; connect-src 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def parse_request(self):
        if not super().parse_request():
            return False
        port = self.server.server_port
        self.authority = "127.0.0.1" if port == 80 else f"127.0.0.1:{port}"
        if self.headers.get_all("Host") not in ([self.authority], [f"127.0.0.1:{port}"]):
            self.send_error(403, "Use the printed loopback address.")
            return False
        return True

    def do_GET(self):
        if self.path.startswith("/api/"):
            self.serve_api()
        else:
            super().do_GET()

    def do_POST(self):
        if self.headers.get_all("Origin") != [f"http://{self.authority}"]:
            self.send_error(403, "Submit questions from the local demo page.")
            return
        if self.headers.get_content_type() != "application/json":
            self.send_error(415, "Expected application/json.")
            return
        self.serve_api()

    def serve_api(self):
        url = urlsplit(self.path)
        path = url.path.removeprefix("/api")
        is_read = self.command == "GET" and re.fullmatch(r"/incidents(?:/[^/]+)?", path)
        is_ask = self.command == "POST" and re.fullmatch(r"/incidents/[^/]+/questions", path)
        if not self.path.startswith("/api/") or not (is_read or is_ask):
            self.send_error(404)
            return
        event = {"rawPath": path, "rawQueryString": url.query,
                 "requestContext": {"http": {"method": self.command}}}
        if is_ask:
            lengths = self.headers.get_all("Content-Length", [])
            if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                    or not re.fullmatch(r"[0-9]{1,5}", lengths[0])):
                self.send_error(400, "Expected one bounded Content-Length.")
                return
            length = int(lengths[0])
            if length > 24_000:
                self.send_error(413)
                return
            try:
                event["body"] = self.rfile.read(length).decode("utf-8")
            except UnicodeDecodeError:
                self.send_error(400, "Expected UTF-8 JSON.")
                return
        result = handler.handler(event, None)
        body = result["body"].encode("utf-8")
        self.send_response(result["statusCode"])
        for key, value in result["headers"].items():
            self.send_header(key, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4174, help="Loopback port (default 4174).")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535.")
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        parser.error("Set OPENAI_API_KEY in the server environment before starting the demo.")
    os.environ["ASK_PROVIDER"] = "openai"
    os.environ.setdefault("OPENAI_MODEL", "gpt-6.2-sol")
    incident_id, queries = seed_incident()
    # Use the normal Lambda routes and model factory, replacing only the storage boundary.
    handler._incident_query_service = lambda: queries
    with TemporaryDirectory(prefix="alertchain-ask-") as directory:
        build_frontend(directory)
        with ThreadingHTTPServer(("127.0.0.1", args.port),
                                 partial(DemoHTTPHandler, directory=directory)) as server:
            print(f"Open http://127.0.0.1:{server.server_port}/#/incidents/{incident_id}/ask", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()

"""Optional loopback-only prompt recorder using a local MLX checkpoint."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
from threading import Lock
import sys

from record import Checkpoint, ROOT, record, portable


class Handler(BaseHTTPRequestHandler):
    """No file browsing, prompt logging, cross-origin access, or external calls."""
    def log_message(self, *args):
        pass

    def send_page_headers(self, mime, length=None):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "font-src data:; img-src data:; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.send_error(403)
        if self.path not in ("/", "/index.html"):
            return self.send_error(404)
        html = (ROOT / "index.html").read_bytes()
        meta = f'<meta name="local-recorder" content="{self.server.key}">'
        html = html.replace(b"<head>", b"<head>" + meta.encode(), 1)
        self.send_page_headers("text/html; charset=utf-8", len(html))
        self.wfile.write(html)

    def emit(self, **response):
        payload = json.dumps(response, separators=(",", ":"), ensure_ascii=False)
        self.wfile.write((payload+"\n").encode())
        self.wfile.flush()

    def do_POST(self):
        if self.path != "/record":
            return self.send_error(404)
        if (self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get("X-Atlas-Session") != self.server.key
                or self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= 4096:
                raise ValueError()
            body = json.loads(self.rfile.read(n))
            prompt, tokens = body["prompt"], body["tokens"]
            if type(prompt) is not str or len(prompt) > 320 or type(tokens) is not int:
                raise ValueError()
        except (UnicodeError, KeyError, ValueError, TypeError):
            return self.send_error(400)

        self.send_page_headers("application/x-ndjson; charset=utf-8")
        if not self.server.busy.acquire(blocking=False):
            self.emit(error="A local recording is in progress. Please try again shortly.")
            return
        try:
            def report(done, total):
                self.emit(done=done, total=total)
            try:
                meta, blob = record(self.server.weights, prompt, tokens, progress=report)
                self.emit(recording=portable(meta, blob))
            except ValueError as err:
                self.emit(error=str(err))
        except (BrokenPipeError, ConnectionResetError):
            pass  # Closing the dialog cancels the next token.
        finally:
            self.server.busy.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = Path.home() / "Models" / "Qwen4-35B-A3B-4bit"
    parser.add_argument("--model", type=Path, default=default)
    parser.add_argument("--port", type=int, default=4174)
    args = parser.parse_args()
    directory = args.model.expanduser()
    if not (directory / "model.safetensors.index.json").exists():
        sys.exit(f"Missing MLX Qwen4 checkpoint. Supply --model /path/to/Qwen4-35B-A3B-4bit")
    if not (ROOT/"index.html").exists():
        sys.exit("Build the HTML with npm run build first.")
    weights = Checkpoint(directory)
    weights.audit()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.host = f"127.0.0.1:{server.server_port}"
        server.key = secrets.token_hex(16)
        server.busy = Lock()
        server.weights = weights
        print(f"Neural Atlas with local recording on http://{server.host}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

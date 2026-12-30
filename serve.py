"""Serve only the bundled UI on loopback. No upload or file listing routes."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
from pathlib import Path
import webbrowser

WEB = Path(__file__).resolve().parent / "web"
ASSETS = frozenset("""
    index.html logo.svg app.css ui.css model.css fonts/dm-sans.woff2
    app.js pane.js ui.js icons.js demo.js demo-model.js import.js
    model.js model-controls.js model-gpu.js model-names.js
""".split())


class Viewer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def serve_asset(self, body):
        expected = f"127.0.0.1:{self.server.server_port}"
        name = "index.html" if self.path == "/" else self.path[1:]
        if self.headers.get_all("Host") != [expected] or name not in ASSETS:
            self.send_error(404)
            return
        path = (WEB / name).resolve()
        if path != WEB / name or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        content = "text/javascript" if name.endswith(".js") else mimetypes.guess_type(name)[0]
        self.send_response(200)
        self.send_header("Content-Type", content or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(data)

    def do_GET(self):
        self.serve_asset(True)

    def do_HEAD(self):
        self.serve_asset(False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8791)
    cli.add_argument("--no-browser", action="store_true")
    args = cli.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Viewer) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Spine is ready at {url}  (Ctrl+C to stop)", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

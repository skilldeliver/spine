"""Serve only the bundled UI on loopback. No upload or file listing routes.

With --data, service.py adds a local API that can read one data folder and run jobs.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import signal
import sys
import webbrowser

WEB = Path(__file__).resolve().parent / "web"
ASSETS = frozenset("""
    index.html logo.svg app.css ui.css model.css fonts/dm-sans.woff2
    app.js pane.js ui.js icons.js demo.js demo-model.js import.js
    model.js model-controls.js model-gpu.js model-names.js
    library.js library.css
""".split())


class Viewer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def own_host(self):
        return self.headers.get_all("Host") == [f"127.0.0.1:{self.server.server_port}"]

    def start_response(self, content, length, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def send_json(self, value, status=200):
        data = json.dumps(value).encode()
        self.start_response("application/json", len(data), status)
        self.wfile.write(data)

    def serve_asset(self, body):
        name = "index.html" if self.path == "/" else self.path[1:]
        if not self.own_host() or name not in ASSETS:
            self.send_error(404)
            return
        path = (WEB / name).resolve()
        if path != WEB / name or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        content = "text/javascript" if name.endswith(".js") else mimetypes.guess_type(name)[0]
        self.start_response(content or "application/octet-stream", len(data))
        if body:
            self.wfile.write(data)

    def do_GET(self):
        # Tells the UI that automatic mode is off. service.py replaces this route.
        if self.path == "/api/status" and self.own_host():
            self.send_json({"enabled": False})
            return
        self.serve_asset(True)

    def do_HEAD(self):
        self.serve_asset(False)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8791)
    cli.add_argument("--no-browser", action="store_true")
    automatic = cli.add_argument_group("automatic mode", "Use all three options together.")
    automatic.add_argument("--data", type=Path, help="The only folder the browser may choose from")
    automatic.add_argument("--results", type=Path, help="Private folder for generated files")
    automatic.add_argument("--weights", type=Path, help="Folder containing both model ZIPs")
    args = cli.parse_args()
    folders = (args.data, args.results, args.weights)
    service, handler = None, Viewer
    if any(folders):
        if not all(folders):
            cli.error("--data, --results and --weights must be used together")
        from service import Rejected, Service, automatic as extend

        try:
            service = Service(*folders)
        except Rejected as error:
            sys.exit(str(error))
        handler = extend(Viewer, service)
        # Stop a running job as well when a container or service manager ends the server.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"Spine is ready at {url}  (Ctrl+C to stop)", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        if service:
            service.close()


if __name__ == "__main__":
    main()

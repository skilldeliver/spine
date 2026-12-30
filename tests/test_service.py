"""Synthetic-only tests. Run python -m unittest discover -s tests -p test_service.py."""

import contextlib
import http.client
import io
import json
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import serve
import service as api

FIRST, SECOND = "0123456789abcdef", "fedcba9876543210"
OLD_ASSETS = set("""
    index.html logo.svg app.css ui.css model.css fonts/dm-sans.woff2
    app.js pane.js ui.js icons.js demo.js demo-model.js import.js
    model.js model-controls.js model-gpu.js model-names.js
""".split())
SERIES = dict(id="s1", study=1, plane="Sagittal", weighting="T2", slices=25,
              spacing=[0.7, 0.7, 3.3], suitable=True, reason=None)

# The scan folder's name selects the behavior. ARGS shows exactly what the server passed.
RUNNER = r'''
import json, os, signal, subprocess, sys, time
from pathlib import Path
args = dict(a[2:].split("=", 1) for a in sys.argv[1:])
mode = Path(args["source"]).name
results = Path(args["results"])
(results / "args.json").write_text(json.dumps(sys.argv[1:]))
def say(**event): print(json.dumps(event), flush=True)
def raw(text): sys.stdout.write(text + "\n"); sys.stdout.flush()
series = json.loads(SERIES)
def finish(model=True):
    folder = results / ID
    folder.mkdir()
    (folder / "images.spine-study.json").write_text("IMAGES")
    say(event="images", id=ID)
    if model: (folder / "model.spine-model.json").write_text("MODEL")
    say(event="done", id=ID, model=model)
if mode == "good" or mode.startswith("--"):
    say(event="step", step="find"); say(event="series", items=[series], chosen="s1")
    say(event="step", step="segment"); say(event="progress", value=0.5)
    finish()
elif mode == "imagesonly":
    say(event="series", items=[{**series, "suitable": False, "reason": "not_sagittal"}], chosen=None)
    finish(model=False)
elif mode == "crash":
    say(event="step", step="prepare"); print("/private/path", file=sys.stderr); os._exit(3)
elif mode == "late":
    finish(); sys.exit(1)
elif mode == "error":
    say(event="error", code="memory"); sys.exit(1)
elif mode == "junk":
    raw("Secret^Name"); raw("[" * 5000); raw("[1, 2]"); raw("null")
    raw('{"event": "step", "step": "/private/path"}'); raw('{"event": "step", "step": ["find"]}')
    raw('{"event": "progress", "value": NaN}'); raw('{"event": "progress", "value": 1' + "0" * 400 + "}")
    say(event="progress", value=True); say(event="progress", value=7)
    say(event="series", items=[{**series, "plane": "Secret"}], chosen="s1")
    say(event="series", items=[series, series], chosen="s1")
    say(event="series", items=[series], chosen="s9"); say(event="series", items="x", chosen=None)
    say(event="images", id="../../etc"); say(event="images", id="a" * 16); say(event="done", id=ID, model=True)
    sys.stdout.buffer.write(b"\xff\xfe\n"); sys.stdout.flush()
    raw('{"event": "step", "step": "' + "x" * 300000 + '"}')
    say(event="step", step="images", note="Secret^Name")
    say(event="series", items=[{**series, "description": "Secret^Name"}], chosen="s1")
    say(event="error", code="Secret^Name"); sys.exit(1)
elif mode in ("wait", "stubborn", "orphan", "detached"):
    if mode != "wait": signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen([sys.executable, "-c",
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(60)"],
        stdout=subprocess.PIPE if mode != "orphan" else None,
        start_new_session=mode in ("stubborn", "detached"))
    if child.stdout: child.stdout.readline()
    (results / "child").write_text(str(child.pid)); say(event="step", step="segment")
    if mode == "orphan": time.sleep(.3); sys.exit(1)
    if mode == "detached": os.kill(os.getpid(), signal.SIGKILL)  # As the kernel does without memory.
    time.sleep(60)
'''


def gone(pid):
    """A killed child may stay a zombie when the container has no init process."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z"
    except (FileNotFoundError, ProcessLookupError):
        return True


class Running:
    def __init__(self, handler):
        self.server = serve.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None, headers=(), drop=()):
        fields = {"X-Spine": "1", "Host": f"127.0.0.1:{self.port}", **dict(headers)}
        if body is not None:
            fields.setdefault("Content-Type", "application/json")
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
        for name in drop:
            fields.pop(name, None)
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            link.request(method, path, body, fields)
            response = link.getresponse()
            return response.status, response.headers, response.read()
        finally:
            link.close()

    def json(self, *args, **kwargs):
        status, _, data = self.request(*args, **kwargs)
        return status, json.loads(data)


class DefaultModeTests(unittest.TestCase):
    def setUp(self):
        self.web = Running(serve.Viewer)
        self.addCleanup(self.web.stop)

    def test_assets_and_disabled_api(self):
        self.assertEqual(serve.ASSETS, OLD_ASSETS | {"library.js", "library.css"})
        for name in OLD_ASSETS:
            status, headers, data = self.web.request("GET", "/" + name, drop=["X-Spine"])
            self.assertEqual((status, data), (200, (serve.WEB / name).read_bytes()))
            self.assertEqual(headers["Cache-Control"], "no-store")
        for path in ("/serve.py", "/../serve.py", "/fonts/dmsans-OFL.txt", "/index.html?x", "/web"):
            self.assertEqual(self.web.request("GET", path)[0], 404, path)
        self.assertEqual(self.web.json("GET", "/api/status", drop=["X-Spine"]),
                         (200, {"enabled": False}))
        for path in ("folders", "job", "jobs", "results", f"results/{FIRST}/images", "status?x", ""):
            self.assertEqual(self.web.request("GET", "/api/" + path)[0], 404, path)
        self.assertEqual(self.web.request("HEAD", "/")[0], 200)
        for method in ("POST", "DELETE", "PUT"):
            self.assertEqual(self.web.request(method, "/api/jobs", {"path": ""})[0], 501)
        for host in ("localhost", "evil.test", f"evil.test:{self.web.port}"):
            for path in ("/", "/api/status"):
                self.assertEqual(self.web.request("GET", path, headers={"Host": host})[0], 404)

    def test_options_belong_together(self):
        for options, message in ((["--data", "/tmp"], "used together"),
                                 (["--data", "/tmp", "--weights", "/tmp"], "used together")):
            with patch.object(sys, "argv", ["serve.py", *options]):
                with contextlib.redirect_stderr(io.StringIO()) as log:
                    with self.assertRaises(SystemExit):
                        serve.main()
            self.assertIn(message, log.getvalue())


class AutomaticTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data, self.results, self.weights = (self.root / n for n in ("data", "results", "weights"))
        self.weights.mkdir()
        for name in ("good", "imagesonly", "crash", "late", "error", "junk", "wait", "stubborn",
                     "orphan", "detached", "a/b", ".hidden/x", "a/.git", "--series=s9"):
            (self.data / name).mkdir(parents=True)
        (self.data / "a" / "scan.dcm").touch()
        (self.data / "a" / ".DS_Store").touch()
        outside = self.root / "outside"
        outside.mkdir()
        (self.data / "escape").symlink_to(outside)
        (self.data / "loop").symlink_to(self.data / "loop")
        (self.data / "peek").symlink_to(self.data / ".hidden")
        (self.data / "alias").symlink_to(self.data / "a")
        (self.root / "data-other").mkdir()
        script = self.root / "runner.py"
        script.write_text(f"ID = {FIRST!r}\nSERIES = {json.dumps(SERIES)!r}\n" + RUNNER)
        grace = patch.object(api, "GRACE", 0.5)
        packages = patch.object(api, "PACKAGES", ["json"])
        for item in (grace, packages):
            item.start()
            self.addCleanup(item.stop)
        self.service = api.Service(self.data, self.results, self.weights, (sys.executable, script))
        self.web = Running(api.automatic(serve.Viewer, self.service))
        self.addCleanup(self.web.stop)
        self.addCleanup(self.service.close)

    def start(self, path, status=202, **extra):
        result = self.web.json("POST", "/api/jobs", {"path": path, **extra})
        self.assertEqual(result[0], status, result)
        return result[1]

    def finish(self):
        self.assertTrue(self.service.job.ended.wait(15))
        return self.web.json("GET", "/api/job")[1]["job"]

    def wait_for(self, check):
        limit = time.monotonic() + 10
        while not check():
            self.assertLess(time.monotonic(), limit)
            time.sleep(0.01)

    def result(self, identifier, created="2026-01-02T03:04:05Z", model=True, **changes):
        folder = self.results / identifier
        folder.mkdir()
        (folder / "images.spine-study.json").write_text("IMAGES")
        if model:
            (folder / "model.spine-model.json").write_text("MODEL")
        record = dict(format="spine-result-v1", id=identifier, created=created, label="Scan",
                      series=[SERIES], chosen="s1", state="complete" if model else "images")
        (folder / "result.json").write_text(json.dumps({**record, **changes}))
        return folder

    def test_only_this_page_can_call_the_api(self):
        own = f"http://127.0.0.1:{self.web.port}"
        calls = [("GET", "/api/status", None), ("GET", "/api/folders", None),
                 ("GET", "/api/results", None), ("GET", f"/api/results/{FIRST}/images", None),
                 ("GET", "/api/job", None), ("DELETE", "/api/job", None),
                 ("POST", "/api/jobs", {"path": "good"})]
        for method, path, body in calls:
            for headers, drop, expected in (
                ({}, ["X-Spine"], 403),
                ({"X-Spine": "0"}, [], 403),
                ({"Origin": "http://evil.test"}, [], 403),
                ({"Origin": "null"}, [], 403),
                ({"Origin": f"http://localhost:{self.web.port}"}, [], 403),
                ({"Origin": own + ".evil.test"}, [], 403),
                ({"Sec-Fetch-Site": "cross-site"}, [], 403),
                ({"Sec-Fetch-Site": "same-site"}, [], 403),
                ({"Host": "evil.test"}, [], 404),
                ({"Host": f"localhost:{self.web.port}"}, [], 404),
            ):
                status, reply = self.web.request(method, path, body, headers, drop)[::2]
                self.assertEqual(status, expected, (method, path, headers))
                self.assertEqual(set(json.loads(reply)), {"error"})
        # What a form on another site could send without a preflight.
        for content in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
            fields = {"Content-Type": content}
            self.assertEqual(self.web.request("POST", "/api/jobs", {"path": "good"}, fields,
                                              ["X-Spine"])[0], 403)
            self.assertEqual(self.web.request("POST", "/api/jobs", {"path": "good"}, fields)[0], 415)
        status, headers, _ = self.web.request("OPTIONS", "/api/jobs", headers={
            "Origin": "http://evil.test", "Access-Control-Request-Method": "POST"})
        self.assertEqual(status, 501)
        self.assertFalse([name for name in headers if name.lower().startswith("access-control")])
        self.assertIsNone(self.service.job)
        fields = {"Origin": own, "Sec-Fetch-Site": "same-origin",
                  "Content-Type": "application/json; charset=utf-8"}
        self.assertEqual(self.web.request("POST", "/api/jobs", {"path": "good"}, fields)[0], 202)

    def test_methods_routes_and_status(self):
        for method, path in (("POST", "/api/status"), ("DELETE", "/api/folders"), ("GET", "/api/jobs"),
                             ("POST", "/api/job"), ("DELETE", "/api/results"),
                             ("DELETE", f"/api/results/{FIRST}/images")):
            self.assertEqual(self.web.json(method, path), (405, {"error": "method"}))
        for method in ("PUT", "PATCH", "TRACE", "CONNECT"):
            self.assertEqual(self.web.request(method, "/api/jobs")[0], 501)
        for path in ("/api/", "/api/x", "/api/status/", "/api/results/", "/api//status"):
            self.assertEqual(self.web.json("GET", path), (404, {"error": "not_found"}))
        self.assertEqual(self.web.json("POST", "/")[0], 404)
        self.assertEqual(self.web.json("GET", "/api/results?x=1")[0], 400)
        self.assertEqual(self.web.request("GET", "/app.js", drop=["X-Spine"])[0], 200)
        self.assertEqual(self.web.json("DELETE", "/api/job"), (404, {"error": "not_found"}))
        self.assertEqual(self.web.json("GET", "/api/status")[1], dict(
            enabled=True, ready=False, missing=["weights"], job=None))
        for name, size in api.WEIGHTS.items():
            with (self.weights / name).open("wb") as stream:
                stream.truncate(size)  # Sparse, so this takes no space.
        self.assertTrue(self.web.json("GET", "/api/status")[1]["ready"])
        with (self.weights / name).open("wb") as stream:
            stream.truncate(size - 1)
        with patch.object(api, "PACKAGES", ["json", "spine_missing_package"]):
            self.assertEqual(self.web.json("GET", "/api/status")[1]["missing"], ["weights", "packages"])
            self.assertEqual(self.start("good", 503), {"error": "packages"})

    def test_folders_stay_below_the_root(self):
        status, top = self.web.json("GET", "/api/folders")
        self.assertEqual((status, top["path"], top["parent"], top["files"]), (200, "", None, 0))
        self.assertEqual(top["folders"], sorted(
            ["good", "imagesonly", "crash", "late", "error", "junk", "wait", "stubborn", "orphan",
             "detached", "a", "alias", "--series=s9"]))
        self.assertEqual(self.web.json("GET", "/api/folders?path=a")[1],
                         {"path": "a", "parent": "", "folders": ["b"], "files": 1})
        self.assertEqual(self.web.json("GET", "/api/folders?path=a%2Fb")[1]["parent"], "a")
        self.assertEqual(self.web.json("GET", "/api/folders?path=alias")[1]["folders"], ["b"])
        for path in ("..", "a/..", "a/../..", "../data-other", "a/../../outside", "/", "/etc",
                     str(self.root / "outside"), "//etc", "a//b", "a/", "./a", ".", ".hidden",
                     ".hidden/x", "a/.git", "a\0"):
            for call in (lambda: self.web.json("GET", "/api/folders?path=" + api_quote(path)),
                         lambda: self.web.json("POST", "/api/jobs", {"path": path})):
                self.assertEqual(call()[0], 400, path)
        for path in ("escape", "loop", "peek", "peek/x", "missing", "a/scan.dcm", "alias/no",
                     "..\\..", "x" * 300, "%2e%2e"):
            expected = 400 if path.startswith(".") else 404
            for call in (lambda: self.web.json("GET", "/api/folders?path=" + api_quote(path)),
                         lambda: self.web.json("POST", "/api/jobs", {"path": path})):
                self.assertEqual(call()[0], expected, path)
        for query in ("path=a&path=b", "other=1", "path", "path=%ff", "path=%2e%2e%2f",
                      "path=" + "x" * 5000):
            self.assertEqual(self.web.json("GET", "/api/folders?" + query)[0], 400, query)
        self.assertIsNone(self.service.job)

    def test_bodies_are_small_and_exact(self):
        self.assertEqual(self.web.json("POST", "/api/jobs", b" " * 5000), (413, {"error": "too_large"}))
        for body in (b"", b"{", b"[]", b"null", b'"good"', b"\xff", b"[" * 4000, b"{}",
                     b'{"path": 1}', b'{"path": null}', b'{"path": ["good"]}', b'{"path": "\\ud800"}',
                     b'{"path": "good", "command": "x"}', b'{"path": "good", "series": null}',
                     b'{"path": "good", "series": "--x"}', b'{"path": "good", "series": "s1\\n"}'):
            self.assertIn(self.web.request("POST", "/api/jobs", body)[0], (400, 404), body)
        for extra in ("Content-Length: 5\r\nContent-Length: 15", "Content-Length: -1",
                      "Content-Length: x", "Transfer-Encoding: chunked", "X-None: 1"):
            with socket.create_connection(("127.0.0.1", self.web.port), 10) as link:
                link.sendall((f"POST /api/jobs HTTP/1.1\r\nHost: 127.0.0.1:{self.web.port}\r\nX-Spine: 1"
                              f"\r\nContent-Type: application/json\r\n{extra}\r\n\r\n").encode())
                self.assertIn(b" 400 ", link.makefile("rb").readline(), extra)
        self.assertIsNone(self.service.job)

    def test_complete_job_and_result_files(self):
        job = self.start("good")["job"]
        self.assertEqual((job["state"], job["path"], job["error"]), ("running", "good", None))
        job = self.finish()
        self.assertEqual(set(job), {"state", "path", "step", "progress", "elapsed", "series", "chosen",
                                    "images", "result", "model", "error"})
        self.assertEqual((job["state"], job["step"], job["images"], job["result"], job["model"]),
                         ("done", "segment", FIRST, FIRST, True))
        self.assertEqual((job["series"], job["chosen"]), ([SERIES], "s1"))
        arguments = json.loads((self.results / "args.json").read_text())
        self.assertEqual(arguments, [f"--source={self.data / 'good'}", f"--results={self.results}",
                                     f"--weights={self.weights}", "--label=good"])
        for kind, text in (("images", b"IMAGES"), ("model", b"MODEL")):
            status, headers, data = self.web.request("GET", f"/api/results/{FIRST}/{kind}")
            self.assertEqual((status, data), (200, text))
            self.assertEqual((headers["Content-Type"], headers["Cache-Control"]),
                             ("application/json", "no-store"))
        self.assertEqual(self.web.json("DELETE", "/api/job")[1]["job"]["state"], "done")

    def test_option_like_folder_and_series(self):
        self.start("--series=s9", series="s2")
        self.assertEqual(self.finish()["state"], "done")
        arguments = json.loads((self.results / "args.json").read_text())
        self.assertEqual(arguments[-2:], ["--label=--series=s9", "--series=s2"])

    def test_failed_runners(self):
        for mode, error in (("crash", "failed"), ("error", "memory"), ("late", "failed")):
            with self.subTest(mode):
                self.start(mode)
                job = self.finish()
                self.assertEqual((job["state"], job["error"], job["result"], job["model"]),
                                 ("failed", error, None, False))
        self.assertEqual(self.web.json("GET", "/api/status")[1]["job"]["state"], "failed")
        with patch.object(self.service, "runner", ("/missing/runner",)):
            self.assertEqual(self.start("good", 500), {"error": "failed"})

    def test_images_without_a_model(self):
        self.start("imagesonly")
        job = self.finish()
        self.assertEqual((job["state"], job["result"], job["model"], job["chosen"]),
                         ("done", FIRST, False, None))
        self.assertEqual(self.web.json("GET", f"/api/results/{FIRST}/model")[0], 404)

    def test_junk_never_reaches_the_browser(self):
        self.start("junk")
        job = self.finish()
        self.assertNotIn("Secret", json.dumps(job))
        self.assertNotIn("private", json.dumps(job))
        self.assertEqual((job["state"], job["step"], job["error"]), ("failed", "images", "failed"))
        self.assertEqual((job["series"], job["images"], job["result"]), ([SERIES], None, None))

    def test_one_job_at_a_time_and_cancel(self):
        for mode in ("wait", "stubborn"):
            with self.subTest(mode):
                (self.results / "child").unlink(missing_ok=True)
                self.start(mode)
                self.wait_for((self.results / "child").exists)
                self.assertEqual(self.start("good", 409), {"error": "busy"})
                self.wait_for(lambda: self.service.current()["step"] == "segment")
                leader = self.service.job.process.pid
                child = int((self.results / "child").read_text())
                self.assertFalse(gone(child))
                status, reply = self.web.json("DELETE", "/api/job")
                self.assertEqual((status, reply["job"]["state"], reply["job"]["error"]),
                                 (200, "cancelled", None))
                self.wait_for(lambda: gone(leader) and gone(child))
        self.start("good")
        self.assertEqual(self.finish()["state"], "done")

    def test_simultaneous_requests_start_one_job(self):
        replies = []
        threads = [threading.Thread(target=lambda: replies.append(
            self.web.json("POST", "/api/jobs", {"path": "wait"})[0])) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(replies), [202] + [409] * 7)

    def test_leftover_children_are_stopped(self):
        for mode in ("orphan", "detached"):
            with self.subTest(mode):
                self.start(mode)
                self.assertEqual(self.finish()["state"], "failed")
                child = int((self.results / "child").read_text())
                self.wait_for(lambda: gone(child))

    def test_close_stops_the_job(self):
        self.start("stubborn")
        self.wait_for((self.results / "child").exists)
        self.service.close()
        self.assertEqual(self.service.current()["state"], "cancelled")
        self.assertEqual(self.start("good", 409), {"error": "busy"})

    def test_result_list_and_confinement(self):
        self.result(FIRST)
        self.result(SECOND, created="2026-02-02T03:04:05.123456+00:00", model=False, chosen=None)
        for index, change in enumerate((dict(format="x"), dict(id=FIRST), dict(created="<b>"),
                                        dict(label=5), dict(series=[{"id": "s1"}]), dict(chosen="s7"))):
            self.result(f"{index:016x}", **change)
        (self.results / ("a" * 16)).mkdir()
        (self.results / ("b" * 16)).symlink_to(self.results / FIRST)
        (self.results / "c").mkdir()
        listed = self.web.json("GET", "/api/results")[1]["results"]
        self.assertEqual([(item["id"], item["model"]) for item in listed],
                         [(SECOND, False), (FIRST, True)])
        self.assertEqual(set(listed[0]), {"id", "created", "label", "series", "chosen", "model"})
        folder = self.results / ("d" * 16)
        folder.mkdir()
        (folder / "images.spine-study.json").symlink_to(self.weights)
        (folder / "model.spine-model.json").symlink_to(self.results / FIRST / "result.json")
        for path in ("../" + FIRST, "..%2f" + FIRST, FIRST.upper(), FIRST[:-1], FIRST + "0", "..", "",
                     "a" * 16, "b" * 16, "d" * 16, "g" * 16):
            for kind in ("images", "model"):
                self.assertEqual(self.web.json("GET", f"/api/results/{path}/{kind}")[0], 404, path)
        for kind in ("result.json", "work/log.txt", "labels.nii.gz", "images/", "images%00"):
            self.assertEqual(self.web.json("GET", f"/api/results/{FIRST}/{kind}")[0], 404, kind)

    def test_large_results_are_streamed(self):
        folder = self.result(FIRST)
        size = 40 * 1024**2
        with (folder / "images.spine-study.json").open("wb") as stream:
            stream.truncate(size)
        with patch.object(Path, "read_bytes", side_effect=AssertionError):
            status, headers, data = self.web.request("GET", f"/api/results/{FIRST}/images")
        self.assertEqual((status, int(headers["Content-Length"]), len(data)), (200, size, size))

    def test_results_stay_outside_git_and_private(self):
        fresh = self.root / "new-results"
        api.Service(self.data, fresh, self.weights)
        self.assertEqual(fresh.stat().st_mode & 0o777, 0o700)
        checkout = self.root / "checkout"
        (checkout / ".git").mkdir(parents=True)
        (checkout / "present").mkdir()
        for path in (checkout / "new", checkout / "present", ROOT / "results"):
            with self.assertRaises(api.Rejected):
                api.Service(self.data, path, self.weights)
        self.assertFalse((checkout / "new").exists())
        with self.assertRaises(api.Rejected):
            api.Service(self.root / "missing", fresh, self.weights)


class ProcessTests(unittest.TestCase):
    def test_server_exit_stops_the_job(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "data" / "stubborn").mkdir(parents=True)
            script = root / "runner.py"
            script.write_text(f"ID = {FIRST!r}\nSERIES = {json.dumps(SERIES)!r}\n" + RUNNER)
            wrapper = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); import serve, service\n"
                       f"service.PACKAGES, service.GRACE = ['json'], 0.5\n"
                       f"service.Service.__init__.__defaults__ = ((sys.executable, {str(script)!r}),)\n"
                       "serve.main()")
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            server = subprocess.Popen(
                [sys.executable, "-B", "-c", wrapper, "--port", str(port), "--no-browser", "--data",
                 root / "data", "--results", root / "results", "--weights", root / "weights"],
                stdout=subprocess.PIPE)
            try:
                self.assertIn(b"Spine is ready", server.stdout.readline())
                link = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                link.request("POST", "/api/jobs", b'{"path": "stubborn"}',
                             {"X-Spine": "1", "Content-Type": "application/json"})
                self.assertEqual(link.getresponse().status, 202)
                child = root / "results" / "child"
                limit = time.monotonic() + 10
                while not (child.exists() and child.read_text()) and time.monotonic() < limit:
                    time.sleep(0.01)
                server.send_signal(signal.SIGTERM)
                self.assertEqual(server.wait(10), 0)
                self.assertTrue(gone(int(child.read_text())))
            finally:
                server.kill()
                server.wait()
                server.stdout.close()


def api_quote(text):
    return "".join(f"%{byte:02x}" for byte in text.encode())


if __name__ == "__main__":
    unittest.main()

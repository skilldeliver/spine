"""Local API for automatic mode: browse one data folder, run one job, return results.

serve.py loads this only with --data. The scan is read by a separate runner process.
Its output is treated as untrusted, so only known steps, codes and numbers pass through.
"""

from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
from private_output import Rejected, destination, require

RUNNER = (sys.executable, str(ROOT / "reconstruction" / "auto.py"))
# Published release files. The runner verifies their digests before using them.
WEIGHTS = {
    "Dataset101_TotalSpineSeg_step1_r20260730.zip": 1050796717,
    "Dataset102_TotalSpineSeg_step2_r20260730.zip": 1051336160,
}
PACKAGES = """
    auglab fast_simplification meshlib nibabel nnunetv2 numpy pydicom scipy skimage
    torch totalspineseg trimesh
""".split()
FILES = {"images": "images.spine-study.json", "model": "model.spine-model.json"}

STEPS = ("find", "images", "prepare", "segment", "surfaces")
PLANES = ("Sagittal", "Axial", "Coronal", "Oblique")
WEIGHTINGS = ("T1", "T2", "STIR", None)
REASONS = ("compressed", "too_few_slices", "not_sagittal", "irregular", "unsupported", None)
CODES = ("no_dicom", "no_images", "no_suitable_series", "weights", "memory", "segmentation",
         "surfaces", "limits", "failed")
RESULT_ID = re.compile(r"[0-9a-f]{16}")
SERIES_ID = re.compile(r"s[0-9]{1,3}")
CREATED = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?(Z|\+00:00)")

MAX_BODY = 4096
MAX_LINE = 64 * 1024
MAX_RECORD = 256 * 1024
MAX_SERIES = 256
GRACE = 5  # Seconds between asking a job to stop and killing it.


class Refused(Exception):
    """An HTTP status with a fixed error code."""

    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def number(value, low, high):
    return type(value) in (int, float) and low <= value <= high  # Also rejects NaN.


def series_list(items, chosen):
    """Rebuild every entry field by field, or return None if anything looks wrong."""
    if not isinstance(items, list) or len(items) > MAX_SERIES:
        return None
    result = []
    for item in items:
        if not isinstance(item, dict):
            return None
        entry = {key: item.get(key) for key in
                 ("id", "study", "plane", "weighting", "slices", "spacing", "suitable", "reason")}
        spacing = entry["spacing"]
        if not (matches(SERIES_ID, entry["id"])
                and type(entry["study"]) is int and 1 <= entry["study"] <= 1000
                and entry["plane"] in PLANES and entry["weighting"] in WEIGHTINGS
                and type(entry["slices"]) is int and 0 <= entry["slices"] <= 100_000
                and (spacing is None or isinstance(spacing, list) and len(spacing) == 3
                     and all(value is None or number(value, 0, 10_000) for value in spacing))
                and type(entry["suitable"]) is bool and entry["reason"] in REASONS):
            return None
        result.append(entry)
    ids = {entry["id"] for entry in result}
    if len(ids) != len(result) or not (chosen is None or isinstance(chosen, str) and chosen in ids):
        return None
    return result


class Library:
    """Read-only access to folders below one root and to finished results."""

    def __init__(self, data, results):
        self.data, self.results = data, results

    def folder(self, path):
        """Resolve a relative POSIX path. Nothing outside the root can be reached or probed."""
        if not isinstance(path, str) or len(path) > 4096 or "\0" in path:
            raise Refused(400, "path")
        parts = path.split("/") if path else []
        if any(part in ("", "..") or part.startswith(".") for part in parts):
            raise Refused(400, "path")
        try:
            target = self.data.joinpath(*parts).resolve(strict=True)
            if self.visible(target) and target.is_dir():
                return target
        except (OSError, RuntimeError, ValueError):
            pass
        raise Refused(404, "not_found")

    def visible(self, target):
        if not target.is_relative_to(self.data):
            return False
        return not any(part.startswith(".") for part in target.relative_to(self.data).parts)

    def browse(self, path):
        target = self.folder(path)
        folders, files = [], 0
        try:
            with os.scandir(target) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    try:
                        entry.name.encode()
                        if entry.is_symlink() and not self.visible(Path(entry.path).resolve(strict=True)):
                            continue
                        if entry.is_dir():
                            folders.append(entry.name)
                        elif entry.is_file():
                            files += 1
                    except (OSError, RuntimeError, ValueError):
                        continue  # Unreadable entries and names that are not valid Unicode.
        except OSError:
            raise Refused(404, "not_found") from None
        folders.sort(key=lambda name: (name.casefold(), name))
        parent = path.rpartition("/")[0] if path else None
        return {"path": path, "parent": parent, "folders": folders, "files": files}

    def open(self, identifier, kind):
        """Open one result file without following links. The caller closes it."""
        if not matches(RESULT_ID, identifier):
            raise Refused(404, "not_found")
        folder = self.results / identifier
        try:
            if folder.is_symlink():
                raise Refused(404, "not_found")
            fd = os.open(folder / kind, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            raise Refused(404, "not_found") from None
        stream = os.fdopen(fd, "rb")
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            stream.close()
            raise Refused(404, "not_found")
        return stream

    def has(self, identifier, kind):
        try:
            self.open(identifier, FILES[kind]).close()
        except Refused:
            return False
        return True

    def record(self, identifier):
        try:
            with self.open(identifier, "result.json") as stream:
                record = json.loads(stream.read(MAX_RECORD))
        except (Refused, OSError, ValueError, RecursionError):
            return None
        if not isinstance(record, dict) or record.get("format") != "spine-result-v1":
            return None
        created, label, chosen = (record.get(key) for key in ("created", "label", "chosen"))
        series = series_list(record.get("series"), chosen)
        if (record.get("id") != identifier or not matches(CREATED, created) or series is None
                or not isinstance(label, str) or len(label) > 1024
                or not self.has(identifier, "images")):
            return None
        model = record.get("state") == "complete" and self.has(identifier, "model")
        return dict(id=identifier, created=created, label=label, series=series, chosen=chosen,
                    model=model)

    def list(self):
        try:
            names = [name for name in os.listdir(self.results) if matches(RESULT_ID, name)]
        except OSError:
            names = []
        records = [record for record in map(self.record, names) if record]
        return sorted(records, key=lambda item: (item["created"][:19], item["id"]), reverse=True)


def kill_marked(marker):
    """Kill every process that inherited this environment entry. Linux only.

    The runner gives its tools their own sessions, so a runner that dies early
    would otherwise leave a segmentation running that no group signal reaches.
    """
    for _ in range(20):
        found = False
        for folder in Path("/proc").glob("[0-9]*"):
            try:
                if marker in (folder / "environ").read_bytes().split(b"\0"):
                    os.kill(int(folder.name), signal.SIGKILL)
                    found = True
            except OSError:
                continue  # It ended meanwhile, or belongs to someone else.
        if not found:
            return
        time.sleep(0.05)


class Job:
    """One runner process with its own process group."""

    def __init__(self, command, path, library):
        self.library = library
        self.lock = threading.Lock()
        self.ended = threading.Event()
        self.started = time.monotonic()
        self.finished = None
        self.error = None
        self.completed = self.cancelled = False
        self.view = dict(state="running", path=path, step=None, progress=None, series=[],
                         chosen=None, images=None, result=None, model=False, error=None)
        self.marker = "SPINE_JOB=" + secrets.token_hex(16)
        name, token = self.marker.split("=")
        self.process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", name: token},
        )
        self.alive = True
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        threading.Thread(target=self.supervise, daemon=True).start()

    def snapshot(self):
        with self.lock:
            end = self.finished if self.finished is not None else time.monotonic()
            return {**self.view, "elapsed": round(end - self.started)}

    def read(self):
        stream = self.process.stdout
        while line := stream.readline(MAX_LINE):
            if not line.endswith(b"\n"):
                # Drop the rest of an overlong line, not the events after it.
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_LINE)
                continue
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(event, dict):
                self.apply(event)

    def apply(self, event):
        kind, identifier = event.get("event"), event.get("id")
        update = {}
        if kind == "step" and event.get("step") in STEPS:
            update = dict(step=event["step"], progress=None)
        elif kind == "progress" and number(event.get("value"), 0, 1):
            update = dict(progress=event["value"])
        elif kind == "series":
            chosen = event.get("chosen")
            series = series_list(event.get("items"), chosen)
            if series is not None:
                update = dict(series=series, chosen=chosen)
        elif kind == "images" and self.library.has(identifier, "images"):
            update = dict(images=identifier)
        elif kind == "done" and self.library.has(identifier, "images"):
            model = event.get("model") is True
            if not model or self.library.has(identifier, "model"):
                update = dict(images=identifier, result=identifier, model=model)
        with self.lock:
            if self.completed:
                return
            self.view.update(update)
            if kind == "done" and update:
                self.completed = True
            elif kind == "error":
                code = event.get("code")
                self.error = code if isinstance(code, str) and code in CODES else "failed"

    def signal(self, signum):
        """Call with the lock held. The group ID stays reserved until the runner is reaped."""
        if self.alive:
            try:
                os.killpg(self.process.pid, signum)
            except (ProcessLookupError, PermissionError):
                pass

    def supervise(self):
        # Wait without reaping, so stopping leftover children cannot hit a reused ID.
        os.waitid(os.P_PID, self.process.pid, os.WEXITED | os.WNOWAIT)
        with self.lock:
            self.signal(signal.SIGKILL)
            self.alive = False
        status = self.process.wait()
        kill_marked(self.marker.encode())
        self.reader.join(GRACE)
        if not self.reader.is_alive():
            self.process.stdout.close()
        with self.lock:
            self.finished = time.monotonic()
            self.view["progress"] = None
            if self.completed and status == 0:
                self.view["state"] = "done"
            else:
                self.completed = True  # Ignore anything a detached child still prints.
                self.view.update(result=None, model=False)
                self.view["state"] = "cancelled" if self.cancelled else "failed"
                if not self.cancelled:
                    self.view["error"] = self.error or "failed"
        self.ended.set()

    def cancel(self):
        """Ask politely, then kill the whole group. Return once nothing is left running."""
        with self.lock:
            self.cancelled = True
            self.signal(signal.SIGTERM)
        if not self.ended.wait(GRACE):
            with self.lock:
                self.signal(signal.SIGKILL)
            self.ended.wait(2 * GRACE)


class Service:
    def __init__(self, data, results, weights, runner=RUNNER):
        require(hasattr(os, "waitid") and hasattr(os, "killpg"),
                "Automatic mode needs Linux or a recent macOS.")
        require(data.is_dir(), "Choose an existing data folder.")
        # The same checks as every other export: never inside the application or a Git checkout.
        if os.path.lexists(results):
            require(results.is_dir(), "Choose a results folder.")
            destination(results / "0")
        else:
            destination(results).mkdir(mode=0o700)
        self.data, self.results = data.resolve(strict=True), results.resolve(strict=True)
        self.weights = weights.resolve()
        self.runner = tuple(map(str, runner))
        self.library = Library(self.data, self.results)
        self.lock = threading.Lock()
        self.job = None
        self.closed = False

    def missing(self):
        """Look for the pieces without importing them. PyTorch alone takes seconds to load."""
        def present(name, size):
            path = self.weights / name
            return path.is_file() and path.stat().st_size == size

        result = []
        try:
            if not all(present(*item) for item in WEIGHTS.items()):
                result.append("weights")
        except OSError:
            result.append("weights")
        if not all(find_spec(name) for name in PACKAGES):
            result.append("packages")
        return result

    def current(self):
        with self.lock:
            job = self.job
        return job.snapshot() if job else None

    def start(self, request):
        if not isinstance(request, dict) or not {"path"} <= set(request) <= {"path", "series"}:
            raise Refused(400, "request")
        if "series" in request and not matches(SERIES_ID, request["series"]):
            raise Refused(400, "request")
        path = request["path"]
        source = self.library.folder(path)
        # Without weights the runner still exports the images and then reports what is missing.
        if "packages" in self.missing():
            raise Refused(503, "packages")
        label = path.rpartition("/")[2] or self.data.name
        # Attached values keep a folder name from being read as an option.
        command = [*self.runner, f"--source={source}", f"--results={self.results}",
                   f"--weights={self.weights}", f"--label={label}"]
        if "series" in request:
            command.append(f"--series={request['series']}")
        with self.lock:
            if self.closed or self.job and not self.job.ended.is_set():
                raise Refused(409, "busy")
            try:
                self.job = Job(command, path, self.library)
            except OSError:
                raise Refused(500, "failed") from None
            return self.job.snapshot()

    def cancel(self):
        with self.lock:
            job = self.job
        if job is None:
            raise Refused(404, "not_found")
        if not job.ended.is_set():
            job.cancel()
        return job.snapshot()

    def close(self):
        """Never leave a job behind when the server stops."""
        with self.lock:
            self.closed = True
            job = self.job
        if job and not job.ended.is_set():
            job.cancel()


def automatic(viewer, service):
    """Extend the plain asset handler with the /api routes."""

    class AutomaticViewer(viewer):
        timeout = 60  # Drop stalled connections. Each read or write gets this long.

        def do_GET(self):
            if self.path.startswith("/api/"):
                self.api("GET")
            else:
                super().do_GET()

        def do_POST(self):
            self.api("POST")

        def do_DELETE(self):
            self.api("DELETE")

        def api(self, method):
            try:
                self.authorize()
                self.route(method, *self.path.partition("?")[::2])
            except Refused as error:
                self.send_json({"error": error.code}, error.status)
            except (ConnectionError, TimeoutError):
                self.close_connection = True

        def authorize(self):
            """Accept only this page. Other sites cannot set the header without a CORS grant."""
            if not self.own_host():
                raise Refused(404, "not_found")
            origin = f"http://{self.headers['Host']}"
            site = self.headers.get_all("Sec-Fetch-Site", ["same-origin"])
            if (self.headers.get_all("X-Spine") != ["1"]
                    or self.headers.get_all("Origin", [origin]) != [origin]
                    or site not in (["same-origin"], ["none"])):
                raise Refused(403, "forbidden")

        def route(self, method, path, query):
            if query and path != "/api/folders":
                raise Refused(400, "request")
            result = re.fullmatch(r"/api/results/([^/]+)/(images|model)", path)
            if result:
                self.allow(method, "GET")
                self.send_result(*result.groups())
            elif path == "/api/status":
                self.allow(method, "GET")
                missing = service.missing()
                self.send_json({"enabled": True, "ready": not missing, "missing": missing,
                                "job": service.current()})
            elif path == "/api/folders":
                self.allow(method, "GET")
                self.send_json(service.library.browse(self.folder_query(query)))
            elif path == "/api/jobs":
                self.allow(method, "POST")
                self.send_json({"job": service.start(self.body())}, 202)
            elif path == "/api/job":
                self.allow(method, "GET", "DELETE")
                job = service.current() if method == "GET" else service.cancel()
                self.send_json({"job": job})
            elif path == "/api/results":
                self.allow(method, "GET")
                self.send_json({"results": service.library.list()})
            else:
                raise Refused(404, "not_found")

        def allow(self, method, *allowed):
            if method not in allowed:
                raise Refused(405, "method")

        def folder_query(self, query):
            try:
                fields = parse_qs(query, keep_blank_values=True, strict_parsing=bool(query),
                                  errors="strict", max_num_fields=1)
            except ValueError:
                raise Refused(400, "request") from None
            if not set(fields) <= {"path"}:
                raise Refused(400, "request")
            return fields.get("path", [""])[0]

        def body(self):
            if self.headers.get_content_type() != "application/json":
                raise Refused(415, "type")
            length = self.headers.get_all("Content-Length", [])
            if ("Transfer-Encoding" in self.headers or len(length) != 1
                    or not re.fullmatch(r"[0-9]{1,12}", length[0])):
                raise Refused(400, "request")
            if int(length[0]) > MAX_BODY:
                raise Refused(413, "too_large")
            data = self.rfile.read(int(length[0]))
            try:
                return json.loads(data.decode("utf-8"))
            except (ValueError, RecursionError):
                raise Refused(400, "request") from None

        def send_result(self, identifier, kind):
            with service.library.open(identifier, FILES[kind]) as stream:
                self.start_response("application/json", os.fstat(stream.fileno()).st_size)
                shutil.copyfileobj(stream, self.wfile, 1024 * 1024)

    return AutomaticViewer

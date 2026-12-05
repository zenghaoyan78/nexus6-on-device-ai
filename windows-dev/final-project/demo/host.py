"""Local Nexus 6 demo host. Run with --replay for a phone-free rehearsal."""
import argparse
import base64
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
from statistics import median
import subprocess
import threading
import time
import uuid
import webbrowser

from model_draft import completion_url, generate_model_draft

PACKAGE = "edu.rutgers.ondevice.probe"
REMOTE = "files/demo"
UI = Path(__file__).with_name("index.html")
KINDS = ("listening", "closed", "cancelled", "transcript", "error")


def valid_id(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def clean_event(value):
    if not isinstance(value, dict):
        raise ValueError("event must be an object")
    event = {key: value.get(key) for key in ("event_id", "utterance_id", "kind", "at_ms")}
    if not valid_id(event["event_id"]) or not valid_id(event["utterance_id"]):
        raise ValueError("invalid event or utterance ID")
    if event["kind"] not in KINDS or type(event["at_ms"]) is not int or not 0 <= event["at_ms"] < 2**63:
        raise ValueError("invalid kind or event timestamp")
    if event["kind"] == "transcript":
        text = value.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("committed transcript must contain 1-4000 characters")
        event["text"] = text.strip()
    return event


class Store:
    def __init__(self, path, mode):
        self.mode = mode
        self.connection = "replaying" if mode == "replay" else "disconnected"
        self.detail = ""
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY, utterance_id TEXT, kind TEXT, at_ms INTEGER, text TEXT)""")
            self.db.execute("""CREATE TABLE IF NOT EXISTS cards (
                utterance_id TEXT PRIMARY KEY, type TEXT, title TEXT, body TEXT, status TEXT, source TEXT)""")
            if "source" not in {r[1] for r in self.db.execute("PRAGMA table_info(cards)")}:
                self.db.execute("ALTER TABLE cards ADD COLUMN source TEXT DEFAULT 'template'")
            self.db.execute("CREATE INDEX IF NOT EXISTS by_turn ON events(utterance_id, kind)")
            self.db.execute("CREATE TABLE IF NOT EXISTS ignored_events (event_id TEXT PRIMARY KEY)")
            self.db.execute("""CREATE TABLE IF NOT EXISTS notification_timings (
                utterance_id TEXT PRIMARY KEY, delay_ms INTEGER NOT NULL)""")

    def status(self, connection, detail=""):
        with self.lock:
            self.connection, self.detail = connection, detail

    def known(self):
        with self.lock:
            return {r[0] for r in self.db.execute("SELECT event_id FROM events UNION ALL SELECT event_id FROM ignored_events")}

    def ignore(self, eid):
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO ignored_events VALUES (?)", (eid,))

    def ingest(self, values):
        events = sorted(map(clean_event, values), key=lambda e: (e["at_ms"], KINDS.index(e["kind"])))
        with self.lock, self.db:
            for event in events:
                uid, kind = event["utterance_id"], event["kind"]
                eid = event["event_id"]
                if self.db.execute("SELECT 1 FROM events WHERE event_id=? UNION ALL "
                                   "SELECT 1 FROM ignored_events WHERE event_id=?", (eid, eid)).fetchone():
                    continue
                terminal = self.db.execute("""SELECT kind,at_ms FROM events WHERE utterance_id=?
                                           AND kind IN ('transcript','cancelled','error')""", (uid,)).fetchone()
                if terminal and (kind in ("transcript", "cancelled", "error") or event["at_ms"] >= terminal["at_ms"]):
                    # First committed outcome wins. Keep only the opaque ID to avoid refetching
                    # stale content and continue processing unrelated turns from the same batch.
                    self.db.execute("INSERT OR IGNORE INTO ignored_events VALUES (?)", (eid,))
                    continue
                self.db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                                (event["event_id"], uid, kind, event["at_ms"], event.get("text")))

    def unwritten(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("""SELECT events.utterance_id,text FROM events
                LEFT JOIN cards ON events.utterance_id=cards.utterance_id
                WHERE kind='transcript' AND cards.utterance_id IS NULL ORDER BY events.rowid""")]

    def save_card(self, card, source, status="pending"):
        with self.lock, self.db:
            self.db.execute("""INSERT OR REPLACE INTO cards
                (utterance_id,type,title,body,source,status) VALUES (?,?,?,?,?,?)""",
                (card["utterance_id"], card["type"], card["title"], card["body"], source, status))

    def accept_receipt(self, receipt):
        """Atomically store the phone's authoritative draft and optional device-clock timing."""
        with self.lock, self.db:
            uid = receipt["utterance_id"]
            previous = self.db.execute("SELECT type,title,body FROM cards WHERE utterance_id=?", (uid,)).fetchone()
            data = (receipt["type"], receipt["title"], receipt["body"])
            if previous is not None and tuple(previous) == data:
                self.db.execute("UPDATE cards SET status='delivered' WHERE utterance_id=?", (uid,))
            else:
                self.db.execute("""INSERT OR REPLACE INTO cards
                    (utterance_id,type,title,body,source,status) VALUES (?,?,?,?,'phone','delivered')""",
                    (uid, *data))
            measured = receipt.get("capture_to_notification_ms")
            if self.mode in ("usb", "usb-diagnostic") and type(measured) is int and 0 <= measured < 2**63:
                self.db.execute("INSERT OR IGNORE INTO notification_timings VALUES (?,?)", (uid, measured))

    def pending(self):
        with self.lock:
            return [dict(row) for row in self.db.execute(
                "SELECT utterance_id,type,title,body FROM cards WHERE status='pending' ORDER BY rowid")]

    def acknowledge(self, uid):
        with self.lock, self.db:
            status = "simulated" if self.mode == "replay" else "delivered"
            self.db.execute("UPDATE cards SET status=? WHERE utterance_id=?", (status, uid))

    def snapshot(self):
        with self.lock:
            events = [dict(row) for row in self.db.execute("SELECT * FROM events ORDER BY at_ms,rowid")]
            for event in events:
                if event["text"] is None:
                    del event["text"]
            timings = [row[0] for row in self.db.execute("SELECT delay_ms FROM notification_timings ORDER BY delay_ms")]
            count = len(timings)
            latency = dict(count=count, median_ms=median(timings) if count else None,
                           p95_ms=timings[(95 * count - 1) // 100] if count else None)
            return dict(mode=self.mode, connection=self.connection, detail=self.detail, events=events, latency=latency,
                        cards=[dict(r) for r in self.db.execute("SELECT * FROM cards ORDER BY rowid")])


class Adb:
    def __init__(self, executable="adb", serial=None, diagnostic=False):
        self.executable = executable
        self.target = ["-s", serial] if serial else ["-d"]
        self.diagnostic = diagnostic
        self.package = PACKAGE + ".diagnostic" if diagnostic else PACKAGE

    def pinned(self):
        serial = self.command("get-serialno").strip().decode("ascii")
        if not serial or serial == "unknown":
            raise ConnectionError("USB serial unavailable")
        return Adb(self.executable, serial, self.diagnostic)

    def command(self, *args, missing_ok=False):
        result = subprocess.run([self.executable, *self.target, *args], capture_output=True, timeout=12)
        if result.returncode:
            message = (result.stderr + result.stdout).decode("utf-8", "replace")
            if missing_ok and "No such file or directory" in message:
                return None
            # An adb error can include shell arguments or app text. Keep details local and minimal.
            for reason in ("no devices", "unauthorized", "offline", "more than one", "unknown package", "not debuggable"):
                if reason in message.lower():
                    raise ConnectionError(reason)
            raise ConnectionError("ADB or application command failed")
        return result.stdout

    def read_events(self, known, ignore=None):
        names = self.command("shell", "run-as", self.package, "ls", "-1", REMOTE + "/events", missing_ok=True)
        events = []
        for name in (names or b"").decode("ascii", "replace").splitlines():
            if not name.endswith(".json") or not valid_id(name[:-5]) or name[:-5] in known:
                continue
            data = self.command("shell", "run-as", self.package, "cat", REMOTE + "/events/" + name)
            try:
                event = clean_event(json.loads(data))
                if event["event_id"] != name[:-5]:
                    raise ValueError("phone event filename and ID differ")
                if event["kind"] == "transcript" and event["event_id"] != event["utterance_id"]:
                    raise ValueError("invalid commit ID")
            except (ValueError, RecursionError):
                if ignore is None:
                    raise
                ignore(name[:-5])
                continue
            events.append(event)
        return events

    def receipt(self, uid):
        path = REMOTE + "/results/" + uid + ".json"
        output = self.command("shell", "run-as", self.package, "cat", path, missing_ok=True)
        if output is None:
            return None
        result = json.loads(output)
        if (not isinstance(result, dict) or result.get("utterance_id") != uid
                or result.get("type") not in ("email", "calendar", "note")):
            raise ValueError("invalid device draft receipt")
        for field, limit in (("title", 256), ("body", 8192)):
            val = result.get(field)
            if not isinstance(val, str) or not val.strip() or len(val.encode("utf-16-le")) > 2*limit:
                raise ValueError("invalid device draft field")
        receipt = {k: result[k] for k in ("utterance_id", "type", "title", "body")}
        if "capture_to_notification_ms" in result:
            receipt["capture_to_notification_ms"] = result["capture_to_notification_ms"]
        return receipt

    def deliver(self, card):
        existing = self.receipt(card["utterance_id"])
        if existing is not None:
            return existing
        # The cable may have been moved since a previous session. Prove this phone
        # owns the committed turn before sending any draft contents to it.
        uid = card["utterance_id"]
        source = self.command("shell", "run-as", self.package, "cat", REMOTE + "/events/" + uid + ".json",
                              missing_ok=True)
        if source is None:
            return None
        event = clean_event(json.loads(source))
        if event["event_id"] != uid or event["utterance_id"] != uid or event["kind"] != "transcript":
            return None
        encoded = base64.b64encode(json.dumps(card, ensure_ascii=False).encode("utf-8")).decode("ascii")
        receiver = PACKAGE + ".DemoResultReceiver" if self.diagnostic else ".DemoResultReceiver"
        self.command("shell", "am", "broadcast", "-n", self.package + "/" + receiver, "--es", "payload", encoded)
        return self.receipt(card["utterance_id"])


def prepare(store, generate, adb=None):
    for item in store.unwritten():
        uid = item["utterance_id"]
        existing = adb.receipt(uid) if adb else None
        if existing is not None:
            store.accept_receipt(existing)
            continue
        card, info = generate(uid, item["text"])
        source = info["source"]
        if source == "template" and info.get("reason") != "not_configured":
            source = "template_fallback"
        store.save_card(card, source)


def return_drafts(store, adb, generate):
    if not store.pending() and not store.unwritten():
        return
    adb = adb.pinned()
    prepare(store, generate, adb)
    for card in store.pending():
        received = adb.deliver(card)
        if received is not None:
            store.accept_receipt(received)


def poll(store, adb, stop, generate):
    def drafts_loop():
        while not stop.is_set():
            try:
                return_drafts(store, adb, generate)
            except (OSError, subprocess.TimeoutExpired, ValueError, sqlite3.Error):
                # Writes stay pending across disconnections. The main poll reports link state.
                store.delivery_detail = "Waiting to verify the phone receipt"
            else:
                store.delivery_detail = ""
            stop.wait(0.65)

    store.delivery_detail = ""
    writer = threading.Thread(target=drafts_loop, daemon=True)
    writer.start()
    try:
        while not stop.is_set():
            try:
                store.ingest(adb.read_events(store.known(), store.ignore))
                store.status("connected", store.delivery_detail)
            except (FileNotFoundError, ConnectionError, subprocess.TimeoutExpired) as exc:
                detail = str(exc) if isinstance(exc, ConnectionError) else "ADB unavailable or timed out"
                store.status("disconnected", detail)
            except (ValueError, OSError, sqlite3.Error):
                store.status("error", "Invalid device record or local storage failure")
            stop.wait(0.4)
    finally:
        writer.join()


def replay(store, stop, generate=generate_model_draft, interval=1.2):
    store.status("replaying", "Scripted desktop rehearsal")
    start = int(time.time() * 1000)
    for phrase in ("Email Alex that I will be ten minutes late.", None, "Remind me to call Alex tomorrow at four."):
        uid = str(uuid.uuid4())
        steps = ["listening", "cancelled"] if phrase is None else ["listening", "closed", "transcript"]
        for kind in steps:
            if stop.wait(interval):
                return
            event = dict(kind=kind, event_id=str(uuid.uuid4()), utterance_id=uid, at_ms=start)
            if kind == "transcript":
                event.update(event_id=uid, text=phrase)
            store.ingest([event])
            if kind == "transcript":
                prepare(store, generate)
                store.acknowledge(uid)
            start += int(interval * 1000)
    store.status("complete", "Scripted desktop rehearsal completed")


class Dashboard(BaseHTTPRequestHandler):
    def do_GET(self):
        allowed = {f"{name}:{self.server.server_port}" for name in ("127.0.0.1", "localhost")}
        if self.headers.get("Host") not in allowed:
            self.send_error(403)
            return
        path = self.path.partition("?")[0]
        if path == "/api/state":
            body = json.dumps(self.server.store.snapshot(), ensure_ascii=False).encode("utf-8")
            content_type = "application/json"
        elif path == "/":
            body = UI.read_bytes()
            content_type = "text/html"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="open the dashboard in your default browser")
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".nexus6-demo")
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--diagnostic", action="store_true", help="read the separate diagnostic app and database")
    parser.add_argument("--model-endpoint", help="explicit OpenAI-compatible HTTP API (default: no model calls)")
    parser.add_argument("--model", help="model identifier at the configured endpoint")
    parser.add_argument("--allow-remote-model", action="store_true", help="allow committed text to the specified HTTPS endpoint")
    args = parser.parse_args()
    if bool(args.model_endpoint) != bool(args.model):
        parser.error("--model and --model-endpoint must be specified together")
    if args.model_endpoint:
        try:
            completion_url(args.model_endpoint, args.allow_remote_model)
        except ValueError as exc:
            parser.error(str(exc))

    def generate(uid, text):
        return generate_model_draft(uid, text, endpoint=args.model_endpoint, model=args.model,
                                    allow_remote=args.allow_remote_model, api_key=os.getenv("NEXUS_DEMO_API_KEY"))

    if not UI.is_file():
        parser.exit(2, "Missing index.html alongside host.py. Extract the entire demo folder.\n")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Dashboard) as server:
        if args.replay:
            store = Store(":memory:", "replay")
        else:
            args.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            database = "diagnostic.sqlite3" if args.diagnostic else "demo.sqlite3"
            store = Store(args.state_dir / database, "usb-diagnostic" if args.diagnostic else "usb")
        server.store = store
        stop = threading.Event()
        target, params = (replay, (store, stop, generate)) if args.replay else (
            poll, (store, Adb(args.adb, diagnostic=args.diagnostic), stop, generate))
        worker = threading.Thread(target=target, args=params, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"{store.mode} dashboard: {url}", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join(timeout=15)
            if not worker.is_alive():
                store.db.close()


if __name__ == "__main__":
    main()

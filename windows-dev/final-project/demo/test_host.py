import base64
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid

from host import Adb, KINDS, PACKAGE, REMOTE, Store, generate_model_draft, replay, return_drafts


def event(uid, kind, **fields):
    eid = uid if kind == "transcript" else str(uuid.uuid4())
    return dict(event_id=eid, utterance_id=uid, kind=kind, at_ms=1000+KINDS.index(kind), **fields)


class Mailbox(Adb):
    """Fake just the ADB process boundary. Validate real mailbox commands and their payload."""
    def __init__(self, diagnostic=False):
        super().__init__(diagnostic=diagnostic)
        self.files = {}
        self.broadcasts = 0
        self.lose_first_ack = False

    def pinned(self):
        return self

    def put(self, *events):
        for e in events:
            self.files[f"{REMOTE}/events/{e['event_id']}.json"] = json.dumps(e).encode()

    def command(self, *args, missing_ok=False):
        package = PACKAGE + ".diagnostic" if self.diagnostic else PACKAGE
        if args == ("shell", "run-as", package, "ls", "-1", REMOTE + "/events"):
            names = [path.rsplit("/", 1)[1] for path in self.files if "/events/" in path]
            return ("\n".join(reversed(names)) + "\n.tmp").encode()
        if args[:4] in (("exec-out", "run-as", package, "cat"), ("shell", "run-as", package, "cat")):
            if args[4] in self.files:
                return self.files[args[4]]
            if missing_ok:
                return None
        receiver = PACKAGE + ".DemoResultReceiver" if self.diagnostic else ".DemoResultReceiver"
        if args[:7] == ("shell", "am", "broadcast", "-n", package + "/" + receiver, "--es", "payload"):
            self.broadcasts += 1
            card = json.loads(base64.b64decode(args[7], validate=True))
            result = f"{REMOTE}/results/{card['utterance_id']}.json"
            self.files.setdefault(result, json.dumps(card).encode())
            if self.lose_first_ack:
                self.lose_first_ack = False
                raise ConnectionError("USB disconnected after broadcast")
            return b"Broadcast completed"
        raise AssertionError(args)


class BridgeTest(unittest.TestCase):
    def test_diagnostic_variant_uses_its_own_mailbox_and_receiver(self):
        uid = str(uuid.uuid4())
        phone = Mailbox(diagnostic=True)
        phone.put(event(uid, "listening"), event(uid, "closed"), event(uid, "transcript", text="Email Alex."))
        store = Store(":memory:", "usb-diagnostic")
        self.addCleanup(store.db.close)
        store.ingest(phone.read_events(store.known()))
        return_drafts(store, phone, generate_model_draft)
        self.assertEqual(phone.broadcasts, 1)
        snapshot = store.snapshot()
        self.assertEqual(snapshot["mode"], "usb-diagnostic")
        self.assertEqual(snapshot["cards"][0]["status"], "delivered")

    def test_usb_ingest_return_disconnect_retry_and_restart(self):
        uid, cancel_id = str(uuid.uuid4()), str(uuid.uuid4())
        phone = Mailbox()
        phone.put(event(uid, "listening"), event(uid, "closed"),
                  event(uid, "transcript", text="Email Alex that I will be late."),
                  event(cancel_id, "listening"), event(cancel_id, "cancelled", text="ignored stale field"))
        with tempfile.TemporaryDirectory() as folder, ExitStack() as connections:
            path = Path(folder) / "demo.db"
            first = Store(path, "usb")
            connections.callback(first.db.close)
            first.ingest(phone.read_events(first.known()))
            self.assertEqual(len(first.known()), 5)
            phone.lose_first_ack = True
            with self.assertRaises(ConnectionError):
                return_drafts(first, phone, generate_model_draft)
            self.assertEqual(len(first.pending()), 1)
            connections.close()

            again = Store(path, "usb")
            connections.callback(again.db.close)
            again.ingest(phone.read_events(again.known()))
            return_drafts(again, phone, generate_model_draft)
            snapshot = again.snapshot()
            self.assertEqual([c["type"] for c in snapshot["cards"]], ["email"])
            self.assertEqual(snapshot["cards"][0]["status"], "delivered")
            self.assertEqual(snapshot["cards"][0]["source"], "template")
            self.assertNotIn("ignored stale field", json.dumps(snapshot))
            self.assertEqual(phone.broadcasts, 1)

    def test_existing_phone_draft_on_new_computer_is_authoritative(self):
        uid = str(uuid.uuid4())
        card = dict(utterance_id=uid, type="calendar", title="Phone draft", body="Tomorrow at four")
        phone = Mailbox()
        phone.files[f"{REMOTE}/results/{uid}.json"] = json.dumps(card).encode()
        phone.put(event(uid,"transcript",text="remind me tomorrow"))
        store = Store(":memory:", "usb")
        self.addCleanup(store.db.close)
        store.ingest(phone.read_events(store.known()))
        return_drafts(store, phone, lambda *args: self.fail("existing phone card regenerated"))
        self.assertEqual(store.snapshot()["cards"], [dict(**card, status="delivered", source="phone")])
        self.assertEqual(phone.broadcasts, 0)

    def test_measured_latency_deduplicates_and_survives_restart(self):
        phone = Mailbox()
        with tempfile.TemporaryDirectory() as folder, ExitStack() as connections:
            path = Path(folder) / "demo.db"
            store = Store(path, "usb")
            connections.callback(store.db.close)
            # Exercise first import of already-delivered phone receipts, including old ones.
            first_uid = None
            for delay in [*range(1, 21), -1, None, True, "100", 2**63]:
                uid = str(uuid.uuid4())
                if first_uid is None:
                    first_uid = uid
                phone.put(event(uid, "transcript", text="test note"))
                card = dict(utterance_id=uid, type="note", title="Note", body="test note")
                if delay is not None:
                    card["capture_to_notification_ms"] = delay
                phone.files[f"{REMOTE}/results/{uid}.json"] = json.dumps(card).encode()
            store.ingest(phone.read_events(store.known()))
            return_drafts(store, phone, generate_model_draft)
            store.accept_receipt(phone.receipt(first_uid))
            self.assertEqual(len(store.snapshot()["cards"]), 25)
            connections.close()
            reopened = Store(path, "usb")
            connections.callback(reopened.db.close)
            self.assertEqual(reopened.snapshot()["latency"], {"count": 20, "median_ms": 10.5, "p95_ms": 19})

    def test_cancelled_transcript_rejected(self):
        uid = str(uuid.uuid4())
        store = Store(":memory:", "usb")
        self.addCleanup(store.db.close)
        store.ingest([event(uid, "cancelled")])
        next_uid = str(uuid.uuid4())
        forbidden = event(uid, "transcript", text="unwanted")
        allowed = event(next_uid, "transcript", text="Remember this")
        store.ingest([forbidden, allowed])
        store.ingest([forbidden, allowed])
        phone = Mailbox()
        phone.put(allowed)
        return_drafts(store, phone, generate_model_draft)
        self.assertEqual([c["utterance_id"] for c in store.snapshot()["cards"]], [next_uid])
        self.assertIn(forbidden["event_id"], store.known())
        self.assertNotIn("unwanted", json.dumps(store.snapshot()))
        self.assertNotIn("unwanted", "\n".join(store.db.iterdump()))

    def test_multi_turn_backlog_wrong_device_and_bad_file(self):
        uids = [str(uuid.uuid4()), str(uuid.uuid4())]
        phone = Mailbox()
        phone.put(*(event(uid, "transcript", text="Email Alex that I will be late.") for uid in uids))
        broken_id = str(uuid.uuid4())
        phone.files[f"{REMOTE}/events/{broken_id}.json"] = b"invalid row"
        store = Store(":memory:", "usb")
        self.addCleanup(store.db.close)
        store.ingest(phone.read_events(store.known(), store.ignore))
        self.assertIn(broken_id, store.known())
        wrong = Mailbox()
        return_drafts(store, wrong, generate_model_draft)
        self.assertEqual(wrong.broadcasts, 0)
        self.assertEqual(len(store.pending()), 2)
        return_drafts(store, phone, generate_model_draft)
        self.assertEqual(phone.broadcasts, 2)
        self.assertEqual(store.pending(), [])

    def test_replay_has_separate_status_and_simulated_receipts(self):
        store = Store(":memory:", "replay")
        self.addCleanup(store.db.close)
        replay(store, threading.Event(), interval=.001)
        snapshot = store.snapshot()
        self.assertEqual(snapshot["connection"], "complete")
        self.assertEqual([(c["type"], c["status"]) for c in snapshot["cards"]],
                         [("email", "simulated"), ("calendar", "simulated")])
        self.assertEqual(len(snapshot["events"]), 8)
        self.assertEqual(snapshot["latency"], {"count": 0, "median_ms": None, "p95_ms": None})


if __name__ == "__main__":
    unittest.main()

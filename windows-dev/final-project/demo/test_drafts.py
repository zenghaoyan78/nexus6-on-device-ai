import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from drafts import generate_draft
from model_draft import completion_url, generate_model_draft


class TestDrafts(unittest.TestCase):
    def test_clear_spoken_drafts(self):
        email = generate_draft("u1", "Email Alex that I will be ten minutes late")
        self.assertEqual((email["title"], email["body"]), ("Email to Alex", "I will be ten minutes late"))
        call = generate_draft("u2", "Remind me to call Alex tomorrow at four")
        self.assertEqual((call["title"], call["body"]), ("Call Alex", "Call Alex tomorrow at four"))
        for text in ("Email Alex or Sam that I might be late",
                     "Email Alex that I will arrive soon and then remind me to call Sam",
                     "Remind me to call Alex or Morgan tomorrow"):
            self.assertEqual(generate_draft("u3", text)["body"], text)

    def test_template(self):
        for text, kind in [
            ("Email Alex the lab notes", "email"),
            ("Remind me to email Alex tomorrow", "calendar"),
            ("Set up a meeting next week", "calendar"),
            ("What if we try a shorter sensor window?", "note"),
        ]:
            draft, info = generate_model_draft("u", text)
            self.assertEqual(draft, generate_draft("u", text))
            self.assertEqual((draft["type"], draft["body"], info["source"]), (kind, text, "template"))

    def test_egress_policy(self):
        for url in ("http://example.net/v1", "https://example.net/v1", "http://127.0.0.1@x/v1",
                    "http://localhost/v1?token=test"):
            with self.assertRaises(ValueError):
                completion_url(url)
        self.assertEqual(completion_url("http://[::1]:1234/v1"), "http://[::1]:1234/v1/chat/completions")
        self.assertEqual(completion_url("https://example.net", True), "https://example.net/v1/chat/completions")
        with self.assertRaises(ValueError):
            completion_url("http://example.net", True)

    def test_local_protocol_and_fallback(self):
        class Fixture(BaseHTTPRequestHandler):
            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.server.seen = self.path, req
                if req["model"] == "redirect":
                    self.send_response(307)
                    self.send_header("Location", "http://example.net")
                    self.end_headers()
                    return
                answer = {"type": "calendar", "title": "Lab meeting", "body": "Meet Alex at noon."}
                if req["model"] == "malformed":
                    del answer["body"]
                if req["model"] == "oversize":
                    answer["title"] = "🕛" * 129
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        endpoint = f"http://127.0.0.1:{server.server_port}/v1"
        text = "Meet Alex at noon."
        draft, info = generate_model_draft("abc", text, endpoint=endpoint, model="fixture")
        self.assertEqual(info, {"source": "model", "model": "fixture"})
        self.assertEqual((draft["utterance_id"], draft["type"]), ("abc", "calendar"))
        path, payload = server.seen
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(payload["messages"][-1], {"role": "user", "content": text})
        for model, reason in (("malformed", "invalid_response"), ("oversize", "invalid_response"),
                              ("redirect", "http_error")):
            draft, info = generate_model_draft("abc", text, endpoint=endpoint, model=model)
            self.assertEqual((draft["body"], info["reason"]), (text, reason))


if __name__ == "__main__":
    unittest.main()

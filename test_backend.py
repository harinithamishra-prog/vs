import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from pathlib import Path

import backend


class BackendAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), backend.APIHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = "http://127.0.0.1:%s" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.previous_database = backend.DATABASE
        backend.DATABASE = Path(self.temp_dir.name) / "test.sqlite3"
        backend.initialize_database()

    def tearDown(self):
        backend.DATABASE = self.previous_database
        self.temp_dir.cleanup()

    def post_json(self, path, payload):
        request = Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request) as response:
            return response.status, json.loads(response.read())

    def test_match_and_verify_keep_private_clue_out_of_match_data(self):
        _, lost_result = self.post_json("/api/items", {
            "reportType": "lost",
            "title": "Navy Sony headphones",
            "location": "Central Library",
            "occurredAt": "2026-12-10T10:15",
            "description": "Black over-ear headphones",
            "privateClue": "tiny blue star sticker",
        })
        _, found_result = self.post_json("/api/items", {
            "reportType": "found",
            "title": "Sony headphones",
            "location": "Central Library",
            "occurredAt": "2026-12-10T11:00",
            "description": "Found near the reading room",
        })

        with urlopen(self.base_url + "/api/matches") as response:
            matches = json.loads(response.read())["matches"]
        self.assertEqual(len(matches), 1)
        self.assertNotIn("privateClue", json.dumps(matches))

        path = "/api/matches/%s/verify" % lost_result["item"]["id"]
        body = {"foundId": found_result["item"]["id"], "answer": "tiny blue star sticker"}
        _, result = self.post_json(path, body)
        self.assertTrue(result["verified"])
        self.assertEqual(result["pickupLocation"], "Central Library")
        self.assertRegex(result["pin"], r"^\d{3}-\d{3}$")

    def test_wrong_answer_does_not_reveal_pickup_details(self):
        _, lost_result = self.post_json("/api/items", {
            "reportType": "lost",
            "title": "Red wallet",
            "location": "Gym",
            "occurredAt": "2026-12-10T10:15",
            "privateClue": "a photo inside",
        })
        _, found_result = self.post_json("/api/items", {
            "reportType": "found",
            "title": "Red wallet",
            "location": "Gym",
            "occurredAt": "2026-12-10T11:00",
        })

        _, result = self.post_json(
            "/api/matches/%s/verify" % lost_result["item"]["id"],
            {"foundId": found_result["item"]["id"], "answer": "wrong"},
        )
        self.assertFalse(result["verified"])
        self.assertNotIn("pickupLocation", result)
        self.assertNotIn("pin", result)

    def test_lost_report_requires_private_clue(self):
        request = Request(
            self.base_url + "/api/items",
            data=json.dumps({
                "reportType": "lost",
                "title": "Umbrella",
                "location": "Cafe",
                "occurredAt": "2026-12-10T10:15",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as error:
            urlopen(request)
        self.assertEqual(error.exception.code, 400)
        self.assertIn("private ownership clue", error.exception.read().decode("utf-8"))
        error.exception.close()

    def test_static_server_does_not_expose_backend_source(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(self.base_url + "/backend.py")
        self.assertEqual(error.exception.code, 404)
        error.exception.close()


if __name__ == "__main__":
    unittest.main()

import base64
import binascii
import json
import mimetypes
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse


ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "reclaimai.sqlite3"
MAX_REQUEST_SIZE = 5 * 1024 * 1024
MAX_IMAGE_SIZE = 3 * 1024 * 1024
STOP_WORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "is", "it",
    "my", "of", "on", "or", "the", "to", "with",
}


@contextmanager
def database():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database():
    with database() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                report_type TEXT NOT NULL CHECK (report_type IN ('lost', 'found')),
                title TEXT NOT NULL,
                location TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                private_clue TEXT NOT NULL DEFAULT '',
                image_data TEXT,
                handover_pin TEXT,
                created_at TEXT NOT NULL
            );
            """
        )


def words(value):
    return {
        word for word in re.findall(r"[a-z0-9]+", value.casefold())
        if word not in STOP_WORDS and len(word) > 1
    }


def match_score(lost, found):
    lost_words = words(lost["title"])
    found_words = words(found["title"])
    union = lost_words | found_words
    title_score = len(lost_words & found_words) / len(union) if union else 0

    lost_location = words(lost["location"])
    found_location = words(found["location"])
    location_union = lost_location | found_location
    location_score = (
        len(lost_location & found_location) / len(location_union)
        if location_union else 0
    )

    try:
        lost_time = datetime.fromisoformat(lost["occurred_at"])
        found_time = datetime.fromisoformat(found["occurred_at"])
        hours_apart = abs((lost_time - found_time).total_seconds()) / 3600
        time_score = max(0, 1 - hours_apart / 72)
    except (TypeError, ValueError):
        time_score = 0

    return round(100 * (0.75 * title_score + 0.15 * location_score + 0.10 * time_score))


def public_item(row):
    return {
        "id": row["id"],
        "reportType": row["report_type"],
        "title": row["title"],
        "location": row["location"],
        "occurredAt": row["occurred_at"],
        "description": row["description"],
        "hasImage": bool(row["image_data"]),
    }


class APIHandler(BaseHTTPRequestHandler):
    server_version = "ReclaimAI/1.0"

    def send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Invalid Content-Length.")
        if length <= 0 or length > MAX_REQUEST_SIZE:
            raise ValueError("Request body must be between 1 byte and 5 MB.")
        try:
            return json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Request body must be valid JSON.")

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/matches":
            self.get_matches()
            return
        if path == "/api/stats":
            with database() as connection:
                total = connection.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            self.send_json(200, {"reports": total})
            return
        self.serve_static(path)

    def get_matches(self):
        with database() as connection:
            items = connection.execute(
                "SELECT * FROM items ORDER BY created_at DESC"
            ).fetchall()

        lost_items = [item for item in items if item["report_type"] == "lost"]
        found_items = [item for item in items if item["report_type"] == "found"]
        matches = []
        for lost in lost_items:
            for found in found_items:
                score = match_score(lost, found)
                if score >= 20:
                    matches.append({
                        "id": lost["id"],
                        "lost": public_item(lost),
                        "found": public_item(found),
                        "score": score,
                    })
        matches.sort(key=lambda match: match["score"], reverse=True)
        self.send_json(200, {"matches": matches[:20]})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            data = self.read_json()
            if path == "/api/items":
                self.create_item(data)
            elif path.startswith("/api/matches/") and path.endswith("/verify"):
                lost_id = unquote(path[len("/api/matches/"):-len("/verify")].strip("/"))
                self.verify_item(lost_id, data)
            else:
                self.send_json(404, {"error": "Endpoint not found."})
        except ValueError as error:
            self.send_json(400, {"error": str(error)})

    def create_item(self, data):
        if not isinstance(data, dict):
            raise ValueError("A JSON object is required.")

        report_type = data.get("reportType")
        title = data.get("title")
        location = data.get("location")
        occurred_at = data.get("occurredAt")
        description = data.get("description", "")
        private_clue = data.get("privateClue", "")

        if report_type not in ("lost", "found"):
            raise ValueError("Report type must be lost or found.")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
            raise ValueError("Item name is required and must be 120 characters or fewer.")
        if not isinstance(location, str) or not location.strip() or len(location.strip()) > 160:
            raise ValueError("Location is required and must be 160 characters or fewer.")
        if not isinstance(occurred_at, str):
            raise ValueError("A valid date and time is required.")
        try:
            datetime.fromisoformat(occurred_at)
        except ValueError:
            raise ValueError("A valid date and time is required.")
        if not isinstance(description, str) or len(description) > 1000:
            raise ValueError("Description must be 1,000 characters or fewer.")
        if not isinstance(private_clue, str) or len(private_clue) > 500:
            raise ValueError("Private clue must be 500 characters or fewer.")
        if report_type == "lost" and not private_clue.strip():
            raise ValueError("A private ownership clue is required for lost-item reports.")

        image_data = data.get("imageData")
        if image_data:
            if not isinstance(image_data, str):
                raise ValueError("Image must be a supported image file.")
            image_match = re.fullmatch(
                r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/]+={0,2})",
                image_data,
            )
            if not image_match:
                raise ValueError("Only JPEG, PNG, and WEBP images are supported.")
            try:
                decoded_image = base64.b64decode(image_match.group(2), validate=True)
            except binascii.Error:
                raise ValueError("Image data is invalid.")
            if not decoded_image or len(decoded_image) > MAX_IMAGE_SIZE:
                raise ValueError("Image must be no larger than 3 MB.")

        item_id = secrets.token_hex(8)
        created_at = datetime.now(timezone.utc).isoformat()
        with database() as connection:
            connection.execute(
                """
                INSERT INTO items (
                    id, report_type, title, location, occurred_at, description,
                    private_clue, image_data, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id, report_type, title.strip(), location.strip(),
                    occurred_at, description.strip(), private_clue.strip(),
                    image_data, created_at,
                ),
            )
        self.send_json(201, {"item": {
            "id": item_id,
            "reportType": report_type,
            "title": title.strip(),
        }})

    def verify_item(self, lost_id, data):
        answer = data.get("answer") if isinstance(data, dict) else None
        found_id = data.get("foundId") if isinstance(data, dict) else None
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 500:
            raise ValueError("Enter an answer of 500 characters or fewer.")
        if not isinstance(found_id, str) or not found_id:
            raise ValueError("Select a found report to verify.")

        with database() as connection:
            lost = connection.execute(
                "SELECT * FROM items WHERE id = ? AND report_type = 'lost'",
                (lost_id,),
            ).fetchone()
            if not lost:
                self.send_json(404, {"error": "Lost report not found."})
                return

            found = connection.execute(
                "SELECT * FROM items WHERE id = ? AND report_type = 'found'",
                (found_id,),
            ).fetchone()
            if not found or match_score(lost, found) < 20:
                self.send_json(404, {"error": "Matching found report not found."})
                return

            expected = " ".join(lost["private_clue"].casefold().split())
            supplied = " ".join(answer.casefold().split())
            if not secrets.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8")):
                self.send_json(200, {
                    "verified": False,
                    "message": "That answer does not match the private clue. Try again.",
                })
                return

            pin = lost["handover_pin"] or "-".join(
                f"{secrets.randbelow(1000):03d}" for _ in range(2)
            )
            if not lost["handover_pin"]:
                connection.execute(
                    "UPDATE items SET handover_pin = ? WHERE id = ?",
                    (pin, lost_id),
                )

        self.send_json(200, {
            "verified": True,
            "pin": pin,
            "pickupLocation": found["location"],
        })

    def serve_static(self, url_path):
        relative_path = "index.html" if url_path == "/" else unquote(url_path).lstrip("/")
        if relative_path not in {"index.html", "style.css", "app.js"}:
            self.send_json(404, {"error": "File not found."})
            return
        requested = ROOT / relative_path
        if not requested.is_file():
            self.send_json(404, {"error": "File not found."})
            return
        content = requested.read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type",
            mimetypes.guess_type(str(requested))[0] or "application/octet-stream",
        )
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format_string, *args):
        print("%s - %s" % (self.address_string(), format_string % args))


if __name__ == "__main__":
    initialize_database()
    server = ThreadingHTTPServer(("127.0.0.1", 3000), APIHandler)
    print("ReclaimAI is running at http://127.0.0.1:3000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping ReclaimAI.")
    finally:
        server.server_close()

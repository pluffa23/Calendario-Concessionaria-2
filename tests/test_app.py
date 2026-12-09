"""Test automatizzati per database, scheduler Telegram e API HTTP."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db import Database
from server import AppContext, create_server
from telegram_service import NotificationScheduler, format_deadline_message


class FakeTelegramClient:
    """Mock del client Telegram per verificare i messaggi inviati senza rete."""

    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.sent_messages: list[tuple[str, str, str]] = []

    def send_message(self, token: str, chat_id: str, html_text: str) -> dict:
        if self.should_fail:
            raise RuntimeError("Errore simulato Telegram")
        self.sent_messages.append((token, chat_id, html_text))
        return {"ok": True, "result": {"message_id": len(self.sent_messages)}}

    def get_me(self, token: str) -> dict:
        return {"ok": True, "result": {"id": 1, "username": "test_bot"}}

    def detect_chats(self, token: str) -> list[dict]:
        return [{"id": "-100123456", "title": "Gruppo Test", "type": "supergroup", "username": ""}]


class CalendarAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_calendar.db"
        self.db = Database(self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_no_default_example_categories(self) -> None:
        self.assertEqual(self.db.list_categories(), [])

    def test_many_to_many_categories_and_colors(self) -> None:
        cat_a = self.db.create_category("Fisco", "#ef4444")
        cat_b = self.db.create_category("Urgenti", "#fec600")

        dl1 = self.db.create_deadline(
            {
                "title": "Versamento F24",
                "due_at": "2026-12-15T10:00",
                "color": "#ef4444",
                "category_ids": [cat_a["id"], cat_b["id"]],
                "assignee": "Marco",
            }
        )
        self.assertEqual(dl1["color"], "#ef4444")
        self.assertEqual(sorted(dl1["category_ids"]), sorted([cat_a["id"], cat_b["id"]]))

        dl2 = self.db.create_deadline(
            {
                "title": "Rinnovo assicurazione",
                "due_at": "2026-12-20T09:00",
                "color": "#10b981",
            }
        )

        # Viceversa: assegna entrambe le scadenze alla categoria "Fisco" dal lato categoria
        updated_cat = self.db.update_category(
            cat_a["id"], {"deadline_ids": [dl1["id"], dl2["id"]]}
        )
        self.assertIsNotNone(updated_cat)
        self.assertEqual(updated_cat["deadline_count"], 2)

        filtered = self.db.list_deadlines(category_id=cat_a["id"])
        self.assertEqual([d["id"] for d in filtered], [dl1["id"], dl2["id"]])

    def test_recurring_deadline_spawns_next_on_completion(self) -> None:
        cat = self.db.create_category("Affitti", "#059669")
        dl = self.db.create_deadline(
            {
                "title": "Affitto mensile",
                "due_at": "2026-01-31T09:00",
                "recurrence": "monthly",
                "color": "#a855f7",
                "category_ids": [cat["id"]],
            }
        )
        updated, next_dl = self.db.update_deadline(dl["id"], {"status": "completed"})
        self.assertEqual(updated["status"], "completed")
        self.assertIsNotNone(next_dl)
        # 31 gennaio -> 28 febbraio 2026 (solo data, senza orario)
        self.assertEqual(next_dl["due_at"], "2026-02-28")
        self.assertEqual(next_dl["color"], "#a855f7")
        self.assertEqual(next_dl["category_ids"], [cat["id"]])

    def test_telegram_scheduler_multi_day_reminders_and_due_notifications(self) -> None:
        self.db.update_settings(
            {
                "telegram_bot_token": "123:TESTTOKEN",
                "telegram_chat_id": "-100999888",
            }
        )
        cat = self.db.create_category("Utenze", "#f97316")
        self.db.create_deadline(
            {
                "title": "Pagare bolletta <acqua & luce>",
                "due_at": "2026-12-10T15:00",
                "reminder_offsets": [4320, 1440],  # 3 giorni prima + 1 giorno prima
                "notify_on_due": True,
                "category_ids": [cat["id"]],
                "assignee": "Giulia",
            }
        )

        fake_client = FakeTelegramClient()
        # Alle 08:50 del 7 dic (prima delle 09:00 trigger) -> 0 invii
        current_time = datetime(2026, 12, 7, 8, 50)
        scheduler = NotificationScheduler(
            self.db,
            client=fake_client,  # type: ignore[arg-type]
            now_fn=lambda: current_time,
        )

        # Prima di 3 giorni prima -> 0 invii
        self.assertEqual(scheduler.check_and_dispatch(), 0)

        # Esattamente 3 giorni prima (7 dic alle 09:05) -> invia preavviso 3 giorni
        current_time = datetime(2026, 12, 7, 9, 5)
        self.assertEqual(scheduler.check_and_dispatch(), 1)
        self.assertIn("PROMEMORIA SCADENZA", fake_client.sent_messages[0][2])
        self.assertIn("tra 3 giorni", fake_client.sent_messages[0][2])
        self.assertIn("Utenze", fake_client.sent_messages[0][2])
        self.assertIn("&lt;acqua &amp; luce&gt;", fake_client.sent_messages[0][2])

        # Richiamando allo stesso orario non reinvia
        self.assertEqual(scheduler.check_and_dispatch(), 0)

        # 1 giorno prima (9 dic alle 09:00) -> invia preavviso 1 giorno
        current_time = datetime(2026, 12, 9, 9, 0)
        self.assertEqual(scheduler.check_and_dispatch(), 1)
        self.assertIn("tra 1 giorno", fake_client.sent_messages[1][2])

        # Il giorno della scadenza (10 dic alle 09:00) -> invia avviso scadenza
        current_time = datetime(2026, 12, 10, 9, 0)
        self.assertEqual(scheduler.check_and_dispatch(), 1)
        self.assertIn("SCADENZA OGGI!", fake_client.sent_messages[2][2])

        # Non reinvia più
        self.assertEqual(scheduler.check_and_dispatch(), 0)

        logs = self.db.list_notification_logs()
        self.assertEqual(len(logs), 3)
        self.assertTrue(all(log["success"] for log in logs))

    def test_http_api_end_to_end(self) -> None:
        fake_client = FakeTelegramClient()
        ctx = AppContext(db=self.db, telegram_client=fake_client)  # type: ignore[arg-type]
        httpd, _ = create_server(host="127.0.0.1", port=0, ctx=ctx)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        try:
            base = f"http://127.0.0.1:{port}"

            # 1) Home page HTML + static assets
            with urllib.request.urlopen(f"{base}/") as resp:
                self.assertEqual(resp.status, 200)
                html = resp.read().decode("utf-8")
                self.assertIn("Calendario Scadenze Condiviso", html)
            with urllib.request.urlopen(f"{base}/static/styles.css") as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("#fec600", resp.read().decode("utf-8"))
            with urllib.request.urlopen(f"{base}/static/app.js") as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("fetchState", resp.read().decode("utf-8"))

            # 2) Crea categoria via POST
            cat_req = urllib.request.Request(
                f"{base}/api/categories",
                data=json.dumps({"name": "Progetto X", "color": "#fec600"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(cat_req) as resp:
                self.assertEqual(resp.status, 201)
                cat_data = json.loads(resp.read().decode("utf-8"))["category"]

            # 3) Crea scadenza con colore e categoria via POST
            dl_req = urllib.request.Request(
                f"{base}/api/deadlines",
                data=json.dumps(
                    {
                        "title": "Consegna finale",
                        "due_at": "2026-12-01T10:00",
                        "color": "#ec4899",
                        "category_ids": [cat_data["id"]],
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(dl_req) as resp:
                self.assertEqual(resp.status, 201)
                dl_data = json.loads(resp.read().decode("utf-8"))["deadline"]
                self.assertEqual(dl_data["color"], "#ec4899")
                self.assertEqual(dl_data["category_ids"], [cat_data["id"]])

            # 4) Configura Telegram e invia test
            set_req = urllib.request.Request(
                f"{base}/api/settings",
                data=json.dumps(
                    {
                        "telegram_bot_token": "999:ABC",
                        "telegram_chat_id": "-100555",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="PUT",
            )
            with urllib.request.urlopen(set_req) as resp:
                self.assertEqual(resp.status, 200)
                settings = json.loads(resp.read().decode("utf-8"))["settings"]
                self.assertTrue(settings["telegram_configured"])

            test_req = urllib.request.Request(
                f"{base}/api/telegram/test",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(test_req) as resp:
                self.assertEqual(resp.status, 200)
            self.assertEqual(len(fake_client.sent_messages), 1)
            self.assertEqual(fake_client.sent_messages[0][1], "-100555")

            # 5) Stato aggregato
            with urllib.request.urlopen(f"{base}/api/state") as resp:
                state = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(state["categories"]), 1)
                self.assertEqual(len(state["deadlines"]), 1)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_format_deadline_message_contains_expected_fields(self) -> None:
        msg = format_deadline_message(
            {
                "title": "Test",
                "due_at": "2026-12-08",
                "categories": [{"name": "Casa"}, {"name": "Urgenti"}],
            },
            "due",
        )
        self.assertIn("SCADENZA OGGI!", msg)
        self.assertIn("08/12/2026", msg)
        self.assertIn("Casa, Urgenti", msg)
        self.assertNotIn("Responsabile", msg)
        self.assertNotIn("Priorità", msg)


if __name__ == "__main__":
    unittest.main()

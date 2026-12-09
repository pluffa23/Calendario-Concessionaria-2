"""Server HTTP e API REST per il Calendario Scadenze Condiviso."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from db import Database, now_local_str
from telegram_service import NotificationScheduler, TelegramClient

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def load_dotenv_file(env_path: Path | None = None) -> None:
    """Carica variabili da .env se presente (senza sovrascrivere env già definite)."""
    target = env_path or (BASE_DIR / ".env")
    if not target.exists():
        return
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def mask_token(token: str) -> str:
    """Maschera il token Telegram mostrando solo gli ultimi 4 caratteri."""
    t = token.strip()
    if not t:
        return ""
    if len(t) <= 8:
        return "*" * len(t)
    return f"{t[:4]}••••••{t[-4:]}"


def get_local_ip() -> str | None:
    """Prova a determinare l'IP LAN della macchina per la condivisione locale."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return None


class AppContext:
    """Contenitore condiviso per Database, TelegramClient e Scheduler."""

    def __init__(
        self,
        db: Database | None = None,
        telegram_client: TelegramClient | None = None,
        poll_interval_seconds: float = 15.0,
    ) -> None:
        self.db = db or Database()
        self.telegram = telegram_client or TelegramClient()
        self.scheduler = NotificationScheduler(
            self.db,
            client=self.telegram,
            poll_interval_seconds=poll_interval_seconds,
        )

    def public_settings(self) -> dict[str, Any]:
        raw = self.db.get_settings()
        token = raw.get("telegram_bot_token", "")
        return {
            "calendar_title": raw.get("calendar_title", "Calendario Scadenze Condiviso"),
            "telegram_bot_token_masked": mask_token(token),
            "has_telegram_token": bool(token.strip()),
            "telegram_chat_id": raw.get("telegram_chat_id", ""),
            "telegram_chat_title": raw.get("telegram_chat_title", ""),
            "notify_on_create": raw.get("notify_on_create", "0") == "1",
            "notify_on_complete": raw.get("notify_on_complete", "0") == "1",
            "telegram_configured": bool(
                token.strip() and raw.get("telegram_chat_id", "").strip()
            ),
        }


def make_handler(ctx: AppContext) -> type[BaseHTTPRequestHandler]:
    """Crea la classe handler HTTP associata al contesto applicativo."""

    class CalendarRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Log compatto
            print(f"[HTTP] {self.address_string()} - {format % args}")

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_error_json(self, status: int, message: str) -> None:
            self._send_json(status, {"error": message})

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            if length > 1_048_576:
                raise ValueError("Payload troppo grande.")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError("JSON non valido.") from exc
            if not isinstance(data, dict):
                raise ValueError("Il corpo della richiesta deve essere un oggetto JSON.")
            return data

        def _serve_static(self, rel_path: str) -> None:
            target = (STATIC_DIR / rel_path).resolve()
            static_root = STATIC_DIR.resolve()
            if not str(target).startswith(str(static_root)) or not target.is_file():
                self._send_error_json(HTTPStatus.NOT_FOUND, "File non trovato.")
                return
            mime, _ = mimetypes.guess_type(str(target))
            content_type = mime or "application/octet-stream"
            if content_type.startswith("text/") or content_type in {
                "application/javascript",
                "application/json",
            }:
                content_type = f"{content_type}; charset=utf-8"
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/" or path == "/index.html":
                self._serve_static("index.html")
                return

            if path.startswith("/static/"):
                self._serve_static(path[len("/static/") :])
                return

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True, "server_time": now_local_str()})
                return

            if path == "/api/state":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "server_time": now_local_str(),
                        "settings": ctx.public_settings(),
                        "members": ctx.db.list_members(),
                        "categories": ctx.db.list_categories(),
                        "deadlines": ctx.db.list_deadlines(),
                        "logs": ctx.db.list_notification_logs(limit=25),
                    },
                )
                return

            if path == "/api/deadlines":
                qs = parse_qs(parsed.query)
                raw_cat = qs.get("category_id", [None])[0]
                cat_id = int(raw_cat) if raw_cat and raw_cat.isdigit() else None
                items = ctx.db.list_deadlines(
                    status=qs.get("status", [None])[0],
                    assignee=qs.get("assignee", [None])[0],
                    category_id=cat_id,
                    search=qs.get("search", [None])[0],
                    month=qs.get("month", [None])[0],
                )
                self._send_json(HTTPStatus.OK, {"deadlines": items})
                return

            if path == "/api/categories":
                self._send_json(HTTPStatus.OK, {"categories": ctx.db.list_categories()})
                return

            if path == "/api/members":
                self._send_json(HTTPStatus.OK, {"members": ctx.db.list_members()})
                return

            if path == "/api/settings":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "settings": ctx.public_settings(),
                        "logs": ctx.db.list_notification_logs(limit=25),
                    },
                )
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint non trovato.")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                return

            if path == "/api/deadlines":
                try:
                    created = ctx.db.create_deadline(body)
                except ValueError as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                    return

                threading.Thread(
                    target=ctx.scheduler.send_event_notice,
                    args=(created, "created"),
                    daemon=True,
                ).start()
                self._send_json(HTTPStatus.CREATED, {"deadline": created})
                return

            if path == "/api/members":
                try:
                    member = ctx.db.add_member(
                        str(body.get("name", "")),
                        str(body.get("color", "#2563eb")),
                    )
                except ValueError as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                    return
                self._send_json(HTTPStatus.CREATED, {"member": member})
                return

            if path == "/api/categories":
                try:
                    raw_ids = body.get("deadline_ids")
                    dl_ids = raw_ids if isinstance(raw_ids, list) else None
                    category = ctx.db.create_category(
                        str(body.get("name", "")),
                        str(body.get("color", "#6366f1")),
                        deadline_ids=dl_ids,
                    )
                except ValueError as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                    return
                self._send_json(HTTPStatus.CREATED, {"category": category})
                return

            if path == "/api/telegram/detect-chats":
                saved = ctx.db.get_settings()
                token_input = str(body.get("telegram_bot_token", "")).strip()
                token = (
                    saved.get("telegram_bot_token", "")
                    if not token_input or token_input == "__UNCHANGED__"
                    else token_input
                )
                if not token:
                    self._send_error_json(
                        HTTPStatus.BAD_REQUEST,
                        "Inserisci prima il Bot Token ottenuto da @BotFather.",
                    )
                    return
                try:
                    me = ctx.telegram.get_me(token).get("result", {})
                    chats = ctx.telegram.detect_chats(token)
                except Exception as exc:
                    self._send_error_json(HTTPStatus.BAD_GATEWAY, str(exc))
                    return
                self._send_json(HTTPStatus.OK, {"bot": me, "chats": chats})
                return

            if path == "/api/telegram/test":
                saved = ctx.db.get_settings()
                token_input = str(body.get("telegram_bot_token", "")).strip()
                token = (
                    saved.get("telegram_bot_token", "")
                    if not token_input or token_input == "__UNCHANGED__"
                    else token_input
                )
                chat_id = (
                    str(body.get("telegram_chat_id", "")).strip()
                    or saved.get("telegram_chat_id", "").strip()
                )
                if not token or not chat_id:
                    self._send_error_json(
                        HTTPStatus.BAD_REQUEST,
                        "Configura sia il Bot Token che il Chat ID del gruppo.",
                    )
                    return

                cal_title = saved.get("calendar_title", "Calendario Scadenze Condiviso")
                test_msg = (
                    f"✅ <b>Collegamento riuscito!</b>\n\n"
                    f"Il bot di <b>{cal_title}</b> è attivo e invierà qui gli avvisi di scadenza."
                )
                try:
                    ctx.telegram.send_message(token, chat_id, test_msg)
                    ctx.db.add_notification_log(
                        deadline_id=None,
                        kind="test",
                        message=test_msg,
                        success=True,
                    )
                except Exception as exc:
                    ctx.db.add_notification_log(
                        deadline_id=None,
                        kind="test",
                        message=test_msg,
                        success=False,
                        error=str(exc),
                    )
                    self._send_error_json(HTTPStatus.BAD_GATEWAY, str(exc))
                    return

                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "Messaggio di test inviato nel gruppo Telegram!"},
                )
                return

            if path == "/api/telegram/run-check":
                sent = ctx.scheduler.check_and_dispatch()
                self._send_json(HTTPStatus.OK, {"ok": True, "dispatched": sent})
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint non trovato.")

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/settings":
                self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint non trovato.")
                return
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                return

            if body.get("telegram_bot_token") == "__UNCHANGED__":
                body.pop("telegram_bot_token", None)

            ctx.db.update_settings(body)
            self._send_json(HTTPStatus.OK, {"settings": ctx.public_settings()})

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            match_cat = re.fullmatch(r"/api/categories/(\d+)", parsed.path)
            if match_cat:
                category_id = int(match_cat.group(1))
                try:
                    body = self._read_json_body()
                    updated_cat = ctx.db.update_category(category_id, body)
                except ValueError as exc:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                    return
                if not updated_cat:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "Categoria non trovata.")
                    return
                self._send_json(HTTPStatus.OK, {"category": updated_cat})
                return

            match = re.fullmatch(r"/api/deadlines/(\d+)", parsed.path)
            if not match:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint non trovato.")
                return

            deadline_id = int(match.group(1))
            try:
                body = self._read_json_body()
                before = ctx.db.get_deadline(deadline_id)
                updated, next_instance = ctx.db.update_deadline(deadline_id, body)
            except ValueError as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
                return

            if not updated:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Scadenza non trovata.")
                return

            if (
                before
                and before["status"] != "completed"
                and updated["status"] == "completed"
            ):
                threading.Thread(
                    target=ctx.scheduler.send_event_notice,
                    args=(updated, "completed"),
                    daemon=True,
                ).start()

            self._send_json(
                HTTPStatus.OK,
                {"deadline": updated, "next_instance": next_instance},
            )

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)

            match_dl = re.fullmatch(r"/api/deadlines/(\d+)", parsed.path)
            if match_dl:
                ok = ctx.db.delete_deadline(int(match_dl.group(1)))
                if not ok:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "Scadenza non trovata.")
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            match_mb = re.fullmatch(r"/api/members/(\d+)", parsed.path)
            if match_mb:
                ok = ctx.db.delete_member(int(match_mb.group(1)))
                if not ok:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "Partecipante non trovato.")
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            match_cat = re.fullmatch(r"/api/categories/(\d+)", parsed.path)
            if match_cat:
                ok = ctx.db.delete_category(int(match_cat.group(1)))
                if not ok:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "Categoria non trovata.")
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            self._send_error_json(HTTPStatus.NOT_FOUND, "Endpoint non trovato.")

    return CalendarRequestHandler


def create_server(
    host: str = "0.0.0.0",
    port: int = 8080,
    ctx: AppContext | None = None,
) -> tuple[ThreadingHTTPServer, AppContext]:
    """Inizializza il server HTTP e il contesto applicativo."""
    app_ctx = ctx or AppContext()
    handler = make_handler(app_ctx)
    httpd = ThreadingHTTPServer((host, port), handler)
    return httpd, app_ctx


def main() -> None:
    load_dotenv_file()
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))

    httpd, ctx = create_server(host=host, port=port)
    ctx.scheduler.start()

    lan_ip = get_local_ip()
    print("=" * 56)
    print("  Calendario Scadenze Condiviso + Bot Telegram")
    print("=" * 56)
    print(f"  Locale : http://localhost:{port}")
    if lan_ip and host == "0.0.0.0":
        print(f"  Rete   : http://{lan_ip}:{port}")
    print("  Premi Ctrl+C per fermare il server.")
    print("=" * 56)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nArresto del server...")
    finally:
        ctx.scheduler.stop()
        httpd.server_close()


if __name__ == "__main__":
    main()

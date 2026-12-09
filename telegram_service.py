"""Integrazione Bot Telegram e scheduler per le notifiche di scadenza."""

from __future__ import annotations

import html
import json
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Callable

from db import Database, due_trigger_datetime

PRIORITY_BADGES = {
    "bassa": "🟢 Bassa",
    "media": "🟡 Media",
    "alta": "🟠 Alta",
    "urgente": "🔴 URGENTE",
}

RECURRENCE_LABELS = {
    "none": "",
    "daily": "Giornaliera",
    "weekly": "Settimanale",
    "monthly": "Mensile",
}


def format_due_italian(due_at: str) -> str:
    """Formatta YYYY-MM-DD in formato italiano leggibile (es. 08/12/2026)."""
    try:
        cleaned = due_at.strip().split("T", 1)[0]
        dt = datetime.fromisoformat(cleaned)
        return dt.strftime("%d/%m/%Y")
    except ValueError:
        return due_at


def format_minutes_label(minutes: int) -> str:
    if minutes < 60:
        return "1 minuto" if minutes == 1 else f"{minutes} minuti"
    if minutes < 1440:
        hours = minutes // 60
        rem_mins = minutes % 60
        base = "1 ora" if hours == 1 else f"{hours} ore"
        return f"{base} e {rem_mins} min" if rem_mins else base
    days = minutes // 1440
    rem_hours = (minutes % 1440) // 60
    base = "1 giorno" if days == 1 else f"{days} giorni"
    return f"{base} e {rem_hours} ore" if rem_hours else base


def format_deadline_message(
    deadline: dict[str, Any], kind: str, offset_minutes: int | None = None
) -> str:
    """Costruisce il messaggio HTML da inviare al gruppo Telegram."""
    title = html.escape(deadline.get("title", ""))
    description = html.escape(deadline.get("description", "").strip())
    assignee = html.escape(deadline.get("assignee", "Tutti"))
    cats = deadline.get("categories") or []
    cat_label = ", ".join(c.get("name", "") for c in cats if c.get("name")) or "Nessuna"
    category = html.escape(cat_label)
    priority = PRIORITY_BADGES.get(deadline.get("priority", "media"), "🟡 Media")
    due_str = format_due_italian(deadline.get("due_at", ""))

    if kind == "reminder":
        mins = (
            int(offset_minutes)
            if offset_minutes is not None
            else int(deadline.get("remind_before_minutes", 0) or 0)
        )
        lead = format_minutes_label(mins)
        header = f"🔔 <b>PROMEMORIA SCADENZA</b> (tra {html.escape(lead)})"
    elif kind == "created":
        header = "📅 <b>NUOVA SCADENZA AGGIUNTA</b>"
    elif kind == "completed":
        header = "✅ <b>SCADENZA COMPLETATA</b>"
    else:
        header = "⏰ <b>SCADENZA OGGI!</b>"

    lines = [
        header,
        "",
        f"📌 <b>{title}</b>",
        f"🗓 <b>Scadenza:</b> {due_str}",
        f"🏷 <b>Categorie:</b> {category}",
    ]

    recurrence = RECURRENCE_LABELS.get(deadline.get("recurrence", "none"), "")
    if recurrence:
        lines.append(f"🔁 <b>Ripetizione:</b> {recurrence}")

    if description:
        lines.extend(["", f"📝 {description}"])

    return "\n".join(lines)


class TelegramClient:
    """Client HTTP leggero basato su stdlib per le Telegram Bot API."""

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    def call(
        self, token: str, method: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        clean_token = token.strip()
        if not clean_token:
            raise ValueError("Token Bot Telegram mancante.")

        url = f"https://api.telegram.org/bot{clean_token}/{method}"
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                err_json = json.loads(raw)
                desc = err_json.get("description", raw)
            except json.JSONDecodeError:
                desc = raw
            raise RuntimeError(f"Errore Telegram ({exc.code}): {desc}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Errore di rete verso Telegram: {exc.reason}") from exc

        if not body.get("ok"):
            raise RuntimeError(body.get("description", "Risposta Telegram non valida."))
        return body

    def send_message(self, token: str, chat_id: str, html_text: str) -> dict[str, Any]:
        clean_chat_id = str(chat_id).strip()
        if not clean_chat_id:
            raise ValueError("Chat ID del gruppo Telegram mancante.")
        return self.call(
            token,
            "sendMessage",
            {
                "chat_id": clean_chat_id,
                "text": html_text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )

    def get_me(self, token: str) -> dict[str, Any]:
        return self.call(token, "getMe", {})

    def detect_chats(self, token: str) -> list[dict[str, Any]]:
        """Recupera le chat recenti (gruppi, supergruppi, canali, privati) da getUpdates."""
        res = self.call(token, "getUpdates", {"limit": 50})
        chats_by_id: dict[str, dict[str, Any]] = {}
        for update in res.get("result", []):
            candidates = []
            for key in ("message", "edited_message", "channel_post", "my_chat_member", "chat_member"):
                obj = update.get(key)
                if isinstance(obj, dict) and isinstance(obj.get("chat"), dict):
                    candidates.append(obj["chat"])
            for chat in candidates:
                cid = str(chat.get("id", ""))
                if not cid:
                    continue
                title = (
                    chat.get("title")
                    or " ".join(
                        p for p in [chat.get("first_name", ""), chat.get("last_name", "")] if p
                    ).strip()
                    or chat.get("username")
                    or cid
                )
                chats_by_id[cid] = {
                    "id": cid,
                    "title": title,
                    "type": chat.get("type", "unknown"),
                    "username": chat.get("username", ""),
                }
        # Ordina mettendo prima i gruppi/supergruppi
        order = {"supergroup": 0, "group": 1, "channel": 2, "private": 3}
        return sorted(
            chats_by_id.values(),
            key=lambda c: (order.get(c["type"], 9), c["title"].lower()),
        )


class NotificationScheduler:
    """Thread in background che controlla le scadenze e invia gli avvisi su Telegram."""

    def __init__(
        self,
        db: Database,
        client: TelegramClient | None = None,
        poll_interval_seconds: float = 15.0,
        now_fn: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.db = db
        self.client = client or TelegramClient()
        self.poll_interval_seconds = poll_interval_seconds
        self.now_fn = now_fn
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        # Evita di riprovare ogni 15s su un errore persistente (cooldown 120s)
        self._retry_after: dict[tuple[int, str], float] = {}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="TelegramDeadlineScheduler", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.check_and_dispatch()
            except Exception as exc:
                print(f"[Scheduler] Errore imprevisto: {exc}")
            self._stop_event.wait(self.poll_interval_seconds)

    def check_and_dispatch(self) -> int:
        """Controlla le scadenze pendenti e invia le notifiche dovute. Ritorna il numero inviate."""
        settings = self.db.get_settings()
        token = settings.get("telegram_bot_token", "").strip()
        chat_id = settings.get("telegram_chat_id", "").strip()
        if not token or not chat_id:
            return 0

        now = self.now_fn()
        pending = self.db.get_pending_for_notifications()
        sent_count = 0

        for deadline in pending:
            try:
                due_dt = due_trigger_datetime(deadline["due_at"])
            except ValueError:
                continue

            offsets = list(deadline.get("reminder_offsets") or [])
            if not offsets and int(deadline.get("remind_before_minutes", 0) or 0) > 0:
                offsets = [int(deadline["remind_before_minutes"])]
            already_sent = set(deadline.get("sent_reminders") or [])

            # 1) Promemoria anticipati (es. 7 giorni prima, 3 giorni prima, 1 giorno prima, ecc.)
            if now < due_dt:
                for offset_mins in sorted(set(offsets), reverse=True):
                    if offset_mins in already_sent:
                        continue
                    if now >= (due_dt - timedelta(minutes=offset_mins)):
                        cooldown_key = f"reminder:{offset_mins}"
                        if self._dispatch_one(
                            deadline,
                            "reminder",
                            token,
                            chat_id,
                            offset_minutes=offset_mins,
                            cooldown_tag=cooldown_key,
                        ):
                            self.db.mark_reminder_offset_sent(deadline["id"], offset_mins)
                            sent_count += 1

            # 2) Avviso alla scadenza esatta
            if deadline["notify_on_due"] and not deadline["due_notified"] and now >= due_dt:
                if self._dispatch_one(deadline, "due", token, chat_id):
                    self.db.mark_notification_sent(deadline["id"], "due")
                    if offsets and not deadline["reminder_sent"]:
                        self.db.mark_notification_sent(deadline["id"], "reminder")
                    sent_count += 1

        return sent_count

    def send_event_notice(self, deadline: dict[str, Any], kind: str) -> bool:
        """Invia notifiche opzionali alla creazione o completamento di una scadenza."""
        settings = self.db.get_settings()
        token = settings.get("telegram_bot_token", "").strip()
        chat_id = settings.get("telegram_chat_id", "").strip()
        if not token or not chat_id:
            return False

        if kind == "created" and settings.get("notify_on_create") != "1":
            return False
        if kind == "completed" and settings.get("notify_on_complete") != "1":
            return False

        return self._dispatch_one(deadline, kind, token, chat_id, use_cooldown=False)

    def _dispatch_one(
        self,
        deadline: dict[str, Any],
        kind: str,
        token: str,
        chat_id: str,
        *,
        use_cooldown: bool = True,
        offset_minutes: int | None = None,
        cooldown_tag: str | None = None,
    ) -> bool:
        key = (int(deadline["id"]), cooldown_tag or kind)
        now_mono = time.monotonic()
        if use_cooldown and self._retry_after.get(key, 0.0) > now_mono:
            return False

        text = format_deadline_message(deadline, kind, offset_minutes=offset_minutes)
        try:
            self.client.send_message(token, chat_id, text)
            self.db.add_notification_log(
                deadline_id=deadline["id"],
                kind=kind,
                message=text,
                success=True,
            )
            self._retry_after.pop(key, None)
            return True
        except Exception as exc:
            if use_cooldown:
                self._retry_after[key] = now_mono + 120.0
            self.db.add_notification_log(
                deadline_id=deadline["id"],
                kind=kind,
                message=text,
                success=False,
                error=str(exc),
            )
            return False

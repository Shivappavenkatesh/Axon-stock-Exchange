"""Telegram commands: the kill switch from your phone.

  /kill     kill switch ON at once: no new entries in any part, the core skips its
            decision; stops and exits on open positions keep running
  /resume   asks you to reply RESUME within 5 minutes, then turns the kill switch OFF
  /clear    lifts today's alarm halts: Risk checks first (all agents running, no alarm in the
            last 10 minutes), then you reply CLEAR within 5 minutes. Halts from the daily loss
            stop, the profit lock and the brakes are not lifted.
  /status   modes, book values, brakes, kill switch and open positions
  /pnl      profit and loss, best and worst holdings, Axon against the Nifty 50
  /help     this list

Only messages from the saved chat (TELEGRAM_CHAT_ID) are obeyed; anything else is ignored
and logged. The scheduler polls every tick (about 20 seconds), at any hour. Only the
scheduler polls, so commands are handled once. Every action is logged in the ledger.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable, List, Optional

from axon.models import Mode

log = logging.getLogger(__name__)

RESUME_WINDOW = timedelta(minutes=5)
HELP = ("Axon commands:\n/kill - stop all new entries now\n/resume - turn the kill switch off (asks to confirm)\n"
        "/clear - lift today's alarm halts after Risk's all-clear (asks to confirm)\n"
        "/status - modes, money, brakes, positions\n/pnl - profit and loss, best and worst holdings, vs Nifty\n"
        "/proposals - changes waiting for your decision\n/approve <id> <PIN> - approve one\n/reject <id> - reject one\n"
        "/help - this list")


class TelegramCommands:
    def __init__(self, axon, get: Optional[Callable] = None):
        self.axon = axon
        self.token = axon.settings.telegram_token
        self.chat_id = str(axon.settings.telegram_chat_id or "")
        self._get = get

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    # ------------------------------------------------------------------ state in the ledger
    def _offset(self) -> int:
        rows = self.axon.ledger._q("SELECT detail FROM heartbeat WHERE name='telegram_offset'")
        return int(rows[0]["detail"]) if rows and rows[0]["detail"] else 0

    def _save_offset(self, offset: int, now: datetime) -> None:
        self.axon.ledger.beat("telegram_offset", now, str(offset))

    def _resume_pending_since(self) -> Optional[datetime]:
        return self.axon.ledger.last_beat("telegram_resume_pending")

    # ------------------------------------------------------------------ polling
    def fetch(self) -> List[dict]:
        get = self._get
        if get is None:
            import requests

            get = requests.get
        resp = get(f"https://api.telegram.org/bot{self.token}/getUpdates",
                   params={"offset": self._offset(), "timeout": 0, "allowed_updates": '["message"]'}, timeout=10)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(data.get("description", "getUpdates failed"))
        return data.get("result", [])

    def poll(self, now: datetime) -> List[str]:
        """Handle new messages. Returns the commands acted on. Never raises."""
        if not self.enabled:
            return []
        try:
            updates = self.fetch()
        except Exception as exc:  # noqa: BLE001 - a Telegram outage must not stop trading
            log.warning("Telegram poll failed: %s", str(exc).replace(self.token, "***"))
            return []
        done = []
        for u in updates:
            self._save_offset(int(u["update_id"]) + 1, now)
            msg = u.get("message") or {}
            chat = str((msg.get("chat") or {}).get("id", ""))
            text = (msg.get("text") or "").strip()
            if not text:
                continue
            if chat != self.chat_id:
                self.axon.ledger.log_event(now, "telegram_ignored", f"message from unknown chat {chat}")
                continue
            sent_at = datetime.fromtimestamp(msg.get("date", now.timestamp()), now.tzinfo)
            action = self.handle(text, now, sent_at)
            if action:
                done.append(action)
        return done

    # ------------------------------------------------------------------ commands
    def handle(self, text: str, now: datetime, sent_at: datetime) -> str:
        a = self.axon
        word = text.split()[0].split("@")[0].lower()
        if word == "/kill":
            already = bool(a.ledger.kill_switch().get("active"))
            hub = getattr(a, "agents", None)
            try:  # the kill switch is Risk's to act on (charter); it must never fail, so fall back
                if hub is None:
                    raise RuntimeError("no agents")
                hub.ask("supervisor", "risk", "kill", {"by": "telegram", "why": f"/kill sent {sent_at:%H:%M}"},
                        timeout=5)
            except Exception:  # noqa: BLE001
                a.ledger.set_kill_switch(True, now, "telegram", f"/kill sent {sent_at:%H:%M}")
            a.ledger.beat("telegram_resume_pending", datetime.min.replace(tzinfo=now.tzinfo))
            self.reply("Kill switch was already ON." if already else
                       "KILL SWITCH ON. No new entries in any part; the core skips its decision. "
                       "Stops and exits on open positions keep running. Send /resume to turn it off.", now)
            return "kill"
        if word == "/resume":
            if not a.ledger.kill_switch().get("active"):
                self.reply("Kill switch is already off.", now)
                return "resume-noop"
            a.ledger.beat("telegram_resume_pending", sent_at)
            self.reply("Reply RESUME within 5 minutes to turn the kill switch off.", now)
            return "resume-asked"
        if text.strip().upper() == "RESUME":
            since = self._resume_pending_since()
            if since is None or since.year < 2000 or not (timedelta(0) <= sent_at - since <= RESUME_WINDOW):
                self.reply("No /resume waiting (or it expired). Send /resume first.", now)
                return "resume-expired"
            a.ledger.set_kill_switch(False, now, "telegram", "confirmed with RESUME")
            a.ledger.beat("telegram_resume_pending", datetime.min.replace(tzinfo=now.tzinfo))
            self.reply("Kill switch OFF. Axon trades again from the next cycle.", now)
            return "resume"
        if word == "/clear":
            hub = getattr(a, "agents", None)
            if hub is None:
                self.reply("The agents are not running.", now)
                return "clear-noop"
            verdict = hub.ask("supervisor", "risk", "all_clear", {}, timeout=30)
            if not verdict["ok"]:
                self.reply("Risk does not give the all-clear yet: " + "; ".join(verdict["problems"]), now)
                return "clear-refused"
            a.ledger.beat("telegram_clear_pending", sent_at)
            self.reply("Risk gives the all-clear. Reply CLEAR within 5 minutes to lift today's alarm halts.", now)
            return "clear-asked"
        if text.strip().upper() == "CLEAR":
            since = a.ledger.last_beat("telegram_clear_pending")
            if since is None or since.year < 2000 or not (timedelta(0) <= sent_at - since <= RESUME_WINDOW):
                self.reply("No /clear waiting (or it expired). Send /clear first.", now)
                return "clear-expired"
            a.ledger.beat("telegram_clear_pending", datetime.min.replace(tzinfo=now.tzinfo))
            done = a.agents.ask("supervisor", "risk", "lift", {}, timeout=30)
            a.agents.post("risk", "info", f"{done} (all-clear, confirmed by you)")
            self.reply(f"{done}. New entries allowed again from the next cycle.", now)
            return "clear"
        if word == "/proposals":
            from axon.proposals import lines

            self.reply(lines(a.ledger), now)
            return "proposals"
        if word in {"/approve", "/reject"}:
            from axon.proposals import decide, pin_ok

            bits = text.split()
            if len(bits) < 2 or not bits[1].lstrip("#").isdigit():
                self.reply(f"Use {word} <id>" + (" <PIN>" if word == "/approve" else "") + ". /proposals lists them.", now)
                return "decide-usage"
            pid = int(bits[1].lstrip("#"))
            if word == "/approve":
                ok = pin_ok(a.settings.approval_pin_hash, bits[2] if len(bits) > 2 else "")
                if ok is None:
                    self.reply("Approvals are off: no PIN set. Run python -m axon hash-pin and put the line in .env "
                               "as AXON_APPROVAL_PIN_HASH.", now)
                    return "approve-nopin"
                if not ok:
                    a.ledger.log_event(now, "approve_refused", f"wrong PIN for proposal {pid}")
                    self.reply("Wrong PIN; nothing approved.", now)
                    return "approve-badpin"
            self.reply(decide(a.ledger, now, pid, word == "/approve", note=f"Telegram {sent_at:%d %b %H:%M}"), now)
            return word.lstrip("/")
        if word == "/status":
            self.reply(self.status_text(), now)
            return "status"
        if word == "/pnl":
            from axon.portfolio import pnl_text
            from axon.risk import RiskEngine

            books = sorted({m.book for m in a.ledger.modes().values() if m is not Mode.OFF}) or ["paper"]
            risk = RiskEngine(a.settings, a.ledger)
            self.reply("\n\n".join(pnl_text(a.ledger, b, now, risk.current_brakes(b).describe()) for b in books),
                       now)
            return "pnl"
        if word in {"/help", "/start"}:
            self.reply(HELP, now)
            return "help"
        self.reply("Not a command.\n" + HELP, now)
        return "help"

    def status_text(self) -> str:
        from axon.risk import RiskEngine

        a = self.axon
        risk = RiskEngine(a.settings, a.ledger)
        modes = a.ledger.modes()
        lines = ["Axon status",
                 f"Kill switch: {'ON' if a.ledger.kill_switch().get('active') else 'off'}",
                 "Modes: " + ", ".join(f"{p.value} {m.value.upper()}" for p, m in modes.items())]
        for book in sorted({m.book for m in modes.values() if m is not Mode.OFF}):
            positions = a.ledger.open_positions(book)
            lines.append(f"{book} book: value {a.ledger.nav(book):,.0f}; {risk.current_brakes(book).describe()}; "
                         f"{len(positions)} open")
            for p in positions[:15]:
                lines.append(f"  {p.part.value} {p.symbol} {p.quantity} @ {p.entry_price:.2f}, "
                             f"last {p.last_price:.2f}")
        last = a.ledger.last_beat("cycle")
        lines.append(f"Last cycle: {last:%d %b %H:%M}" if last else "Last cycle: none yet")
        return "\n".join(lines)

    def reply(self, text: str, now: datetime) -> None:
        self.axon.alerter.send(text, now)

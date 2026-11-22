"""Interactive setup that writes secrets straight into .env (never printed):

  python -m axon setup-dashboard   choose the dashboard username and password
  python -m axon setup-telegram    connect a Telegram bot and send a test message
"""

from __future__ import annotations

import getpass
import re
from pathlib import Path
from typing import Callable, Dict, Optional

ENV_PATH = Path(".env")


def set_env_values(values: Dict[str, str], path: Path = ENV_PATH) -> None:
    """Set KEY=VALUE in .env, replacing an existing line (commented or not) or appending."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    for key, value in values.items():
        pattern = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=")
        for i, line in enumerate(lines):
            if pattern.match(line):
                lines[i] = f"{key}={value}"
                break
        else:
            lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def setup_dashboard(ask: Callable[[str], str] = input, ask_secret: Callable[[str], str] = getpass.getpass,
                    path: Path = ENV_PATH) -> int:
    from werkzeug.security import generate_password_hash

    user = ask("Dashboard username: ").strip()
    if not user:
        print("No username given; nothing changed.")
        return 1
    pw = ask_secret("Dashboard password (at least 12 characters, not shown): ")
    if len(pw) < 12:
        print("Password too short; nothing changed.")
        return 1
    if ask_secret("Type it again: ") != pw:
        print("Passwords don't match; nothing changed.")
        return 1
    set_env_values({"AXON_WEB_USERNAME": user, "AXON_WEB_PASSWORD_HASH": generate_password_hash(pw)}, path)
    print(f"Saved to {path} (only a hash of the password is stored).")
    print("Start the dashboard with: python -m axon web   then open http://127.0.0.1:8080")
    return 0


def setup_angel(ask_secret: Callable[[str], str] = getpass.getpass, path: Path = ENV_PATH,
                login: Optional[Callable[[dict], None]] = None) -> int:
    """Ask for the API key, PIN and TOTP secret (hidden), test a real login, then save."""
    import os

    client_id = os.getenv("ANGEL_ONE_CLIENT_ID", "")
    if not client_id:
        print("Set ANGEL_ONE_CLIENT_ID in .env first.")
        return 1
    print(f"Angel One client ID: {client_id}")
    prompts = {
        "ANGEL_ONE_API_KEY": "SmartAPI API key (from smartapi.angelone.in > My Apps; not shown)",
        "ANGEL_ONE_PIN": "Angel One login PIN (not shown)",
        "ANGEL_ONE_TOTP_SECRET": "TOTP secret: the text code shown when you enabled TOTP, not the 6-digit number "
                                 "(not shown)",
    }
    values = {}
    for key, prompt in prompts.items():
        saved = os.getenv(key, "")
        typed = ask_secret(f"{prompt}{' [already saved: press Enter to keep]' if saved else ''}: ").strip()
        values[key] = typed or saved
    values["ANGEL_ONE_TOTP_SECRET"] = values["ANGEL_ONE_TOTP_SECRET"].replace(" ", "").upper()
    if not all(values.values()):
        print("A value was empty; nothing changed.")
        return 1
    if not re.fullmatch(r"[A-Z2-7]{16,}=*", values["ANGEL_ONE_TOTP_SECRET"]):
        print("That TOTP secret doesn't look right (letters A-Z and digits 2-7, usually 32 characters); "
              "nothing changed.")
        return 1
    try:
        if login is None:
            from axon.broker.angel_one import AngelOneClient

            client = AngelOneClient(api_key=values["ANGEL_ONE_API_KEY"], client_id=client_id,
                                    pin=values["ANGEL_ONE_PIN"], totp_secret=values["ANGEL_ONE_TOTP_SECRET"])
            client.api()
            client.logout()
        else:
            login(values)
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        for v in values.values():
            text = text.replace(v, "***")
        print(f"Login test failed: {text[:200]}\nNothing was saved.")
        return 1
    set_env_values(values, path)
    print(f"Login worked. Saved to {path}. Next: python -m axon preflight")
    return 0


def find_chat_id(token: str, get: Optional[Callable] = None) -> Optional[str]:
    """The private chat that most recently messaged the bot."""
    if get is None:
        import requests

        get = requests.get
    resp = get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15)
    data = resp.json()
    if not data.get("ok"):
        raise ValueError(data.get("description", "Telegram refused the token"))
    for update in reversed(data.get("result", [])):
        msg = update.get("message") or update.get("edited_message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") == "private" and chat.get("id") is not None:
            return str(chat["id"])
    return None


def setup_telegram(ask: Callable[[str], str] = input, ask_secret: Callable[[str], str] = getpass.getpass,
                   path: Path = ENV_PATH, get: Optional[Callable] = None, post: Optional[Callable] = None) -> int:
    print("1. In Telegram, open @BotFather, send /newbot and follow the steps. It gives you a token.")
    token = ask_secret("2. Paste the bot token here (not shown): ").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{30,}", token):
        print("That doesn't look like a bot token (digits, a colon, then a long code); nothing changed.")
        return 1
    ask("3. Open your new bot in Telegram, press Start (or send it any message), then press Enter here.")
    try:
        chat_id = find_chat_id(token, get)
    except Exception as exc:  # noqa: BLE001
        print(f"Telegram check failed: {str(exc).replace(token, '***')[:200]}")
        return 1
    if chat_id is None:
        print("No message found yet. Send your bot a message, then run this again.")
        return 1
    if post is None:
        import requests

        post = requests.post
    r = post(f"https://api.telegram.org/bot{token}/sendMessage",
             json={"chat_id": chat_id, "text": "Axon is connected. Alerts will arrive in this chat."}, timeout=15)
    if not r.json().get("ok"):
        print("Found your chat, but the test message failed; nothing changed.")
        return 1
    set_env_values({"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": chat_id}, path)
    print(f"Saved to {path}. A test message was sent to your Telegram chat.")
    return 0

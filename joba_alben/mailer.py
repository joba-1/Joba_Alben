"""Outgoing mail via a local SMTP relay (e.g. postfix on localhost:25).

backend "smtp" sends; backend "log" only logs (development and tests), and
keeps the last messages in memory so tests can read login codes.
"""

from __future__ import annotations

import logging
import smtplib
import threading
from collections import deque
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

log = logging.getLogger("joba_alben.mail")


class Mailer:
    def __init__(self, cfg):
        self.cfg = cfg
        self.outbox: deque[EmailMessage] = deque(maxlen=50)
        self._lock = threading.Lock()

    def send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> None:
        m = self.cfg["mail"]
        msg = EmailMessage()
        sender = m.get("from") or self.cfg["admin"].get("email") or "joba-alben@localhost"
        msg["From"] = sender if "<" in sender else formataddr(("Joba_Alben", sender))
        msg["To"] = to
        msg["Subject"] = subject
        msg["Message-ID"] = make_msgid(domain="joba-alben")
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(body)
        with self._lock:
            self.outbox.append(msg)
        if m.get("backend") == "log":
            # development only: the body (incl. login codes) goes to the log
            log.warning("mail (log backend) to=%s subject=%s\n%s", to, subject, body)
            return
        try:
            with smtplib.SMTP(m["smtp_host"], int(m["smtp_port"]), timeout=20) as s:
                s.send_message(msg)
        except Exception:
            log.exception("sending mail to %s failed", to)
            raise

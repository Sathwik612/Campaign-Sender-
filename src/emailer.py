"""
SMTP sending for Hostinger, with reconnect handling and a clear separation
between temporary failures (retry) and permanent failures (skip).

Duplicate-prevention design (important):
  We mark a recipient SENT only AFTER send_message() returns with no exception
  and no refused recipients. If the connection drops mid-send we get an
  exception, do NOT log SENT, and the recipient is retried on the next run.

  The one unavoidable edge case: the server accepts the message but the TCP
  connection dies before we receive the final acknowledgement. In that rare
  situation a later retry could deliver a second copy to that single recipient.
  This is inherent to SMTP over an unreliable link and affects at most the one
  in-flight message, never the whole run. Every message carries a unique
  Message-ID that is written to the send log, so you can spot any such case.
"""
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid


class FatalSmtpError(Exception):
    """Unrecoverable (e.g. bad credentials). The whole run should stop."""


class PermanentSendError(Exception):
    """This recipient cannot be delivered to. Log and skip, keep going."""


class TemporarySendError(Exception):
    """Transient problem. Reconnect and retry this recipient."""


class SmtpSender:
    def __init__(self, cfg, timeout=30):
        self.cfg = cfg
        self.timeout = timeout
        self.conn = None

    # ---- connection lifecycle -------------------------------------------
    def connect(self):
        self.close()
        try:
            if self.cfg.smtp_security == "SSL":
                ctx = ssl.create_default_context()
                self.conn = smtplib.SMTP_SSL(
                    self.cfg.smtp_host, self.cfg.smtp_port,
                    timeout=self.timeout, context=ctx,
                )
            else:  # STARTTLS
                self.conn = smtplib.SMTP(
                    self.cfg.smtp_host, self.cfg.smtp_port, timeout=self.timeout
                )
                self.conn.ehlo()
                self.conn.starttls(context=ssl.create_default_context())
                self.conn.ehlo()
            self.conn.login(self.cfg.smtp_username, self.cfg.smtp_password)
        except smtplib.SMTPAuthenticationError as e:
            raise FatalSmtpError(
                f"SMTP login was rejected ({e.smtp_code}). Check SMTP_USERNAME "
                f"(your full mailbox address) and SMTP_PASSWORD (the MAILBOX "
                f"password, not your Hostinger account password)."
            ) from e
        except (socket.timeout, OSError, smtplib.SMTPException) as e:
            raise TemporarySendError(f"Could not connect: {e}") from e

    def ensure_connected(self):
        if self.conn is None:
            self.connect()
            return
        try:
            if self.conn.noop()[0] != 250:
                self.connect()
        except (smtplib.SMTPException, OSError):
            self.connect()

    def close(self):
        if self.conn is not None:
            try:
                self.conn.quit()
            except Exception:
                pass
            self.conn = None

    # ---- message building ------------------------------------------------
    def build_message(self, to_email, subject, text_body, html_body):
        msg = EmailMessage()
        if self.cfg.from_name:
            msg["From"] = f"{self.cfg.from_name} <{self.cfg.from_email}>"
        else:
            msg["From"] = self.cfg.from_email
        msg["To"] = to_email
        msg["Subject"] = subject
        msg["Reply-To"] = self.cfg.reply_to
        msg["Date"] = formatdate(localtime=True)
        domain = self.cfg.from_email.split("@")[-1]
        message_id = make_msgid(domain=domain)
        msg["Message-ID"] = message_id

        msg.set_content(text_body or "")
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        return msg, message_id

    # ---- sending ---------------------------------------------------------
    def send(self, msg):
        """Send one message. Raises Temporary/Permanent/Fatal on failure."""
        try:
            refused = self.conn.send_message(msg)
            if refused:
                raise PermanentSendError(f"Recipient refused: {refused}")
        except smtplib.SMTPAuthenticationError as e:
            raise FatalSmtpError(f"Authentication failed mid-run: {e}") from e
        except smtplib.SMTPSenderRefused as e:
            raise FatalSmtpError(
                f"Sender address refused ({e.smtp_code}): check FROM_EMAIL."
            ) from e
        except smtplib.SMTPRecipientsRefused as e:
            raise PermanentSendError(f"Recipient refused: {e.recipients}") from e
        except smtplib.SMTPResponseException as e:
            code = e.smtp_code or 0
            if 400 <= code < 500:
                raise TemporarySendError(f"Temporary SMTP error {code}: {e.smtp_error}") from e
            raise PermanentSendError(f"Permanent SMTP error {code}: {e.smtp_error}") from e
        except (smtplib.SMTPServerDisconnected, socket.timeout, OSError,
                smtplib.SMTPException) as e:
            raise TemporarySendError(f"Connection problem: {e}") from e

"""
Loads all configuration from the .env file.

Nothing secret is ever hard-coded here. Your SMTP password lives only in .env,
which is excluded from Git by .gitignore.
"""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()  # reads .env from the project root


def _get(name, default=None, required=False):
    val = os.getenv(name, default)
    if required and (val is None or str(val).strip() == ""):
        raise SystemExit(
            f"Missing required setting '{name}'. Add it to your .env file "
            f"(copy .env.example to .env and fill it in)."
        )
    return val


def _get_int(name, default):
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise SystemExit(f"Setting '{name}' must be a whole number, got: {raw!r}")


@dataclass
class Config:
    # --- SMTP (Hostinger) ---
    smtp_host: str
    smtp_port: int
    smtp_security: str          # "SSL" (port 465) or "STARTTLS" (port 587)
    smtp_username: str
    smtp_password: str
    # --- Identity ---
    from_name: str
    from_email: str
    reply_to: str
    # --- Campaign / content ---
    campaign_name: str
    subject: str
    template_html: str
    template_text: str
    recipients_csv: str
    suppression_csv: str
    email_column: str
    # --- Rate limiting ---
    delay_between_emails: float
    batch_size: int
    delay_between_batches: int
    max_per_run: int
    # --- Logs ---
    send_log: str
    app_log: str

    @classmethod
    def load(cls):
        security = _get("SMTP_SECURITY", "SSL").upper()
        if security in ("SSL/TLS", "TLS"):
            security = "SSL" if _get_int("SMTP_PORT", 465) == 465 else "STARTTLS"
        if security not in ("SSL", "STARTTLS"):
            raise SystemExit("SMTP_SECURITY must be 'SSL' or 'STARTTLS'.")

        from_email = _get("FROM_EMAIL", required=True)
        reply_to = _get("REPLY_TO", "") or from_email

        return cls(
            smtp_host=_get("SMTP_HOST", "smtp.hostinger.com"),
            smtp_port=_get_int("SMTP_PORT", 465),
            smtp_security=security,
            smtp_username=_get("SMTP_USERNAME", required=True),
            smtp_password=_get("SMTP_PASSWORD", required=True),
            from_name=_get("FROM_NAME", ""),
            from_email=from_email,
            reply_to=reply_to,
            campaign_name=_get("CAMPAIGN_NAME", "default"),
            subject=_get("SUBJECT", required=True),
            template_html=_get("TEMPLATE_HTML", "templates/message.html"),
            template_text=_get("TEMPLATE_TEXT", "templates/message.txt"),
            recipients_csv=_get("RECIPIENTS_CSV", "data/recipients.csv"),
            suppression_csv=_get("SUPPRESSION_CSV", "data/suppression.csv"),
            email_column=_get("EMAIL_COLUMN", "email"),
            delay_between_emails=float(_get("DELAY_BETWEEN_EMAILS", "2")),
            batch_size=_get_int("BATCH_SIZE", 50),
            delay_between_batches=_get_int("DELAY_BETWEEN_BATCHES", 60),
            max_per_run=_get_int("MAX_PER_RUN", 200),
            send_log=_get("SEND_LOG", "logs/send_log.csv"),
            app_log=_get("APP_LOG", "logs/application.log"),
        )

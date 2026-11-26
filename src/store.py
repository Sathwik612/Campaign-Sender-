"""
Persistent state: the send log (for resume + duplicate protection) and the
suppression list.

Duplicate protection rule: a recipient is considered "already done" only if the
send log contains a SENT row for the SAME email address AND the SAME campaign.
Re-running a different campaign to the same person is allowed.
"""
import csv
import os
from datetime import datetime

SEND_LOG_FIELDS = ["timestamp", "email", "status", "error", "campaign", "message_id"]

# Statuses written to the log:
#   SENT     - server accepted the message for delivery
#   FAILED   - permanent failure or retries exhausted
#   INVALID  - malformed email address, never attempted
#   SKIPPED  - on suppression list, or already sent
#   RETRY    - a temporary failure that will be retried


def _norm(email: str) -> str:
    return (email or "").strip().lower()


def load_suppression(path: str):
    """Return a set of suppressed (lowercased) email addresses."""
    suppressed = set()
    if not path or not os.path.exists(path):
        return suppressed
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        for raw in reader:
            if not raw:
                continue
            cell = raw[0].strip()
            if not cell or _norm(cell) in ("email", "e-mail", "email address"):
                continue
            suppressed.add(_norm(cell))
    return suppressed


class SendLog:
    def __init__(self, path: str):
        self.path = path
        self._sent_keys = set()   # (email_lower, campaign) already SENT
        self._ensure_file()
        self._load()

    def _ensure_file(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        if not os.path.exists(self.path):
            with open(self.path, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(SEND_LOG_FIELDS)

    def _load(self):
        with open(self.path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row.get("status") == "SENT":
                    self._sent_keys.add((_norm(row.get("email")), row.get("campaign")))

    def already_sent(self, email: str, campaign: str) -> bool:
        return (_norm(email), campaign) in self._sent_keys

    def record(self, email, status, campaign, error="", message_id=""):
        with open(self.path, "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                datetime.now().isoformat(timespec="seconds"),
                email, status, error, campaign, message_id,
            ])
        if status == "SENT":
            self._sent_keys.add((_norm(email), campaign))

    def summary_counts(self, campaign: str):
        """Count rows per status for a campaign (for --status)."""
        counts = {}
        with open(self.path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row.get("campaign") != campaign:
                    continue
                counts[row.get("status")] = counts.get(row.get("status"), 0) + 1
        return counts

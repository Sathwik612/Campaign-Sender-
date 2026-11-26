"""
Bulk email sender for Hostinger SMTP.

Usage (run from the project folder with your virtual environment active):

    python main.py --dry-run
    python main.py --test-email you@example.com
    python main.py --status
    python main.py                 # real send (asks you to type SEND)

The real send automatically resumes: anyone already marked SENT for this
campaign in logs/send_log.csv is skipped, so stopping and restarting is safe.
"""
import argparse
import csv
import logging
import os
import re
import sys
import time

from config import Config
from src import templating
from src.emailer import (SmtpSender, FatalSmtpError,
                         PermanentSendError, TemporarySendError)
from src.store import SendLog, load_suppression

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RETRY_BACKOFF = [5, 30, 120]  # seconds between retry attempts for temp errors


# --------------------------------------------------------------------------
# Loading helpers
# --------------------------------------------------------------------------
def read_text_file(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_recipients(path, email_column):
    if not os.path.exists(path):
        raise SystemExit(f"Recipient file not found: {path}")
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise SystemExit(f"{path} appears to be empty.")
        # tolerate a differently-cased email header
        header_map = {templating.slug(h): h for h in reader.fieldnames}
        if templating.slug(email_column) not in header_map:
            raise SystemExit(
                f"Could not find an email column named '{email_column}'. "
                f"Columns present: {', '.join(reader.fieldnames)}. "
                f"Set EMAIL_COLUMN in .env to the correct header."
            )
        actual_email_col = header_map[templating.slug(email_column)]
        for row in reader:
            row["_email"] = (row.get(actual_email_col) or "").strip()
            rows.append(row)
    return rows, reader.fieldnames


def setup_logging(app_log):
    os.makedirs(os.path.dirname(app_log) or ".", exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(app_log, encoding="utf-8")],
    )
    return logging.getLogger("sender")


# --------------------------------------------------------------------------
# Classification of recipients before sending
# --------------------------------------------------------------------------
def classify(recipients, cfg, suppression, send_log, subject_tpl, text_tpl, html_tpl):
    """Split recipients into categories and detect problems."""
    seen = set()
    buckets = {
        "to_send": [], "invalid": [], "suppressed": [],
        "already_sent": [], "duplicate": [], "missing_vars": [],
    }
    for row in recipients:
        email = row["_email"]
        key = email.lower()
        if not EMAIL_RE.match(email):
            buckets["invalid"].append(email or "(blank)")
            continue
        if key in seen:
            buckets["duplicate"].append(email)
            continue
        seen.add(key)
        if key in suppression:
            buckets["suppressed"].append(email)
            continue
        if send_log.already_sent(email, cfg.campaign_name):
            buckets["already_sent"].append(email)
            continue
        # check personalization completeness
        _, m1 = templating.render(subject_tpl, row)
        _, m2 = templating.render(text_tpl or "", row)
        _, m3 = templating.render(html_tpl or "", row)
        missing = m1 | m2 | m3
        if missing:
            buckets["missing_vars"].append((email, sorted(missing)))
            continue
        buckets["to_send"].append(row)
    return buckets


def human_duration(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def estimated_duration(count, cfg):
    if count <= 0:
        return 0
    per_email = cfg.delay_between_emails
    batches = max(0, (count - 1) // cfg.batch_size)
    return count * per_email + batches * cfg.delay_between_batches


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------
def print_preflight(cfg, buckets):
    to_send = buckets["to_send"]
    capped = min(len(to_send), cfg.max_per_run)
    print("\n" + "=" * 52)
    print("PREFLIGHT CHECK")
    print("=" * 52)
    print(f"Campaign:            {cfg.campaign_name}")
    print(f"Subject:             {cfg.subject}")
    print(f"From:                {cfg.from_name} <{cfg.from_email}>")
    print(f"Reply-To:            {cfg.reply_to}")
    print(f"SMTP:                {cfg.smtp_host}:{cfg.smtp_port} ({cfg.smtp_security})")
    print("-" * 52)
    total = sum(len(v) for v in buckets.values())
    print(f"Recipients in file:  {total}")
    print(f"Valid & ready:       {len(to_send)}")
    print(f"Invalid addresses:   {len(buckets['invalid'])}")
    print(f"Duplicates in file:  {len(buckets['duplicate'])}")
    print(f"On suppression list: {len(buckets['suppressed'])}")
    print(f"Already sent:        {len(buckets['already_sent'])}")
    print(f"Missing variables:   {len(buckets['missing_vars'])}")
    print("-" * 52)
    print(f"Rate limit:          {cfg.delay_between_emails}s/email, "
          f"batches of {cfg.batch_size}, {cfg.delay_between_batches}s between")
    print(f"Max this run:        {cfg.max_per_run}")
    print(f"Will send now:       {capped}"
          + ("" if capped == len(to_send) else f"  (capped; {len(to_send) - capped} wait for next run)"))
    print(f"Estimated duration:  {human_duration(estimated_duration(capped, cfg))}")
    print("=" * 52)

    if buckets["invalid"]:
        print("\nInvalid addresses (not sent):")
        for e in buckets["invalid"][:20]:
            print(f"  - {e}")
        if len(buckets["invalid"]) > 20:
            print(f"  ... and {len(buckets['invalid']) - 20} more")
    if buckets["missing_vars"]:
        print("\nRecipients skipped for missing personalization data:")
        for e, miss in buckets["missing_vars"][:20]:
            print(f"  - {e}: missing {', '.join(miss)}")
        if len(buckets["missing_vars"]) > 20:
            print(f"  ... and {len(buckets['missing_vars']) - 20} more")


def render_sample(row, cfg, subject_tpl, text_tpl, html_tpl):
    subject, _ = templating.render(subject_tpl, row)
    text, _ = templating.render(text_tpl or "", row)
    html, _ = templating.render(html_tpl or "", row)
    print("\n--- SAMPLE EMAIL ---")
    print(f"To:      {row['_email']}")
    print(f"Subject: {subject}")
    print("--- text body ---")
    print((text or "(none)")[:1200])
    if html:
        print("--- html body (first 800 chars) ---")
        print(html[:800])
    print("--- end sample ---")


# --------------------------------------------------------------------------
# The actual send loop
# --------------------------------------------------------------------------
def run_send(cfg, to_send, send_log, log, subject_tpl, text_tpl, html_tpl):
    sender = SmtpSender(cfg)
    queue = to_send[:cfg.max_per_run]
    total = len(queue)
    sent = failed = 0
    start = time.time()

    try:
        sender.connect()
    except FatalSmtpError as e:
        print(f"\nFATAL: {e}")
        log.error("Fatal on connect: %s", e)
        return
    except TemporarySendError as e:
        print(f"\nCould not establish initial connection: {e}")
        log.error("Initial connect failed: %s", e)
        return

    for i, row in enumerate(queue, start=1):
        email = row["_email"]
        subject, _ = templating.render(subject_tpl, row)
        text, _ = templating.render(text_tpl or "", row)
        html, _ = templating.render(html_tpl or "", row)
        if not text and html:
            text = templating.html_to_text(html)

        msg, message_id = sender.build_message(email, subject, text, html)

        elapsed = time.time() - start
        rate = sent / elapsed if elapsed > 0 and sent else 0
        eta = (total - i) / rate if rate else 0
        sys.stdout.write(
            f"\r[{i}/{total}] sent={sent} failed={failed} "
            f"| elapsed {human_duration(elapsed)} "
            f"| ETA {human_duration(eta) if eta else '--'} "
            f"| {email[:40]:<40}"
        )
        sys.stdout.flush()

        status = _send_with_retries(sender, msg, email, log)

        if status == "SENT":
            sent += 1
            send_log.record(email, "SENT", cfg.campaign_name, message_id=message_id)
            log.info("SENT %s id=%s", email, message_id)
        elif status == "FATAL":
            send_log.record(email, "RETRY", cfg.campaign_name, error="fatal, run aborted")
            print("\nAborting run due to a fatal SMTP error (see above).")
            break
        else:
            failed += 1
            send_log.record(email, "FAILED", cfg.campaign_name, error=status)
            log.warning("FAILED %s: %s", email, status)

        # rate limiting
        if i < total:
            time.sleep(cfg.delay_between_emails)
            if i % cfg.batch_size == 0:
                sys.stdout.write(f"\n-- batch of {cfg.batch_size} done, "
                                 f"pausing {cfg.delay_between_batches}s --\n")
                sys.stdout.flush()
                time.sleep(cfg.delay_between_batches)

    sender.close()
    print(f"\n\nRun complete. Sent: {sent}  Failed: {failed}  "
          f"(this run, campaign '{cfg.campaign_name}')")
    print(f"Log: {cfg.send_log}")


def _send_with_retries(sender, msg, email, log):
    """Return 'SENT', 'FATAL', or an error string."""
    for attempt in range(len(RETRY_BACKOFF) + 1):
        try:
            sender.ensure_connected()
            sender.send(msg)
            return "SENT"
        except FatalSmtpError as e:
            print(f"\nFATAL: {e}")
            log.error("Fatal: %s", e)
            return "FATAL"
        except PermanentSendError as e:
            return f"permanent: {e}"
        except TemporarySendError as e:
            if attempt < len(RETRY_BACKOFF):
                wait = RETRY_BACKOFF[attempt]
                log.info("Temporary error for %s, retry in %ss: %s", email, wait, e)
                time.sleep(wait)
                try:
                    sender.connect()
                except (FatalSmtpError, TemporarySendError):
                    pass
                continue
            return f"temporary (retries exhausted): {e}"
    return "unknown"


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Hostinger bulk email sender")
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate everything and render samples; send nothing.")
    parser.add_argument("--test-email", metavar="ADDRESS",
                        help="Send one rendered sample to this address, then stop.")
    parser.add_argument("--status", action="store_true",
                        help="Show how many are already sent/failed for this campaign.")
    parser.add_argument("--campaign", help="Override CAMPAIGN_NAME from .env.")
    parser.add_argument("--yes", action="store_true",
                        help="Skip the typed SEND confirmation (use with care).")
    args = parser.parse_args()

    cfg = Config.load()
    if args.campaign:
        cfg.campaign_name = args.campaign
    log = setup_logging(cfg.app_log)

    subject_tpl = cfg.subject
    html_tpl = read_text_file(cfg.template_html)
    text_tpl = read_text_file(cfg.template_text)
    if not html_tpl and not text_tpl:
        raise SystemExit(
            f"No message template found. Create {cfg.template_html} and/or "
            f"{cfg.template_text}."
        )

    send_log = SendLog(cfg.send_log)

    if args.status:
        counts = send_log.summary_counts(cfg.campaign_name)
        print(f"\nStatus for campaign '{cfg.campaign_name}':")
        if not counts:
            print("  No sends recorded yet.")
        for status, n in sorted(counts.items()):
            print(f"  {status:<9} {n}")
        return

    recipients, _ = load_recipients(cfg.recipients_csv, cfg.email_column)
    suppression = load_suppression(cfg.suppression_csv)
    buckets = classify(recipients, cfg, suppression, send_log,
                       subject_tpl, text_tpl, html_tpl)

    # --- test-email: send one sample and exit ---
    if args.test_email:
        if not EMAIL_RE.match(args.test_email):
            raise SystemExit(f"--test-email address looks invalid: {args.test_email}")
        sample_row = (buckets["to_send"][0] if buckets["to_send"]
                      else (recipients[0] if recipients else {}))
        sample_row = dict(sample_row)
        sample_row["_email"] = args.test_email
        print(f"Sending ONE test email to {args.test_email} ...")
        sender = SmtpSender(cfg)
        try:
            sender.connect()
            subject, _ = templating.render(subject_tpl, sample_row)
            text, _ = templating.render(text_tpl or "", sample_row)
            html, _ = templating.render(html_tpl or "", sample_row)
            if not text and html:
                text = templating.html_to_text(html)
            msg, mid = sender.build_message(args.test_email, subject, text, html)
            sender.send(msg)
            sender.close()
            print(f"Test email sent (Message-ID {mid}). Check that inbox.")
        except (FatalSmtpError, PermanentSendError, TemporarySendError) as e:
            print(f"Test send failed: {e}")
        return

    print_preflight(cfg, buckets)

    # --- dry-run: show samples and stop ---
    if args.dry_run:
        if buckets["to_send"]:
            render_sample(buckets["to_send"][0], cfg, subject_tpl, text_tpl, html_tpl)
        print("\nDry run only. Nothing was sent.")
        return

    if not buckets["to_send"]:
        print("\nNothing to send. Exiting.")
        return

    # --- real send: require explicit confirmation ---
    if not args.yes:
        print("\nType SEND to begin (anything else cancels): ", end="")
        if input().strip() != "SEND":
            print("Cancelled.")
            return

    run_send(cfg, buckets["to_send"], send_log, log,
             subject_tpl, text_tpl, html_tpl)


if __name__ == "__main__":
    main()

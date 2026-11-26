# Hostinger Bulk Email Sender

A small, resumable Python tool that sends a personalized message to a list of
recipients through your own Hostinger SMTP mailbox. It keeps a send log so you
can stop and restart without sending anyone twice, throttles sending so your
mailbox doesn't get blocked, and has a dry-run and a single test-send so you can
check everything before a real run.

> **Before a real send, know your Hostinger limit.** Hostinger caps outgoing
> mail per mailbox (often 100/day on free bundled email, 1,000/day on Business
> Starter, 3,000/day on higher tiers; cPanel plans ~200/hour, 2,400/day). Check
> yours in hPanel → **Emails → Mailboxes → View limits** and set `MAX_PER_RUN`
> to that number. For lists bigger than the daily cap, run once per day — the
> tool resumes automatically. Hostinger also limits bounces, so clean your list;
> too many dead addresses can get the mailbox blocked.

---

## 1. Install Python
Install Python 3.9+ from https://www.python.org/downloads/ (tick **"Add Python
to PATH"** during install). Confirm in a terminal:
```
python --version
```

## 2. Open the folder in VS Code and create a virtual environment
Open this `email_sender` folder in VS Code, then in the VS Code terminal
(PowerShell):
```
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```
If PowerShell blocks activation, run once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then activate again.

## 3. Install dependencies
```
pip install -r requirements.txt
```

## 4. Create your .env
Copy the example and edit it:
```
copy .env.example .env
```
Open `.env` and fill in:
- `SMTP_USERNAME` = your full mailbox address (e.g. `you@yourdomain.com`)
- `SMTP_PASSWORD` = your **mailbox** password (the one set when the mailbox was
  created — **not** your Hostinger dashboard login, and your account 2FA does not
  affect this)
- `FROM_NAME`, `FROM_EMAIL`, and `SUBJECT`

`.env` is git-ignored and must never be committed.

## 5. SMTP settings
Defaults are already correct for Hostinger: `smtp.hostinger.com`, port `465`,
`SSL`. If port 465 gives encryption errors, switch to port `587` with
`SMTP_SECURITY=STARTTLS`.

## 6. Add your recipients
Replace `data/recipients.csv` with your list. It must have a header row and a
column of email addresses. If that column isn't named `email`, set
`EMAIL_COLUMN` in `.env` to its exact header. Every other column is available as
a personalization variable.

## 7. Add your email template
Put your HTML in `templates/message.html` and (ideally) a plain-text version in
`templates/message.txt`. If you only supply HTML, a basic text version is
generated automatically, but a hand-written one reads better. Your HTML is sent
as-is — styles, buttons, links, and signature are preserved.

## 8. Personalization variables
Use double-curly tokens whose names are your CSV headers:
```
Hi {{first_name}}, your school {{school}} in {{district}} ...
```
Matching is loose: `{{first_name}}` matches a column called `First Name`,
`first_name`, or `FIRST_NAME`; `{{school_district}}` matches `School District`.
If a token has no matching column, or a recipient's value is blank, that
recipient is **skipped and reported** — the tool never inserts wrong or empty
data. Subject lines support variables too.

## 9. Dry run (sends nothing)
```
python main.py --dry-run
```
Validates the CSV and addresses, checks every variable, reports duplicates /
invalid / suppressed / already-sent counts, and prints a rendered sample.

## 10. Send one test email
```
python main.py --test-email you@example.com
```
Renders a real sample (using your first recipient's data) and sends it only to
that address so you can see exactly what recipients will get.

## 11. Start the campaign
```
python main.py
```
Review the preflight summary, then type `SEND` to begin. It sends up to
`MAX_PER_RUN`, respecting your delays and batch pauses, showing live progress.

## 12. Pausing / stopping
Press `Ctrl+C` at any time. Anyone already sent is recorded in the log.

## 13. Resuming
Just run `python main.py` again. Recipients with a `SENT` record for this
campaign are skipped automatically; it continues with the rest.

## 14. Reading logs
- `logs/send_log.csv` — one row per recipient attempt (timestamp, email, status,
  error, campaign, message_id). Opens cleanly in Excel. Statuses: `SENT`,
  `FAILED`, `INVALID`, `SKIPPED`, `RETRY`.
- `logs/application.log` — detailed run log for troubleshooting.
- Quick summary: `python main.py --status`

## 15. A second campaign
Change `CAMPAIGN_NAME` in `.env` (or pass `--campaign othername`), point
`SUBJECT` / templates / `RECIPIENTS_CSV` at the new content, and run. Dedup is
tracked per campaign, so the same person can receive a different campaign later.

## 16. Troubleshooting SMTP errors
- **Authentication failed** → wrong username or you used the account password
  instead of the mailbox password. Reset the mailbox password in hPanel if unsure.
- **Connection fails immediately** → wrong port/encryption. Use 465+SSL or
  587+STARTTLS.
- **Sudden handshake failure that used to work** → Hostinger dropped TLS 1.0/1.1
  (March 2026); modern Python uses TLS 1.2+ automatically, so update Python.
- **Sending stops / gets rejected after a while** → you hit the mailbox's
  daily/hourly limit, or too many bounces. Lower `MAX_PER_RUN`, slow the rate,
  clean the list, and continue the next day (it resumes).
- **Lands in spam** → set up SPF, DKIM, and DMARC for your domain in hPanel.

## 17. Git / GitHub security
`.gitignore` already excludes `.env`, logs, and your recipient CSV. Never commit
`.env` or real recipient data. Verify before pushing:
```
git status
```
`.env` should **not** appear. Only `.env.example` (with placeholders) is tracked.

---

## Tests
```
python -m unittest -v
```
No real emails are sent; the SMTP client is mocked. Tests cover variable
replacement, missing-variable detection, invalid-email detection, duplicate
detection, suppression, the send log, and resume behavior.

## Compliance note
This tool supports a suppression list and preserves honest sender headers, but it
makes no legal judgment about your campaign. Rules like unsubscribe handling, a
physical mailing address, and consent depend on your jurisdiction, your audience,
and your provider's terms — verify what applies to you before sending.

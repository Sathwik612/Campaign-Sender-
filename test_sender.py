"""
Tests for the core logic. No real emails are ever sent: the SMTP client is
replaced with a fake. Run with:  python -m unittest -v
"""
import os
import tempfile
import unittest

from src import templating
from src.store import SendLog, load_suppression
import main


class TemplatingTests(unittest.TestCase):
    def test_basic_replacement(self):
        out, missing = templating.render("Hi {{first_name}}", {"first_name": "John"})
        self.assertEqual(out, "Hi John")
        self.assertEqual(missing, set())

    def test_loose_header_matching(self):
        # template uses {{school_district}}, CSV header is "School District"
        out, missing = templating.render("{{school_district}}",
                                         {"School District": "Example"})
        self.assertEqual(out, "Example")
        self.assertFalse(missing)

    def test_missing_variable_is_reported_not_guessed(self):
        out, missing = templating.render("Hi {{first_name}}", {"email": "a@b.com"})
        self.assertIn("first_name", missing)
        self.assertEqual(out, "Hi {{first_name}}")  # placeholder left intact

    def test_blank_value_counts_as_missing(self):
        out, missing = templating.render("Hi {{first_name}}", {"first_name": "  "})
        self.assertIn("first_name", missing)

    def test_html_not_broken_by_rendering(self):
        tpl = '<a href="https://x.com" style="color:#09f">Hi {{name}}</a>'
        out, _ = templating.render(tpl, {"name": "Jo"})
        self.assertIn('href="https://x.com"', out)
        self.assertIn("color:#09f", out)

    def test_extract_variables(self):
        self.assertEqual(templating.extract_variables("{{a}} {{ b }}"), {"a", "b"})

    def test_html_to_text(self):
        self.assertIn("Hi Jo", templating.html_to_text("<p>Hi Jo</p>"))


class ValidationTests(unittest.TestCase):
    def test_valid_and_invalid_emails(self):
        self.assertTrue(main.EMAIL_RE.match("a@b.com"))
        self.assertFalse(main.EMAIL_RE.match("not-an-email"))
        self.assertFalse(main.EMAIL_RE.match("a@b"))
        self.assertFalse(main.EMAIL_RE.match(""))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.log_path = os.path.join(self.tmp, "send_log.csv")

    def test_send_log_dedup_and_resume(self):
        log = SendLog(self.log_path)
        self.assertFalse(log.already_sent("a@b.com", "camp1"))
        log.record("a@b.com", "SENT", "camp1", message_id="<1>")
        self.assertTrue(log.already_sent("a@b.com", "camp1"))
        # different campaign to same person is still allowed
        self.assertFalse(log.already_sent("a@b.com", "camp2"))
        # resume: a fresh SendLog reads the persisted history
        log2 = SendLog(self.log_path)
        self.assertTrue(log2.already_sent("a@b.com", "camp1"))

    def test_suppression_loading(self):
        path = os.path.join(self.tmp, "supp.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write("email\nBlocked@Example.com\n")
        supp = load_suppression(path)
        self.assertIn("blocked@example.com", supp)  # normalized to lowercase


class ClassifyTests(unittest.TestCase):
    class _Cfg:
        campaign_name = "c1"
        max_per_run = 100
        delay_between_emails = 0
        batch_size = 50
        delay_between_batches = 0

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.log = SendLog(os.path.join(self.tmp, "log.csv"))

    def test_classification_buckets(self):
        recipients = [
            {"_email": "good@example.com", "first_name": "A"},
            {"_email": "good@example.com", "first_name": "A"},   # duplicate
            {"_email": "bad-email", "first_name": "B"},          # invalid
            {"_email": "supp@example.com", "first_name": "C"},   # suppressed
            {"_email": "nomissing@example.com"},                 # missing var
        ]
        suppression = {"supp@example.com"}
        buckets = main.classify(
            recipients, self._Cfg, suppression, self.log,
            subject_tpl="Hi {{first_name}}", text_tpl="Hello {{first_name}}",
            html_tpl=None,
        )
        self.assertEqual(len(buckets["to_send"]), 1)
        self.assertEqual(len(buckets["duplicate"]), 1)
        self.assertEqual(len(buckets["invalid"]), 1)
        self.assertEqual(len(buckets["suppressed"]), 1)
        self.assertEqual(len(buckets["missing_vars"]), 1)

    def test_already_sent_excluded(self):
        self.log.record("done@example.com", "SENT", "c1")
        recipients = [{"_email": "done@example.com", "first_name": "X"}]
        buckets = main.classify(
            recipients, self._Cfg, set(), self.log,
            subject_tpl="Hi {{first_name}}", text_tpl="x", html_tpl=None,
        )
        self.assertEqual(len(buckets["to_send"]), 0)
        self.assertEqual(len(buckets["already_sent"]), 1)


if __name__ == "__main__":
    unittest.main()

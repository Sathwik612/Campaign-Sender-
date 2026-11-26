"""
Safe template rendering.

Variable syntax in your templates and subject is:  {{ column_name }}

Matching is forgiving about your CSV header style. A token like {{first_name}}
will match a CSV column named "first_name", "First Name", "FIRST_NAME", etc.,
because both sides are normalized to a lowercase "slug" (spaces and punctuation
become underscores). So "School District" -> {{school_district}} and
"Quote #" -> {{quote_}} (trailing junk is stripped to underscores).

Key safety rule: if a template variable has no matching column, OR the value for
this recipient is blank, the variable is reported as MISSING and the email is NOT
rendered/sent for that recipient. We never silently substitute wrong or empty data.
"""
import html
import re

_VAR_PATTERN = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_TAG_PATTERN = re.compile(r"<[^>]+>")
_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def slug(name: str) -> str:
    """Normalize a column name or variable token to a comparable key."""
    return _SLUG_STRIP.sub("_", str(name).strip().lower()).strip("_")


def extract_variables(template: str):
    """Return the set of variable tokens used in a template, as written."""
    return {m.strip() for m in _VAR_PATTERN.findall(template or "")}


def build_lookup(row: dict):
    """Map every column of a recipient row to several comparable key forms."""
    lookup = {}
    for key, value in row.items():
        if key is None:
            continue
        for form in (key, key.strip(), key.strip().lower(), slug(key)):
            lookup.setdefault(form, value)
    return lookup


def render(template: str, row: dict):
    """
    Render a template against one recipient row.

    Returns (rendered_text, missing_variables).
    If missing_variables is non-empty, rendered_text still has the original
    {{placeholders}} left in place for those vars so nothing wrong is injected.
    """
    if template is None:
        return "", set()

    lookup = build_lookup(row)
    missing = set()

    def replace(match):
        token = match.group(1).strip()
        for form in (token, token.strip().lower(), slug(token)):
            if form in lookup:
                value = lookup[form]
                if value is None or str(value).strip() == "":
                    missing.add(token)
                    return match.group(0)  # leave placeholder, flag as missing
                return str(value)
        missing.add(token)
        return match.group(0)

    rendered = _VAR_PATTERN.sub(replace, template)
    return rendered, missing


def html_to_text(html_body: str) -> str:
    """
    Very small HTML -> plain-text fallback, used only if you don't supply a
    message.txt. It is deliberately simple; provide your own .txt for quality.
    """
    if not html_body:
        return ""
    text = re.sub(r"(?i)<br\s*/?>", "\n", html_body)
    text = re.sub(r"(?i)</p>", "\n\n", text)
    text = re.sub(r"(?i)</div>", "\n", text)
    text = _TAG_PATTERN.sub("", text)
    text = html.unescape(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

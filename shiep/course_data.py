"""Read registrar HTML and JavaScript data without evaluating code."""

import json
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from shiep.config import ConfigError, identifier


class ProfileParser(HTMLParser):
    """The index lists a heading and an election link for each available table."""

    def __init__(self):
        super().__init__()
        self.profiles = {}
        self.heading = ""
        self.in_heading = False

    def handle_starttag(self, tag, attrs):
        if tag == "h2":
            self.heading = ""
            self.in_heading = True
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            try:
                params = parse_qs(urlsplit(href).query)
                values = params.get("electionProfile.id", [])
                if len(values) == 1:
                    pid = identifier(values[0])
                    self.profiles.setdefault(pid, " ".join(self.heading.split()))
            except (ValueError, ConfigError):
                return

    def handle_data(self, data):
        if self.in_heading:
            self.heading += data

    def handle_endtag(self, tag):
        if tag == "h2":
            self.in_heading = False


def parse_profiles(text):
    parser = ProfileParser()
    parser.feed(text)
    parser.close()
    return [{"profileId": pid, "name": name} for pid, name in parser.profiles.items()]


class TermParser(HTMLParser):
    """Read only the two seat-count parameters from the table's script URL."""

    term = None

    def handle_starttag(self, tag, attrs):
        if tag != "script":
            return
        attrs = dict(attrs)
        if attrs.get("id") != "qr_script":
            return
        try:
            params = parse_qs(urlsplit(attrs.get("src") or "").query, keep_blank_values=True)
            project, = params["projectId"]
            semester, = params["semesterId"]
            self.term = {"projectId": identifier(project), "semesterId": identifier(semester)}
        except (KeyError, ValueError, ConfigError):
            return


def parse_term(text):
    if "qr_script" not in text:
        return None
    parser = TermParser()
    parser.feed(text)
    parser.close()
    return parser.term


def fix_nonstandard_json(data_str: str) -> str:
    """
    Normalize JSON-like JS object literals into valid JSON.
    Scan character by character, distinguishing "inside strings" from "structure":
      - String contents are preserved verbatim (single quotes unified to double quotes,
        inner double quotes escaped), so apostrophes, commas, colons in values are not broken;
      - Only bare identifiers in "key position" get quotes added;
      - Bare values like true/false/null/numbers are preserved as-is.
    """
    out = []
    i = 0
    n = len(data_str)
    stack = []  # Track containing container: '{' or '['
    expect_key = False  # Whether current position expects an object key

    while i < n:
        c = data_str[i]

        # String literal: copy verbatim, unify quote style
        if c == '"' or c == "'":
            quote = c
            out.append('"')
            i += 1
            while i < n:
                ch = data_str[i]
                if ch == "\\" and i + 1 < n:  # Preserve escape sequence
                    if data_str[i + 1] != "'":
                        out.append(ch)
                    out.append(data_str[i + 1])
                    i += 2
                    continue
                if ch == quote:  # Hit matching closing quote
                    i += 1
                    break
                if ch == '"':  # Bare double quote inside single-quoted string -> escape
                    out.append('\\"')
                    i += 1
                    continue
                out.append(ch)
                i += 1
            out.append('"')
            expect_key = False
            continue

        if c == "{":
            stack.append("{")
            out.append(c)
            expect_key = True
            i += 1
            continue
        if c == "[":
            stack.append("[")
            out.append(c)
            expect_key = False
            i += 1
            continue
        if c == "}" or c == "]":
            if stack:
                stack.pop()
            out.append(c)
            expect_key = False
            i += 1
            continue
        if c == ",":
            out.append(c)
            expect_key = bool(stack) and stack[-1] == "{"
            i += 1
            continue
        if c == ":":
            out.append(c)
            expect_key = False
            i += 1
            continue
        if c.isspace():
            out.append(c)
            i += 1
            continue

        # Bare identifier in key position -> add quotes
        if expect_key and (c.isalnum() or c == "_"):
            j = i
            while j < n and (data_str[j].isalnum() or data_str[j] == "_"):
                j += 1
            out.append('"' + data_str[i:j] + '"')
            i = j
            expect_key = False
            continue

        # Other bare values (numbers / true / false / null) preserved as-is
        out.append(c)
        i += 1

    return "".join(out)


def parse_course_json(text: str, container: type):
    """Read a literal or a JS assignment, ignoring any script after the data."""
    start = "[" if container is list else "{"
    if container is list:
        match = re.search(r"\blessonJSONs\s*=\s*(?=\[)", text)
        if match:
            text = text[match.end() :]
    text = text[text.index(start) :]
    try:
        data, _ = json.JSONDecoder().raw_decode(text)
    except json.JSONDecodeError:
        data, _ = json.JSONDecoder().raw_decode(fix_nonstandard_json(text))
    rows = data if container is list else data.values()
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError("Unexpected course data")
    return data


def profile_ids(user: dict) -> list[str]:
    ids = (table.get("profileId") for table in user.get("tables", []))
    return list(dict.fromkeys(str(pid) for pid in ids if pid is not None and str(pid)))


def seat_counts(records: dict) -> dict:
    def number(value):
        value = str(value).strip()
        return int(value) if value.isdecimal() and len(value) <= 10 else None

    return {
        course_id: {"enrolled": number(record.get("sc")), "limit": number(record.get("lc"))}
        for course_id, record in records.items()
    }


def course_info(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "no": str(row.get("no", "")),
        "name": str(row.get("name", "")),
        "credits": row.get("credits"),
        "type": str(row.get("courseTypeName", "")),
        "teacher": str(row.get("teachers", "")),
    }


def filter_courses(courses, keyword):
    key, sep, value = keyword.partition("=")
    field = key.strip().casefold() if sep else "name"
    if field == "profileid":
        field = "profileId"
    term = (value if sep else keyword).strip().casefold()
    return [course for course in courses if term in str(course.get(field, "")).casefold()]

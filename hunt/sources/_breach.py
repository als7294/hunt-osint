"""Shared rules for the breach-lookup sources (leakcheck, xposedornot, hudsonrock, ahmia): plumbing, not a source.

A breach lookup is a lead to confirm, never proof: every hit is a "breach" clue that says where it came from. Hunt never
keeps a password, a hash, a security answer, a government ID or payment data: scrub() keeps only the fields on KEEP, so a
field a service adds later is dropped until someone reads it and lists it here. Hunt never downloads a dump and never
opens a .onion page or a forum behind Tor: each source asks one lookup API (or Ahmia's clearnet index) and keeps its answer.
"""

import re

# Identifiers and record facts a breach record may bring into a case. Everything else is dropped at the parser.
KEEP = {"email", "emails", "username", "usernames", "login", "name", "first_name", "middle_name", "last_name", "full_name",
        "profile_name", "phone", "phones", "dob", "address", "city", "state", "zip", "country", "company_name", "gender",
        # what the record is: the breach, its date and the kinds of data it held (names of kinds, never their values)
        "breach", "breach_date", "domain", "exposed", "description", "records", "verified",
        # an infostealer log (Hudson Rock): when, the computer's name (it carries the Windows user name), its system,
        # and the logins it held, masked by the service itself
        "date_compromised", "computer_name", "operating_system", "top_logins", "stealer_family", "user_services"}
MAX = 60  # hits kept per lookup: a common word or a test address sits in hundreds
SECRET = re.compile(r"pass|hash|salt|secret|answer|question|token|card|cvv|iban|ssn|social", re.I)


def scrub(record: dict) -> dict:
    """Only the KEEP fields of a breach record, empty ones dropped. A secret-looking key never passes, even if listed."""
    return {k: v for k, v in record.items() if k in KEEP and not SECRET.search(k) and v not in (None, "", [], {})}


def clue(url: str, quote: str) -> dict:
    """A breach hit as a clue: where it came from, said plainly; weighed in match.CLUE_BITS["breach"], a lead only."""
    return {"type": "breach", "url": url, "quote": quote[:200]}


def site_url(name: str) -> str | None:
    """The breached site's homepage when the breach is named by its domain ('Duolingo.com'), else None."""
    n = name.strip().lower()
    return f"https://{n}" if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", n) else None


def year(date: str) -> str:
    """'2023-08' / '2023-08-01T…' → '2023'; '' when the service gives no date."""
    return m[0] if (m := re.match(r"(19|20)\d\d", str(date or ""))) else ""

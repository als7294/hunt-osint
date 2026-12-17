"""The front door when Hunt is reached from outside this computer.

Set HUNT_PUBLIC_HOST (e.g. example.com) and a web server there can proxy to Hunt. On that host the sign-in link is
replaced by a 4-digit PIN (HUNT_PIN in HUNT_HOME/keys.env): the right PIN opens Hunt on that browser for 30 days.
Five wrong tries from one address lock that address for 15 minutes; 30 wrong tries from anywhere lock the door for
everyone for 15 minutes. Without the door cookie every other address answers 404, so nothing says Hunt is there.
Changing the PIN signs every browser out. The page and its form: hunt/api2/pin.py.
"""

import hashlib
import hmac
import os
import secrets
import time

from . import keys
from .case import HOME

HOST = os.environ.get("HUNT_PUBLIC_HOST", "").strip().lower()
COOKIE, DAYS = "hunt_door", 30
TRIES, ALL, LOCK = 5, 30, 15 * 60
OPEN = ("/hunt", "/hunt/", "/hunt/pin")  # the PIN page and its form: reachable without the cookie
_wrong: dict[str, list[float]] = {}  # address -> when each wrong try was made ("" = everyone)


def pin() -> str:
    return (os.environ.get("HUNT_PIN") or keys._saved().get("HUNT_PIN") or "").strip()


def _key() -> bytes:
    f = HOME / "door.key"
    if not f.exists():
        HOME.mkdir(parents=True, exist_ok=True)
        f.write_bytes(secrets.token_bytes(32))
        f.chmod(0o600)
    return f.read_bytes() + hashlib.sha256(pin().encode()).digest()


def _sign(expires: str) -> str:
    return hmac.new(_key(), expires.encode(), "sha256").hexdigest()


def issue() -> str:
    expires = str(int(time.time()) + DAYS * 86400)
    return f"{expires}.{_sign(expires)}"


def valid(cookie: str) -> bool:
    expires, _, sig = (cookie or "").partition(".")
    return bool(pin()) and expires.isdigit() and int(expires) > time.time() and hmac.compare_digest(sig, _sign(expires))


def locked(address: str) -> int:
    """Seconds until this address may try again (0: it may now)."""
    now, left = time.time(), 0
    for who, most in ((address, TRIES), ("", ALL)):
        tries = _wrong[who] = [t for t in _wrong.get(who, []) if now - t < LOCK]
        if len(tries) >= most:
            left = max(left, int(LOCK - (now - tries[-most])) + 1)
    return left


def check(address: str, typed: str) -> bool:
    """Is `typed` the PIN? A wrong try is counted against the address and against the door."""
    right = pin()
    if right and hmac.compare_digest(typed.strip().encode(), right.encode()):
        _wrong.pop(address, None)
        return True
    for who in (address, ""):
        _wrong.setdefault(who, []).append(time.time())
    return False

"""A step that failed inside a catch-all says so once: a crash must never look like "0 found".

  hid("search._place_facts", e)   # one warning per place and error type, with the traceback, in the service log
"""

import logging

_seen: set = set()
log = logging.getLogger("hunt.hid")


def hid(where: str, e: BaseException) -> None:
    if isinstance(e, ImportError) or (where, type(e)) in _seen:  # a module that isn't here is the stub working as meant
        return
    if "no such table" in str(e):  # a case with nothing collected yet: nothing to read is the right answer
        return
    _seen.add((where, type(e)))
    log.warning("%s failed and was skipped: %s: %s", where, type(e).__name__, e, exc_info=e)


if __name__ == "__main__":
    hid("selftest", ValueError("x")); hid("selftest", ValueError("x")); hid("selftest", ImportError("y"))
    assert _seen == {("selftest", ValueError)}
    print("ok")

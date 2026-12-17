"""Clues she marked "Not right" (search.clue_off stores them in meta clues_off), for anything that adds clues: the
detective's add_clue asks is_off before re-adding one she turned off."""


def is_off(case, url: str, clue: dict) -> bool:
    """Is this clue, on the account at `url`, one she turned off? Keyed by the account, the clue's type and its words."""
    from .search import _is_off, clues_off
    return _is_off(clues_off(case), url, clue.get("type"), f"{clue.get('quote') or ''} {clue.get('url') or ''}")

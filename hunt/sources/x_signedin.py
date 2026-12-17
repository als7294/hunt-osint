"""Username → their X profile through twscrape (hunt/lookups.py), with the X sessions signed in to Hunt: the profile
X shows signed in (bio, place, links, counts, joined date, private or not). Read only: nothing here tells the person.
Without an X sign-in (or twscrape on this computer) it says so and finds nothing."""

from ..seed import Finding

NAME = "x_signedin"
KINDS = {"username"}
DEADLINE = 90
HEALTH_NOTE = "reads X with the X sign-ins in Settings → Accounts (twscrape)"


async def search(seed):
    from .. import lookups
    try:
        attrs = await lookups.x_profile(seed.value)
    except Exception as e:  # every X session paused or locked: say so, the rest of the search goes on
        return [], 0, f"X lookups paused ({type(e).__name__})"
    if attrs is None:
        st = lookups.x_status()
        return [], 0, st["message"] or lookups.NEED_X
    if not attrs:
        return [], 1, "no X account under this username"
    return [Finding(NAME, seed, "X", f"https://x.com/{attrs['username']}", attrs)], 1, "an X profile, read signed in"

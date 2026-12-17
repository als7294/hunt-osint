"""Email → the Google account behind it, through GHunt (hunt/lookups.py), when a Google sign-in is in Settings.

What it can show: the account's ID and name, its profile picture, how many public Maps reviews and photos it has, a
public calendar, the Google services it uses. Each as a plain sentence in the candidate's `facts`. Without the sign-in
(or without GHunt on this computer) it says so and finds nothing.
"""

from ..seed import Finding

NAME = "google_account"
KINDS = {"email"}
DEADLINE = 150
HEALTH_NOTE = "runs GHunt on this computer with the Google sign-in from Settings → Accounts"


async def search(seed):
    from .. import lookups
    status = lookups.google_status()
    if not status["connected"]:
        return [], 0, status["message"]
    try:
        attrs = await lookups.google_email(seed.value.strip().lower())
    except RuntimeError as e:  # Google paused this computer's lookups
        return [], 0, str(e)
    if not attrs:
        return [], 1, "no public Google account for this email"
    if attrs.get("exists_only"):  # an account with no readable profile: nothing to show as a candidate
        return [], 1, "a Google account exists for this email, but its profile can't be read"
    return [Finding(NAME, seed, "Google", attrs["maps_reviews"], attrs)], 1, \
        f"a Google account for this email ({len(attrs['facts'])} public details)"

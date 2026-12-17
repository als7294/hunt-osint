"""Every extract fact as a lead for steer's dig (detective.facts_of / worth / TOOL_FOR), so no kind is read and dropped.

    extract.leads(facts) -> [{kind, value, text, quote, url, from_kind, ...}]   kind is steer's dig kind
    extract.from_posts(posts, subject=None) -> [fact]   what an account's own posts say: transcripts, slide text,
                                                         comments, plates and shop signs in its photos, vehicles, routines

Steer's kinds and their dig: email/phone (email and people sources), handle/tagged (open the account, search the
handle), link (read the site), employer/school (name + employer search), relative (family: search the name, look for
them among friends), city (a place check), hometown (a lead, never a rule-out), nickname (search), birthday (a check),
venue (a place the person goes: search it with the town, look for check-ins), vehicle (a check across accounts: the
same make, model, colour or plate on two accounts; ai's bike link).

Dropped on purpose (describe-only observations, not digs): activity, date, age, degree, highlight, job_title,
funeral_home, text_in_image other than plates and business names, places someone else lives (role relative) and bare
mentions. Contacts that aren't the owner's (mine False: a footer, a business, a commenter's own email) are never leads.
"""

from . import contact, life
from .comments import comments as _comments
from .speech import transcripts as _transcripts

MON = "January February March April May June July August September October November December".split()


def _lead(f: dict, kind: str, value, text: str, **more) -> dict | None:
    value = str(value or "").strip()
    if not value:
        return None
    return {"kind": kind, "value": value, "text": text, "quote": str(f.get("quote") or value)[:200], "url": f.get("url") or "",
            "from_kind": f["kind"], "confidence": f.get("confidence"), "date": f.get("date"), **more}


def leads(facts: list[dict]) -> list[dict]:
    out = []
    for f in facts or []:
        k, v, about = f.get("kind"), f.get("value"), f.get("about")
        d = v if isinstance(v, dict) else {}
        if f.get("mine") is False and k in ("email", "phone", "account", "domain", "handle", "link"):
            continue  # someone else's contact on the page: not the subject's
        if k == "email":
            out.append(_lead(f, "email", v, f"The page gives the email {v}"))
        elif k == "phone":
            out.append(_lead(f, "phone", v, f"The page gives the phone number {v}" + (f" ({f['region']})" if f.get("region") else "")))
        elif k == "account" and d.get("handle"):
            out.append(_lead(f, "handle", d["handle"], f"The page names {d.get('platform', '').title()} @{d['handle']}", platform=d.get("platform")))
        elif k == "handle" and about != "other":
            out.append(_lead(f, "handle", str(v).lstrip("@"), f"The page shows the handle @{str(v).lstrip('@')}"))
        elif k in ("tagged_person", "mention"):
            h = d.get("handle") if d else str(v).lstrip("@")
            out.append(_lead(f, "tagged", h, f"The post tags @{h}" if k == "tagged_person" else f"The text mentions @{h}"))
        elif k == "domain" and f.get("mine"):
            out.append(_lead(f, "link", f"https://{v}", f"The owner names the site {v}"))
        elif k == "link" and isinstance(v, str) and v.startswith("http") and about != "other":
            out.append(_lead(f, "link", v, f"The page links to {v[:80]}"))
        elif k in ("relative", "associate") and d.get("name"):
            rel = d.get("relation") or ("associate" if k == "associate" else "relative")
            where = ", ".join(x for x in (d.get("city"), d.get("state")) if x)
            out.append(_lead(f, "relative", d["name"], f"The page names {d['name']} ({rel}{', ' + where if where else ''}"
                             f"{', died before' if d.get('deceased') else ''})", relation=rel, city=d.get("city"),
                             spouse=d.get("spouse"), deceased=bool(d.get("deceased"))))
        elif k == "employer" and about != "other":
            out.append(_lead(f, "employer", d.get("name") if d else v, f"The page names the employer {d.get('name') if d else v}"
                             + (" (now)" if f.get("current") is True else " (before)" if f.get("current") is False else ""),
                             **{x: f.get(x) for x in ("from", "to", "current") if f.get(x) is not None}))
        elif k == "school" and about != "other":
            nm = d.get("name") if d else v
            out.append(_lead(f, "school", nm, f"The page names the school {nm}", level=d.get("level"), years=[d.get("from"), d.get("to")]))
        elif k == "address" and d.get("city") and about == "subject" and not d.get("past") and d.get("to") is None:
            out.append(_lead(f, "city", ", ".join(x for x in (d.get("city"), d.get("state")) if x), f"The page lists the address {d.get('address')}"))
        elif k == "home" and about != "other":
            out.append(_lead(f, "city", v, f"The page says they live in {v}"))
        elif k == "place" and d and about != "other":
            when, role = d.get("when"), d.get("role")
            if when == "current" or role == "lives":
                out.append(_lead(f, "city", d.get("place"), f"The page places them in {d.get('place')} now"))
            elif when == "hometown" or role in ("from", "born", "school"):
                out.append(_lead(f, "hometown", d.get("place"), f"The page gives {d.get('place')} as a hometown"))
        elif k in ("alias", "nickname") and about != "other":
            out.append(_lead(f, "nickname", v, f"The page gives the name {v}"))
        elif k == "birthday" and d.get("month"):
            out.append(_lead(f, "birthday", f"{MON[d['month'] - 1]} {d.get('day')}", f"The page shows the birthday {MON[d['month'] - 1]} {d.get('day')}"))
        elif k == "birth" and about != "other":
            out.append(_lead(f, "birthday", v, f"The page shows the date of birth {v}"))
        elif k == "vehicle" and d and (d.get("model") or d.get("make") or d.get("plate")):
            name = " ".join(str(x) for x in (d.get("year"), d.get("colour"), d.get("make"), d.get("model")) if x)
            if d.get("plate"):
                name = (name + " " if name else "") + f"plate {d['plate']}" + (f" ({d['state']})" if d.get("state") else "")
            out.append(_lead(f, "vehicle", name, f"A post names {name}" + (f" ({d['event']})" if d.get("event") else ""),
                             **{x: d.get(x) for x in ("type", "make", "model", "year", "colour", "plate", "state", "event") if d.get(x)}))
        elif k == "routine" and d.get("place"):
            out.append(_lead(f, "venue", d["place"], f"Posts tie {d.get('what')} to {d['place']}" +
                             (f" ({', '.join(d['days'])})" if d.get("days") else ""), what=d.get("what"), days=d.get("days"),
                             time=d.get("time"), count=d.get("count")))
        elif k == "text_in_image" and d.get("role") == "business_name":
            out.append(_lead(f, "venue", d.get("text"), f"A photo shows the name {d.get('text')}"))
        elif k == "text_in_image" and d.get("role") == "plate":
            out.append(_lead(f, "vehicle", f"plate {d.get('text')}" + (f" ({d['state']})" if d.get("state") else ""),
                             f"A photo shows the plate {d.get('text')}", plate=d.get("text"), state=d.get("state")))
    seen, uniq = set(), []
    for x in out:
        if x and (x["kind"], x["value"].lower()) not in seen:
            seen.add((x["kind"], x["value"].lower()))
            uniq.append(x)
    return uniq


def from_posts(posts: list[dict], subject: dict | None = None) -> list[dict]:
    """Facts from an account's own posts as posts.list_posts gives them (post_extra under "extra", comments under
    "visible_comments"). Captions and slide text are the owner's own words (mine True); comments are other people's."""
    out = []
    for p in posts or []:
        x, url, when = p.get("extra") or {}, p.get("url") or "", p.get("posted_at")
        out += [{**f, "url": f.get("url") or url} for f in _transcripts(x, url=url, posted_at=when)]
        # photo text, and the facts creator mode stored for the post (extract.story's, the model's reading of their own
        # videos): from here they reach own_content_facts and the dig through leads()
        out += [{**f, "url": f.get("url") or url} for f in x.get("facts") or [] if isinstance(f, dict) and f.get("kind")]
        words = "\n".join([str(p.get("text") or ""), *[str(s) for s in x.get("slide_text") or []]])
        out += [{**f, "date": when, "about": "subject"} for f in contact.contacts(words, url, True, "post")]
        if p.get("visible_comments"):
            out += _comments(p["visible_comments"], {"url": url, "posted_at": when, "text": p.get("text")}, subject)
    return out + life.vehicles(posts or []) + life.routines(posts or [])

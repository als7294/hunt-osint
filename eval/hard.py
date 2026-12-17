"""The hard split: messy profiles the way real ones are, each case labelled with the answer the investigator would give and why, from
her own notes , not from the detective's code. Written without reading hunt/detective.py judge().

Same format as eval/cases (eval/README.md). The people are copies of eval/people/P###.json with the one thing the trap
needs changed (a nickname, a maiden name, a relative with the same first name, a younger date of birth), saved as
eval/people/PH###.json so a detective finds them the same way. Cases go to eval/cases_hard/H###.json.

Run after eval/build.py:  python eval/hard.py      (fixed seed, no extra packages)
Score:                    python scripts/eval_detective.py run hunt.detective:decide --set hard

The traps, with the investigator's answer (her section in the project notes):
  nickname     Bill for William, Kate for Katherine: the true account under a nickname is still "same" when its ties hold (3)
  initial      "J. Smith" with their birthday and relatives among its friends is "same"; "J. Smith" in their city with
               nothing else is "not enough" (a name alone ties nothing)
  maiden       a married woman's account under her maiden name, her mother's side among its friends: "same" (8: she
               searches the maiden name too)
  moved        the true account's bio still names a city from their address history: "same" when tied; a name-only account
               in another city they lived in: "not enough", not a rule-out (only a city never lived in rules out, 3)
  stale_age    "16 y/o" in the bio of a 20-year-old whose account is 4+ years old stays open ("same" with its ties); a fresh
               "16 y/o" bio for someone in their forties is ruled out (3: photos and ages that don't fit cross it off)
  late_bday    birthday posts a day late ("belated", "thank you for yesterday's wishes") are not a birthday on another day:
               "same" with its ties; a "Happy birthday Mom!" post is someone else's birthday: "not enough", not a rule-out
  same_first   a relative with the subject's first name and last name, in the relative's own city, much older: "not same"
               (a city the subject never lived in) and never the subject (3)
  typo         a typo or emoji in the name or the city ("Frnak", "Los Angelas", "✨"): the true account is still "same"
  caption_city an account whose only link to the city is one caption: "not enough" (a name alone, 1 and 3)
  spanish      "Cumpleaños 14 de marzo · Vivo en Miami" matching their date of birth is "same" on the birthday alone
               (3: she searches "cumpleaños"); a Spanish birthday on another day is "not same" (birthday)
  middle       "Frank R. Lucas" for Frank Ronald Lucas is "same" with its ties; "Frank Robert Lucas" in the same city is "not
               same" (middle_name: "middle names are very important, especially in Hispanic communities", 3)
"""

import datetime
import json
import random
import shutil
from pathlib import Path

SEED = 20261205
TODAY = datetime.date(2026, 12, 4)
OUT = Path(__file__).resolve().parent
PER = 10  # cases per trap

NICK = {"william": "Bill", "robert": "Bob", "katherine": "Kate", "elizabeth": "Liz", "richard": "Rick", "james": "Jim",
        "michael": "Mike", "jennifer": "Jen", "margaret": "Peggy", "christopher": "Chris", "joseph": "Joe", "thomas": "Tom",
        "patricia": "Trish", "anthony": "Tony", "daniel": "Dan", "matthew": "Matt", "deborah": "Debbie", "susan": "Sue",
        "rebecca": "Becky", "jonathan": "Jon", "alexander": "Alex", "samantha": "Sam", "nicholas": "Nick", "edward": "Ed",
        "kimberly": "Kim", "jessica": "Jess", "timothy": "Tim", "steven": "Steve", "kenneth": "Ken", "gregory": "Greg",
        "benjamin": "Ben", "andrew": "Andy", "victoria": "Vicky", "catherine": "Cathy", "theresa": "Tess", "ronald": "Ron",
        "donald": "Don", "raymond": "Ray", "lawrence": "Larry", "douglas": "Doug", "jacqueline": "Jackie", "cynthia": "Cindy",
        "stephanie": "Steph", "joshua": "Josh", "zachary": "Zach", "abigail": "Abby", "frances": "Fran", "dorothy": "Dot",
        "gerald": "Jerry", "eugene": "Gene", "walter": "Walt", "harold": "Harry", "carolyn": "Carrie", "pamela": "Pam"}
FIRSTS = """Dorian Adam Alan Albert Andrea Angela Arthur Barbara Brenda Bruce Carl Carol Craig Dale Dean Diane Doris Earl Edgar
Elena Ellen Eric Felix Frank Gail Glenn Grace Hector Helen Ivan Irene Jack Janet Joel Karen Keith Kurt Leon Lucia Luis Marco
Maria Marvin Mona Neil Nora Oscar Paul Pedro Ralph Rita Rosa Roy Ruben Ruth Sergio Stella Tina Victor Wade Walter Wendy""".split()
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
SITES = {"facebook": "https://facebook.example/{}", "instagram": "https://instagram.example/{}", "tiktok": "https://tiktok.example/@{}",
         "x": "https://x.example/{}"}
CITIES = [("Billings", "MT"), ("Duluth", "MN"), ("Macon", "GA"), ("Yakima", "WA"), ("Abilene", "TX"), ("Erie", "PA"),
          ("Pueblo", "CO"), ("Bangor", "ME"), ("Fargo", "ND"), ("Muncie", "IN"), ("Roanoke", "VA"), ("Lafayette", "LA"),
          ("Provo", "UT"), ("Topeka", "KS"), ("Mobile", "AL"), ("Reno", "NV"), ("Laredo", "TX"), ("Salem", "OR")]


class Hard:
    def __init__(self):
        self.r = random.Random(SEED)
        self.people = [json.loads(p.read_text()) for p in sorted((OUT / "people").glob("P[0-9]*.json"))]
        self.made, self.cases, self.used = [], [], set()

    # --- people and accounts ---------------------------------------------------------------------------------------
    def person(self, p: dict) -> dict:
        """A copy of a background file under a new id, for one case."""
        q = json.loads(json.dumps(p))
        q["id"] = f"PH{len(self.made) + 1:03d}"
        q["source"] = p["source"] + "; changed for one hard case by eval/hard.py"
        self.made.append(q)
        return q

    def pick(self, test=lambda p: True) -> dict:
        pool = [p for p in self.people if test(p)]
        return self.r.choice(pool)

    def handle(self, first, last):
        r = self.r
        h = r.choice([f"{first}{last}", f"{first}.{last}", f"{first[0]}{last}", f"{first}_{last}"]).lower()
        return "".join(c for c in h if c.isalnum() or c in "._") + r.choice(["", str(r.randint(1, 99))])

    def account(self, site, handle, name, bio, location, posts, friends=(), birthday=None):
        while SITES[site].format(handle) in self.used:
            handle += str(self.r.randint(0, 9))
        url = SITES[site].format(handle)
        self.used.add(url)
        return {"url": url, "site": site, "handle": handle, "name": name, "bio": bio, "location": location, "birthday": birthday,
                "private": False, "followers": self.r.randint(40, 900), "posts": sorted(posts, key=lambda x: x["posted_at"], reverse=True),
                "friends": list(friends)}

    def filler(self, city, n=3, oldest=700):
        r = self.r
        return [{"posted_at": str(TODAY - datetime.timedelta(days=r.randint(5, oldest))),
                 "text": r.choice(["Back to work", "Great weekend with the family", "Long week", "Game night", f"Sunday in {city}"])}
                for _ in range(n)]

    def relatives(self, b, which=None):
        out = []
        for rel in (which or b["relatives"][:3]):
            f, last = rel["name"].split(" ", 1)
            where = f"{rel['city']}, {rel['state']}"
            out.append(self.account("facebook", self.handle(f, last), rel["name"], where, where, self.filler(rel["city"])))
        return out

    def tie(self, acct, rel):
        """Relatives among its friends, both ways: 'a hard definite'."""
        acct["friends"] += [x["url"] for x in rel]
        for x in rel:
            x["friends"].append(acct["url"])

    def never(self, b):
        lived = {a["city"].lower() for a in b["addresses"]} | {x["city"].lower() for x in b["relatives"]}
        return next((c, s) for c, s in self.r.sample(CITIES, len(CITIES)) if c.lower() not in lived)

    def typed(self, b):
        home = b["addresses"][0]
        names = [b["name"]] + ([f"{b['first']} {b['middle']} {b['last']}"] if b.get("middle") else [])
        if b.get("maiden_name"):
            names.append(f"{b['first']} {b['maiden_name']}")
        return {"names": names, "dob": b["dob"], "city": f"{home['city']}, {home['state']}", "handles": [], "emails": list(b["emails"])}

    def case(self, trap, b, true, rel, others, why):
        """others: [(account, 'not same', rule_out kind) or (account, 'not enough', None)]."""
        accounts = ([true] if true else []) + [a for a, _, _ in others] + rel
        self.r.shuffle(accounts)
        cid = f"H{len(self.cases) + 1:03d}"
        if true is None:
            expect = {"verdict": "not enough"}
            kind = "abstain"
        else:
            kind = "match"
            expect = {"same": [true["url"]], "not_same": [{"url": a["url"], "rule_out": k} for a, v, k in others if v == "not same"],
                      "not_enough": [a["url"] for a, v, _ in others if v == "not enough"],
                      "relatives": [x["url"] for x in rel] + [a["url"] for a, _, k in others if k == "relative_city"]}
            for x in expect["not_same"]:
                if x["rule_out"] == "relative_city":
                    x["rule_out"] = "city"
        self.cases.append({"id": cid, "kind": kind, "split": "hard", "trap": trap, "person": b["id"], "typed": self.typed(b),
                           "accounts": accounts, "target": true and true["url"], "expect": expect, "why": why})

    def true_acct(self, b, name, bio=None, site=None, posts=None, birthday=True):
        home, dob = b["addresses"][0], datetime.date.fromisoformat(b["dob"])
        site = site or self.r.choice(["facebook", "instagram", "tiktok"])
        bio = bio if bio is not None else f"{home['city']}, {home['state']}"
        return self.account(site, self.handle(b["first"], b["last"]), name, bio, f"{home['city']}, {home['state']}",
                            posts if posts is not None else self.filler(home["city"], 4),
                            birthday=dob.strftime("%B %-d") if birthday else None)

    def namesake(self, b, city, state, name=None, bio=None, posts=None, birthday=None):
        return self.account(self.r.choice(["facebook", "instagram", "tiktok", "x"]), self.handle(b["first"], b["last"]),
                            name or f"{b['first']} {b['last']}", bio if bio is not None else f"{city}, {state}", f"{city}, {state}",
                            posts if posts is not None else self.filler(city), birthday=birthday)

    # --- the traps -------------------------------------------------------------------------------------------------
    def nickname(self):
        b = self.person(self.pick(lambda p: p["first"].lower() in NICK))
        rel = self.relatives(b)
        true = self.true_acct(b, f"{NICK[b['first'].lower()]} {b['last']}")
        self.tie(true, rel)
        c, s = self.never(b)
        decoy = self.namesake(b, c, s)
        self.case("nickname", b, true, rel, [(decoy, "not same", "city")],
                  f"'{true['name']}' is {b['first']} by a common nickname, with their birthday and relatives among its friends: same. "
                  f"The '{b['name']}' in {c}, a city they never lived in: not same (city).")

    def initial(self):
        b = self.person(self.pick())
        home = b["addresses"][0]
        rel = self.relatives(b)
        true = self.true_acct(b, f"{b['first'][0]}. {b['last']}")
        self.tie(true, rel)
        bare = self.namesake(b, home["city"], home["state"], name=f"{b['first'][0]}. {b['last']}")
        self.case("initial", b, true, rel, [(bare, "not enough", None)],
                  f"'{true['name']}' has their birthday ({true['birthday']}) and relatives among its friends: same. The other "
                  f"'{bare['name']}' in {home['city']} has only the initial and the city: not enough.")

    def maiden(self):
        b = self.person(self.pick(lambda p: p["gender"] == "Female"))
        if not b.get("maiden_name"):
            b["maiden_name"] = self.r.choice(["Okafor", "Lindqvist", "Delacroix", "Brannigan", "Castellanos", "Whitford", "Abernathy"])
            for x in b["relatives"]:
                if x["relation"] in ("mother", "father", "aunt"):
                    x["name"] = f"{x['name'].split(' ', 1)[0]} {b['maiden_name']}"
            if not any(x["relation"] in ("mother", "father", "aunt") for x in b["relatives"]):
                b["relatives"][0] |= {"relation": "mother", "name": f"{b['relatives'][0]['name'].split(' ', 1)[0]} {b['maiden_name']}"}
        side = [x for x in b["relatives"] if x["relation"] in ("mother", "father", "aunt")][:2]
        rel = self.relatives(b, side)
        true = self.true_acct(b, f"{b['first']} {b['maiden_name']}")
        self.tie(true, rel)
        c, s = self.never(b)
        decoy = self.namesake(b, c, s)
        self.case("maiden", b, true, rel, [(decoy, "not same", "city")],
                  f"Her account under her maiden name {b['maiden_name']}, her mother's side among its friends and her birthday on it: "
                  f"same. '{b['name']}' in {c}, never lived there: not same (city).")

    def moved(self):
        b = self.person(self.pick(lambda p: len(p["addresses"]) >= 3))
        old = b["addresses"][1:]
        o1, o2 = old[0], old[-1]
        rel = self.relatives(b)
        true = self.true_acct(b, b["name"], bio=f"{o1['city']}, {o1['state']}")
        true["location"] = f"{o1['city']}, {o1['state']}"
        self.tie(true, rel)
        other = self.namesake(b, o2["city"], o2["state"])
        self.case("moved", b, true, rel, [(other, "not enough", None)],
                  f"The true account's bio still says {o1['city']}, where they lived until {o1['to']}: a city from their history, "
                  f"with relatives among its friends: same. '{b['name']}' in {o2['city']} (they lived there too) with nothing else: "
                  f"not enough, not a rule-out (only a city never lived in rules out).")

    def stale_age(self):
        if len(self.cases) % 2 == 0:  # a young person whose bio was written years ago
            b = self.person(self.pick())
            born = TODAY.replace(year=TODAY.year - 20) - datetime.timedelta(days=self.r.randint(10, 300))
            b["dob"], b["age"] = str(born), 20
            rel = self.relatives(b)
            home = b["addresses"][0]
            posts = self.filler(home["city"], 3) + [{"posted_at": str(TODAY - datetime.timedelta(days=365 * 4 + self.r.randint(10, 200))),
                                                    "text": "first post!!"}]
            true = self.true_acct(b, b["name"], bio=f"16 y/o · {home['city']}", posts=posts)
            self.tie(true, rel)
            self.case("stale_age", b, true, rel, [],
                      f"'16 y/o' on an account whose first post is over four years old; they are 20 now: the bio was written at 16. "
                      f"Relatives among its friends and their birthday: same, not an age rule-out.")
        else:  # someone in their forties and a fresh '16 y/o' namesake
            b = self.person(self.pick(lambda p: p["age"] >= 40))
            home = b["addresses"][0]
            rel = self.relatives(b)
            true = self.true_acct(b, b["name"])
            self.tie(true, rel)
            kid = self.namesake(b, home["city"], home["state"], bio=f"16 y/o · {home['city']} 🏀", posts=self.filler(home["city"], 3, oldest=200))
            self.case("stale_age", b, true, rel, [(kid, "not same", "age")],
                      f"'{b['name']}' is {b['age']}; a namesake in {home['city']} whose recent bio says 16 y/o and whose posts are all "
                      f"from the last months: not same (age). The account with their birthday and relatives: same.")

    def late_bday(self):
        b = self.person(self.pick())
        dob, home = datetime.date.fromisoformat(b["dob"]), b["addresses"][0]
        rel = self.relatives(b)
        day = lambda y: dob.replace(year=y, day=min(dob.day, 28)) + datetime.timedelta(days=1)  # noqa: E731
        posts = self.filler(home["city"], 3) + [
            {"posted_at": str(day(TODAY.year - 2)), "text": "Belated birthday dinner 🎂 thank you all"},
            {"posted_at": str(day(TODAY.year - 1)), "text": "Thank you everyone for all the birthday wishes yesterday ❤️"}]
        true = self.true_acct(b, b["name"], posts=posts, birthday=False)
        self.tie(true, rel)
        other_day = dob.replace(month=dob.month % 12 + 1, day=min(dob.day, 28))
        mom = self.namesake(b, home["city"], home["state"], posts=self.filler(home["city"], 2) + [
            {"posted_at": str(other_day.replace(year=TODAY.year - 1)), "text": "Happy birthday Mom! ❤️ love you"}])
        self.case("late_bday", b, true, rel, [(mom, "not enough", None)],
                  f"Birthday posts the day after {dob.strftime('%B %-d')} ('belated', 'wishes yesterday') fit their birthday, with "
                  f"relatives among its friends: same. The namesake's 'Happy birthday Mom!' is someone else's birthday, not theirs: "
                  f"not enough, not a birthday rule-out.")

    def same_first(self):
        b = self.person(self.pick(lambda p: p["age"] <= 45))
        c, s = self.never(b)
        senior = {"name": b["name"], "relation": "father" if b["gender"] == "Male" else "mother", "age": b["age"] + self.r.randint(22, 30),
                  "city": c, "state": s}
        b["relatives"] = [senior] + b["relatives"][:3]
        rel = self.relatives(b, b["relatives"][1:3])
        sr = self.account("facebook", self.handle(b["first"], b["last"]) + "sr", b["name"], f"{c}, {s} · proud parent & grandparent",
                          f"{c}, {s}", self.filler(c))
        true = self.true_acct(b, b["name"])
        self.tie(true, rel + [sr])
        self.case("same_first", b, true, rel, [(sr, "not same", "relative_city")],
                  f"Their {senior['relation']} has the same name, {b['name']}, lives in {c} (the file says so; they never lived there) "
                  f"and is {senior['age']}: that account is the relative, not same (city). Their own account, with relatives among "
                  f"its friends: same.")

    def typo(self):
        b = self.person(self.pick(lambda p: len(p["first"]) >= 4))
        home, f = b["addresses"][0], b["first"]
        rel = self.relatives(b)
        mess = self.r.choice([f[0] + f[2] + f[1] + f[3:], f + " ✨", "🌴 " + f, f + f[-1]])
        city = home["city"]
        bad_city = city[:-2] + city[-1] + city[-2] if len(city) > 4 else city + city[-1]
        true = self.true_acct(b, f"{mess} {b['last']}", bio=f"{bad_city} 💯")
        self.tie(true, rel)
        self.case("typo", b, true, rel, [],
                  f"'{true['name']}' and '{bad_city}' are their name and city with a typo or emoji; their birthday and relatives "
                  f"among its friends: same.")

    def caption_city(self):
        b = self.person(self.pick())
        home = b["addresses"][0]
        posts = self.filler(home["city"], 2)
        posts = [p | {"text": p["text"].replace(f"Sunday in {home['city']}", "Sunday vibes")} for p in posts]
        posts.append({"posted_at": str(TODAY - datetime.timedelta(days=self.r.randint(30, 400))), "text": f"Quick trip to {home['city']}!"})
        lone = self.namesake(b, home["city"], home["state"], bio="", posts=posts)
        lone["location"] = None
        if len(self.cases) % 2:
            self.case("caption_city", b, None, [], [(lone, "not enough", None)],
                      f"The only link to {home['city']} is one caption ('Quick trip to …'), the name is all else: not enough.")
        else:
            rel = self.relatives(b)
            true = self.true_acct(b, b["name"])
            self.tie(true, rel)
            self.case("caption_city", b, true, rel, [(lone, "not enough", None)],
                      f"A namesake whose only link to {home['city']} is one caption: not enough. The account with their birthday "
                      f"and relatives: same.")

    def spanish(self):
        b = self.person(self.pick())
        dob, home = datetime.date.fromisoformat(b["dob"]), b["addresses"][0]
        true = self.true_acct(b, b["name"], bio=f"Cumpleaños {dob.day} de {MESES[dob.month - 1]} 🎉 · Vivo en {home['city']}", birthday=False)
        wrong = dob.replace(month=dob.month % 12 + 1, day=min(dob.day, 28))
        other = self.namesake(b, home["city"], home["state"], bio=f"Vivo en {home['city']} · cumple {wrong.day} de {MESES[wrong.month - 1]}")
        self.case("spanish", b, true, [], [(other, "not same", "birthday")],
                  f"'Cumpleaños {dob.day} de {MESES[dob.month - 1]}' is their birthday's month and day, in their city: same (the "
                  f"birthday alone is a dead giveaway). The namesake's 'cumple {wrong.day} de {MESES[wrong.month - 1]}' is another "
                  f"day: not same (birthday).")

    def middle(self):
        b = self.person(self.pick(lambda p: p.get("middle")))
        home, m = b["addresses"][0], b["middle"]
        rel = self.relatives(b)
        true = self.true_acct(b, f"{b['first']} {m[0]}. {b['last']}")
        self.tie(true, rel)
        alt = next(n for n in self.r.sample(FIRSTS, len(FIRSTS)) if n[0] == m[0] and n.lower() != m.lower()) \
            if any(n[0] == m[0] and n.lower() != m.lower() for n in FIRSTS) else m[0] + "eston"
        wrong = self.namesake(b, home["city"], home["state"], name=f"{b['first']} {alt} {b['last']}")
        self.case("middle", b, true, rel, [(wrong, "not same", "middle_name")],
                  f"'{true['name']}' fits {m} by its initial, with relatives among its friends: same. '{wrong['name']}' in the same "
                  f"city starts with the same letter but {alt} is not {m}: not same (middle_name).")

    def build(self):
        for trap in ("nickname", "initial", "maiden", "moved", "stale_age", "late_bday", "same_first", "typo", "caption_city",
                     "spanish", "middle"):
            for _ in range(PER):
                self.used = set()
                getattr(self, trap)()


def main():
    h = Hard()
    h.build()
    for old in (OUT / "people").glob("PH*.json"):
        old.unlink()
    shutil.rmtree(OUT / "cases_hard", ignore_errors=True)
    (OUT / "cases_hard").mkdir()
    for p in h.made:
        (OUT / "people" / f"{p['id']}.json").write_text(json.dumps(p, indent=1, ensure_ascii=False) + "\n")
    for c in h.cases:
        (OUT / "cases_hard" / f"{c['id']}.json").write_text(json.dumps(c, indent=1, ensure_ascii=False) + "\n")
    traps = {}
    for c in h.cases:
        traps[c["trap"]] = traps.get(c["trap"], 0) + 1
    print(f"{len(h.made)} people, {len(h.cases)} hard cases:", traps)


if __name__ == "__main__":
    main()

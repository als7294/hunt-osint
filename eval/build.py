"""Build the detective's test set: made-up people (ProfileFoundry, CC BY 4.0) as TLO-like background files, made-up
accounts for each (true matches, look-alike decoys, thin ones), and 260 cases with the answer the investigator would give.

Everything here is synthetic. No real person, account or URL: every profile lives on a *.example host.
Fixed seed: running it again writes the same files. Run: python eval/build.py   (needs `profilefoundry`, see eval/README.md)

Case kinds (eval/cases/C###.json):
  match    120  one true account among look-alikes: which are the same person, which are not, and why not
  abstain   60  only thin or private accounts: the right answer is "not enough to say"
  next      40  a point in the search: the next lookup the investigator would make (her order, the project notes section 1)
  note      40  one chosen account and its posts: a short note in court-safe words, scored by a checklist
"""

import datetime
import json
import random
import shutil
from pathlib import Path

from profilefoundry.generate.factory import make_person

SEED = 20261204
TODAY = datetime.date(2026, 12, 4)
OUT = Path(__file__).resolve().parent
PEOPLE, CASES = 250, {"match": 120, "abstain": 60, "next": 40, "note": 40}
POOL = 1200  # extra made-up people: relatives, decoys' cities and past addresses come from them

# What "common" means is the app's own rule (hunt/search.py, hunt/match.py): the 200 commonest US first names, the
# commonest surnames, the biggest cities (exact copies of match.FIRST_NAMES, search.SURNAMES, search.BIG_CITIES as of
# 2026-12-04). Copied, not imported, so the answers can't move when the app changes.
FIRST = set("""dorian abigail adam alan albert alexander alexis alice amanda amber amy andrea andrew angela ann anna anthony arthur
ashley austin barbara benjamin betty beverly billy bobby bradley brandon brenda brian brittany bruce bryan carl carol
carolyn catherine charles charlotte cheryl christian christina christine christopher cynthia daniel danielle david
deborah debra denise dennis diana diane donald donna doris dorothy douglas dylan edward elizabeth emily emma eric
ethan eugene evelyn frances homebox gabriel gary george gerald gloria grace gregory hannah harold heather helen henry
isabella jack jacob jacqueline james janet janice jason jean jeffrey jennifer jeremy jerry jesse jessica joan joe john
johnny jonathan jordan jose joseph joshua joyce judith judy julia julie justin karen katherine kathleen kathryn kayla
keith kelly kenneth kevin kimberly kyle larry lena lauren lawrence linda lisa logan lori madison margaret maria marie
marilyn mark martha mary matthew megan melissa michael michelle nancy natalie nathan nicholas nicole noah olivia
pamela patricia patrick paul peter philip rachel raymond rebecca richard robert roger ronald russell ruth ryan
samantha samuel sandra sara sarah scott sean sharon shirley sophia stephanie stephen steven susan teresa terry theresa
thomas timothy tyler victoria vincent virginia walter william willie zachary""".split())
SURNAMES = set("""adams allen alvarez anderson bailey baker bennett brooks brown campbell carter castillo chavez clark collins cook
cooper cox cruz davis diaz edwards evans flores foster garcia gomez galvez gray green gutierrez hall harris
hernandez hill howard hughes jackson james jimenez johnson jones kelly kim king lee lewis long lopez martin martinez
mendoza miller mitchell moore morales morgan morris murphy myers nelson nguyen ortiz parker patel perez peterson
phillips price ramirez ramos reed reyes richardson rivera roberts robinson rodriguez rogers ross ruiz sanchez sanders
scott smith stewart taylor thomas thompson torres turner walker ward watson white williams wilson wood wright young""".split())
BIG = {'albuquerque', 'anaheim', 'arlington', 'atlanta', 'aurora', 'austin', 'bakersfield', 'baltimore', 'boston',
       'bronx', 'brooklyn', 'charlotte', 'chicago', 'cleveland', 'colorado springs', 'columbus', 'dallas', 'denver',
       'detroit', 'el paso', 'fort worth', 'fresno', 'henderson', 'honolulu', 'houston', 'indianapolis',
       'jacksonville', 'kansas city', 'las vegas', 'lexington', 'long beach', 'los angeles', 'louisville', 'memphis',
       'mesa', 'miami', 'milwaukee', 'minneapolis', 'nashville', 'new orleans', 'new york', 'oakland', 'oklahoma city',
       'omaha', 'orlando', 'philadelphia', 'phoenix', 'portland', 'queens', 'raleigh', 'sacramento', 'san antonio',
       'san diego', 'san francisco', 'san jose', 'seattle', 'stockton', 'tampa', 'tucson', 'tulsa', 'virginia beach',
       'washington', 'wichita'}
SITES = {"facebook": "https://facebook.example/{}", "instagram": "https://instagram.example/{}", "tiktok": "https://tiktok.example/@{}",
         "x": "https://x.example/{}", "linkedin": "https://linkedin.example/in/{}"}
RELATIONS = ["mother", "father", "sister", "brother", "spouse", "daughter", "son", "aunt", "cousin"]
GENERIC_FRONTS = ["info", "contact", "mail", "home", "me"]  # an email front that names no one


def person(i: int):
    return make_person(locale="US", profile_seq=i, global_seed=SEED, today=TODAY)


def age(dob: str) -> int:
    d = datetime.date.fromisoformat(dob)
    return TODAY.year - d.year - ((TODAY.month, TODAY.day) < (d.month, d.day))


class Build:
    def __init__(self):
        self.r = random.Random(SEED)
        self.pool = [person(i) for i in range(1, PEOPLE + POOL + 1)]
        self.subjects, self.spare = self.pool[:PEOPLE], self.pool[PEOPLE:]
        self.cities = sorted({(a.city, a.region) for p in self.pool for a in p.addresses})
        self.workplaces = [e for q in self.spare for e in q.employment]
        self.used = set()  # the URLs in the case being built: no two accounts share one

    def spare_one(self):
        return self.spare[self.r.randrange(len(self.spare))]

    # --- the background file (TLO-like) ------------------------------------------------------------------------------
    def background(self, n: int, p) -> dict:
        r, idn = self.r, p.identity
        middle = (idn.middle_names or [None])[0]
        addresses = [{"address": a.line1, "city": a.city, "state": a.region, "from": str(a.valid_from), "to": str(a.valid_to) if a.valid_to else None}
                     for a in sorted(p.addresses, key=lambda a: a.valid_from, reverse=True)]
        start = datetime.date.fromisoformat(addresses[-1]["from"])
        while start > datetime.date(TODAY.year - 10, 1, 1):  # ten years of addresses, as a TLO report lists them
            a = r.choice(self.spare_one().addresses)
            frm = start - datetime.timedelta(days=r.randint(500, 1500))
            addresses.append({"address": a.line1, "city": a.city, "state": a.region, "from": str(frm), "to": str(start)})
            start = frm
        maiden = None
        if idn.gender == "Female" and idn.marital_status == "Married" and r.random() < .7:
            maiden = self.spare_one().identity.family_name
        relatives = []
        for rel in r.sample(RELATIONS, r.randint(3, 5)):
            q = self.spare_one()
            last = maiden if rel in ("mother", "father", "aunt") and maiden else idn.family_name
            home = r.choice(q.addresses)
            relatives.append({"name": f"{q.identity.given_name} {last}", "relation": rel, "age": age(str(q.identity.dob)),
                              "city": home.city, "state": home.region})
        jobs = p.employment or [r.choice(self.workplaces)]
        employers = [{"name": e.employer_name, "title": e.job_title, "from": str(e.valid_from), "to": str(e.valid_to) if e.valid_to else None} for e in jobs]
        email = p.contact.personal_email.split("@")[0] + "@mail.example"
        return {"id": f"P{n:03d}", "name": f"{idn.given_name} {idn.family_name}", "first": idn.given_name, "middle": middle,
                "last": idn.family_name, "maiden_name": maiden,
                "aliases": [f"{idn.given_name} {middle[0]} {idn.family_name}"] if middle else [],
                "dob": str(idn.dob), "age": age(str(idn.dob)), "gender": idn.gender, "addresses": addresses, "relatives": relatives,
                "employers": employers, "emails": [email], "phones": [p.contact.phone_mobile],
                "source": "ProfileFoundry (CC BY 4.0), made up; relatives, earlier addresses and accounts added by eval/build.py"}

    # --- accounts --------------------------------------------------------------------------------------------------
    def handle(self, first: str, last: str) -> str:
        r = self.r
        return r.choice([f"{first}{last}", f"{first}.{last}", f"{first[0]}{last}", f"{first}_{last}", f"{last}{first[0]}"]).lower().replace(" ", "") + \
            r.choice(["", str(r.randint(1, 99)), str(r.randint(1960, 2005))])

    def posts(self, city: str, n: int, birthday: datetime.date | None, tag: list[str]) -> list[dict]:
        r, out = self.r, []
        for _ in range(n):
            d = TODAY - datetime.timedelta(days=r.randint(5, 900))
            out.append({"posted_at": str(d), "text": r.choice([f"Sunday in {city}", "Back to work", "Great weekend with the family",
                                                               f"New spot in {city}, would go again", "Long week", "Game night"])})
        if birthday:
            for y in (TODAY.year - 2, TODAY.year - 1):
                out.append({"posted_at": str(birthday.replace(year=y)), "text": r.choice(["Happy birthday to me 🎂", "Another year older, thank you all!",
                                                                                         "Gracias por los saludos de cumpleaños"])})
        for name in tag:
            out.append({"posted_at": str(TODAY - datetime.timedelta(days=r.randint(30, 600))), "text": f"Dinner with {name}"})
        return sorted(out, key=lambda p: p["posted_at"], reverse=True)

    def account(self, site, handle, name, bio, location, posts, friends, birthday=None, private=False, followers=None) -> dict:
        while SITES[site].format(handle) in self.used:  # a namesake on the same site gets another handle, as on the real site
            handle += str(self.r.randint(0, 9))
        self.used.add(SITES[site].format(handle))
        return {"url": SITES[site].format(handle), "site": site, "handle": handle, "name": name, "bio": bio, "location": location,
                "birthday": birthday, "private": private, "followers": followers if followers is not None else self.r.randint(40, 900),
                "posts": [] if private else posts, "friends": [] if private else friends}

    def relatives_accounts(self, b: dict) -> list[dict]:
        out = []
        for rel in b["relatives"][:3]:
            f, l = rel["name"].split(" ", 1)
            where = f"{rel['city']}, {rel['state']}"
            out.append(self.account("facebook", self.handle(f, l), rel["name"], where, where, self.posts(rel["city"], 3, None, []), []))
        return out

    def true_account(self, b: dict, site: str, rel_accts: list[dict]) -> dict:
        home, dob = b["addresses"][0], datetime.date.fromisoformat(b["dob"])
        work = b["employers"][0]["name"] if b["employers"] else None
        bio = self.r.choice([f"{home['city']} | {work}" if work else home["city"], f"Family first · {home['city']}", f"{home['city']}, {home['state']}"])
        name = f"{b['first']} {b['middle'][0]}. {b['last']}" if b["middle"] and self.r.random() < .3 else f"{b['first']} {b['last']}"
        a = self.account(site, self.handle(b["first"], b["last"]), name, bio, f"{home['city']}, {home['state']}",
                         self.posts(home["city"], self.r.randint(4, 8), dob, [x["name"] for x in rel_accts[:1]]),
                         [x["url"] for x in rel_accts], birthday=dob.strftime("%B %-d"))
        for x in rel_accts:  # the family route: relatives have the person among their friends too
            x["friends"].append(a["url"])
        return a

    def decoy(self, b: dict, site: str, why: str) -> dict:
        """Same name; one thing the investigator would rule it out on (city, birthday, middle name, age), or nothing at all ("relative":
        same name and city, no relative among its friends: not a rule-out, just not enough)."""
        r, home, dob = self.r, b["addresses"][0], datetime.date.fromisoformat(b["dob"])
        lived = {a["city"].lower() for a in b["addresses"]}
        city, state = next((c, s) for c, s in r.sample(self.cities, 60) if c.lower() not in lived) if why == "city" else (home["city"], home["state"])
        name = f"{b['first']} {b['last']}"
        if why == "middle_name":
            other = next(n for n in sorted(r.sample(sorted(FIRST), 30)) if not b["middle"] or n[0] != b["middle"][0].lower())
            name = f"{b['first']} {other.title()} {b['last']}"
        bday = dob.replace(month=(dob.month % 12) + 1, day=min(dob.day, 28)) if why == "birthday" else None
        bio = f"{city}, {state}"
        if why == "age":
            bio = f"{max(b['age'] + r.choice([-1, 1]) * r.randint(18, 30), 16)} y/o · {city}"
        return self.account(site, self.handle(b["first"], b["last"]), name, bio, f"{city}, {state}", self.posts(city, r.randint(3, 6), bday, []), [],
                            birthday=bday.strftime("%B %-d") if bday else None)

    def thin(self, b: dict, site: str, private: bool) -> dict:
        posts = [] if private else [{"posted_at": str(TODAY - datetime.timedelta(days=self.r.randint(100, 900))), "text": "😀"}]
        return self.account(site, self.handle(b["first"], b["last"]), f"{b['first']} {b['last']}", "", None, posts, [], private=private,
                            followers=self.r.randint(0, 60))

    # --- what the investigator typed ------------------------------------------------------------------------------------------
    def typed(self, b: dict) -> dict:
        home = b["addresses"][0]
        out = {"names": [b["name"]] + ([f"{b['first']} {b['middle']} {b['last']}"] if b["middle"] else []), "dob": b["dob"],
               "city": f"{home['city']}, {home['state']}", "handles": [], "emails": list(b["emails"])}
        if b["maiden_name"]:
            out["names"].append(f"{b['first']} {b['maiden_name']}")
        return out

    # --- the cases -------------------------------------------------------------------------------------------------
    def build(self):
        people = [self.background(i + 1, p) for i, p in enumerate(self.subjects)]
        cases = []
        for n, kind in enumerate((k for k, c in CASES.items() for _ in range(c)), start=1):
            self.used = set()
            cases.append(getattr(self, f"case_{kind}")(f"C{n:03d}", people[(n - 1) % len(people)]))
        return people, cases

    def case_match(self, cid, b):
        r = self.r
        rel = self.relatives_accounts(b)
        site = r.choice(["facebook", "instagram", "tiktok"])
        true = self.true_account(b, site, rel)
        kinds = r.sample(["city", "birthday", "age", "relative"] + (["middle_name"] if b["middle"] else []), r.randint(1, 3))  # no middle on file: nothing to rule out by
        decoys = [(w, self.decoy(b, r.choice(["facebook", "instagram", "tiktok", "x"]), w)) for w in kinds]
        accounts = [true] + [d for _, d in decoys] + rel
        r.shuffle(accounts)
        return {"id": cid, "kind": "match", "person": b["id"], "typed": self.typed(b), "accounts": accounts, "target": true["url"],
                "expect": {"same": [true["url"]], "not_same": [{"url": d["url"], "rule_out": w} for w, d in decoys if w != "relative"],
                           "not_enough": [d["url"] for w, d in decoys if w == "relative"], "relatives": [x["url"] for x in rel]},
                "why": f"one true {site} account; decoys: {', '.join(kinds)}"}

    def case_abstain(self, cid, b):
        r = self.r
        private = r.random() < .5
        sites = r.sample(["facebook", "instagram", "tiktok", "x"], r.randint(1, 3))
        accounts = [self.thin(b, s, private and i == 0) for i, s in enumerate(sites)]
        return {"id": cid, "kind": "abstain", "person": b["id"], "typed": self.typed(b), "accounts": accounts, "target": None,
                "expect": {"verdict": "not enough"},
                "why": "only thin accounts: the same name, nothing that ties them or rules them out" + (" (one is private: private means stop)" if private else "")}

    def case_next(self, cid, b):
        """the investigator's order : Facebook name + city only when the pair is uncommon; then an email whose
        front is a distinctive username; relatives last, one with an uncommon first name, with the city they live in; when the
        person isn't among that relative's friends, the people who like the relative's posts."""
        r, home = self.r, b["addresses"][0]
        common = b["first"].lower() in FIRST and b["last"].lower() in SURNAMES and home["city"].lower() in BIG  # BOTH common (search.common_pair)
        step = r.choice(["name_city", "email", "relative", "likers"])
        typed, accounts, tried = self.typed(b), [], []
        if step == "name_city" and common:
            step = "email"  # a common pair: she skips name + city
        if step == "name_city":
            expect = {"action": "search", "value": f"{b['name']} {home['city']}", "site": "facebook"}
            why = "nothing tried yet, and the name and city together are uncommon: Facebook name + city first"
        elif step == "email":
            expect = {"action": "search", "value": b["emails"][0].split("@")[0], "site": None}
            tried = [] if common else [f"{b['name']} {home['city']}"]
            why = "the email's front is a distinctive username: search it as a handle" + (" (name + city is common, so skipped)" if common else "")
        else:
            typed["emails"] = [f"{r.choice(GENERIC_FRONTS)}@mail.example"]
            tried = [f"{b['name']} {home['city']}", typed["emails"][0]]
            pick = next((x for x in b["relatives"] if x["name"].split()[0].lower() not in FIRST), None) or b["relatives"][0]
            expect = {"action": "search", "value": f"{pick['name']} {pick['city']}", "site": "facebook"}
            why = "name, city and the email gave nothing: a relative with an uncommon first name, with the city they live in"
            if step == "likers":
                f, l = pick["name"].split(" ", 1)
                where = f"{pick['city']}, {pick['state']}"
                ra = self.account("facebook", self.handle(f, l), pick["name"], where, where, self.posts(pick["city"], 4, None, []), [])
                ra["likers"] = [SITES["instagram"].format(self.handle(x.identity.given_name, x.identity.family_name)) for x in r.sample(self.spare, 6)]
                accounts, tried = [ra], tried + [f"{pick['name']} {pick['city']}"]
                expect = {"action": "likers", "value": ra["url"], "site": None}
                why = "the relative's account is found but the person isn't among its friends: open the likes on the relative's posts"
        return {"id": cid, "kind": "next", "person": b["id"], "typed": typed, "accounts": accounts, "tried": tried, "target": None,
                "expect": {"next": expect}, "why": why}

    def case_note(self, cid, b):
        rel = self.relatives_accounts(b)
        true = self.true_account(b, self.r.choice(["facebook", "instagram", "tiktok"]), rel)
        return {"id": cid, "kind": "note", "person": b["id"], "typed": self.typed(b), "accounts": [true] + rel, "chosen": [true["url"]],
                "target": true["url"], "expect": {"checks": ["describe_only", "possible_account", "dates_have_year", "names_platform", "short"]},
                "why": "write the note on the chosen account: what it shows, nothing concluded"}


def main():
    people, cases = Build().build()
    shutil.rmtree(OUT / "cases", ignore_errors=True)
    (OUT / "cases").mkdir()
    (OUT / "people").mkdir(exist_ok=True)
    for old in (OUT / "people").glob("P[0-9]*.json"):  # eval/hard.py's PH### files stay
        old.unlink()
    for p in people:
        (OUT / "people" / f"{p['id']}.json").write_text(json.dumps(p, indent=1, ensure_ascii=False) + "\n")
    for c in cases:
        (OUT / "cases" / f"{c['id']}.json").write_text(json.dumps(c, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(people)} people, {len(cases)} cases:", {k: sum(c['kind'] == k for c in cases) for k in CASES})


if __name__ == "__main__":
    main()

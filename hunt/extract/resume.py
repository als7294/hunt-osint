"""A résumé or CV (a PDF's text layer, a scan's OCR, a pasted page) as facts: the name at its top, each employer and
school with its years, the job title and degree beside them. Its email, phone, accounts and site come from contact.py
(mine: a CV is its owner's own words).

    extract.resume(text) -> [fact]     name, employer (+ from/to on the fact), job_title, school {name, level, from, to},
                                       degree
    resume.looks_like_cv(text) -> bool

Entries are found by their dates, whatever the layout: "Title, Company — March 2021 – Present", "Company | City, ST |
2019 - Present" with the title below, "Title / Company, City / Aug 2022 – Present" on three lines, "Title at Company
(2020 – now)". The company is the part of the dated line (or the lines just above it) that isn't the job title, the
city or the date. `to` is None while it's current.
"""

import re

from . import text as textmod
from .bio import DEGREE, school_value
from .schema import fact

EXP = re.compile(r"(?i)^(?:professional |work |relevant |clinical |career |employment )?(?:experience|employment(?: history)?|"
                 r"work history|career history|history)\s*:?$")
EDU = re.compile(r"(?i)^(?:education(?: (?:and|&) training)?|academic (?:background|history)|schools?)\s*:?$")
STOP = re.compile(r"(?i)^(?:skills|technical skills|certifications?|licen[cs]es(?: (?:and|&) certifications)?|projects|summary|"
                  r"profile|objective|references|awards|honors|volunteer(?:ing| experience| work)?|languages|interests|"
                  r"activities|publications|training|core competencies|qualifications)\s*:?$")
ONE_YEAR = re.compile(r"(?i)(?:class of\s+|graduated\s+|grad\.?\s+|expected\s+)?\b((?:19|20)\d\d)\b")
CITY = re.compile(r"(?:^|,\s*)[A-Z][\w .'-]+,\s*(?:[A-Z]{2}|[A-Z][a-z]+(?: [A-Z][a-z]+)?)(?:\s+\d{5})?\s*$")
TITLE = re.compile(r"(?i)\b(engineer|developer|manager|nurse|technician|assistant|director|analyst|specialist|intern|associate|"
                   r"coordinator|supervisor|designer|consultant|teacher|driver|mover|clerk|representative|lead|officer|"
                   r"administrator|cashier|server|mechanic|electrician|adjuster|courier|accountant|president|owner|founder|"
                   r"cook|chef|bartender|stylist|agent|planner|writer|editor|producer|attorney|paralegal|therapist|"
                   r"pharmacist|receptionist|secretary|operator|laborer|foreman|installer|instructor|tutor|counselor|worker|"
                   r"aide|caregiver|cna|rn|lpn|emt|paramedic|firefighter|deputy|sergeant|programmer|architect|scientist|"
                   r"researcher|volunteer|apprentice|trainee|estimator|inspector|dispatcher|bookkeeper|recruiter|ceo|cto|cfo|"
                   r"vp|vice president)\b")
ORG = re.compile(r"(?i)\b(inc|llc|l\.l\.c|corp|corporation|co|company|group|studio|studios|hospital|insurance|logistics|markets?|"
                 r"movers|couriers|creative|print|apps|bank|clinic|center|centre|services|solutions|partners|agency|county|"
                 r"department|restaurant|store|stores|foods|construction|systems|technologies|labs?|media|health|medical|"
                 r"mutual|airlines|motors|dealership|realty|properties|consulting|industries|international|enterprises)\b")
SCHOOL = re.compile(r"(?i)\b(university|college|school|academy|institute|polytechnic|seminary|conservatory)\b")
SEP = re.compile(r"\s+(?:—|–|-|\||·|•|@|at)\s+|,\s+|\s*\(\s*|\s*\)\s*|\s+/\s+")
NAME = re.compile(r"^[A-ZÀ-Ý][\w'’.À-ÿ-]*(?:\s+[A-ZÀ-Ý][\w'’.À-ÿ-]*){1,3}$")


def looks_like_cv(text: str) -> bool:
    lines = [ln.strip() for ln in str(text or "").replace("\r", "").split("\n")]
    heads = sum(bool(EXP.match(ln) or EDU.match(ln)) for ln in lines)
    contact = re.search(r"[\w.+-]+@[\w-]+\.\w+|\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}", "\n".join(lines[:12]))
    return heads >= 1 and bool(contact)


def _span(line: str):
    """(from, to, the line without its date) for a dated line, else None. to None = current."""
    if m := textmod.YEARS.search(line):
        return m[1], m[2] if m[2] else None, (line[:m.start()] + line[m.end():])
    if m := ONE_YEAR.search(line):
        return None, m[1], (line[:m.start()] + line[m.end():])
    return None


def _parts(line: str) -> list[str]:
    line = CITY.sub("", line.strip())
    return [p.strip(" ,;:|—–-()") for p in SEP.split(line) if p and p.strip(" ,;:|—–-()")]


def _org(parts: list[str], school: bool) -> str | None:
    want = SCHOOL if school else ORG
    named = [p for p in parts if want.search(p) and not (not school and TITLE.search(p) and not ORG.search(p))]
    if named:
        return named[0]
    if school:
        return None
    rest = [p for p in parts if not TITLE.search(p) and p[:1].isupper() and not DEGREE.fullmatch(p)]
    return rest[0] if rest else None


def resume(text: str) -> list[dict]:
    lines = [ln.strip() for ln in str(text or "").replace("\r", "").split("\n")]
    out, section, pending = [], None, []
    top = next((ln for ln in lines if ln), "")
    name = re.sub(r"\s*,\s*(?:[A-Z]{2,5}\.?(?:,\s*)?)+$", "", top).strip()  # "Elena Sokolova, RN"
    if NAME.match(name) and not EXP.match(name) and "@" not in name:
        out.append(fact("name", name.title() if name.isupper() else name, top, "cv: top", "text", 0.85))
    entries = []  # (section, dated line index, from, to)
    for i, ln in enumerate(lines):
        if EXP.match(ln):
            section = "exp"
        elif EDU.match(ln):
            section = "edu"
        elif STOP.match(ln):
            section = None
        elif section and ln and not re.match(r"^[-•*▪◦]\s", ln) and (sp := _span(ln)) and \
                (section == "exp" and textmod.YEARS.search(ln) or section == "edu"):
            entries.append((section, i, sp[0], sp[1]))
    used = set()
    for n, (sec, i, a, b) in enumerate(entries):
        school = sec == "edu"
        prev_i = entries[n - 1][1] if n else 0
        here = _parts(_span(lines[i])[2])
        above = [j for j in range(max(prev_i + 1, i - 3), i) if lines[j] and j not in used and not re.match(r"^[-•*▪◦]\s", lines[j])
                 and not (EXP.match(lines[j]) or EDU.match(lines[j]) or STOP.match(lines[j]))]
        org = _org(here, school)
        src = lines[i]
        if not org:
            for j in reversed(above):
                if org := _org(_parts(lines[j]), school):
                    src = f"{lines[j]} / {lines[i]}"
                    used.add(j)
                    break
        if not org:
            continue
        others = here + [p for j in above for p in _parts(lines[j])]
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if nxt and not _span(nxt) and not re.match(r"^[-•*▪◦]\s", nxt) and not (EXP.match(nxt) or EDU.match(nxt) or STOP.match(nxt)) \
                and (n + 1 == len(entries) or entries[n + 1][1] != i + 2 or _org(_parts(_span(lines[i + 2])[2]), school)):
            others += _parts(nxt)  # "Lakeview Logistics | 2019 - Present" / "Warehouse Supervisor": the title below
            used.add(i + 1)
        if school:
            deg = next((m for p in others for m in [DEGREE.search(p)] if m), None)
            v = school_value(org, **{"from": a, "to": b})
            out.append(fact("school", v, src, "cv: education", "text", 0.85))
            if deg:
                out.append(fact("degree", {"degree": re.sub(r"\s", "", deg[1]), **({"field": (deg[2] or deg[3]).strip()} if (deg[2] or deg[3]) else {})},
                                src, "cv: education", "text", 0.8))
        else:
            out.append(fact("employer", org, src, "cv: experience", "text", 0.85) | {"from": a, "to": b})
            if title := next((p for p in others if p != org and TITLE.search(p)), None):
                out.append(fact("job_title", title, src, "cv: experience", "text", 0.8) | {"from": a, "to": b})
    return out

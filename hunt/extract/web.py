"""Facts from a web page's HTML, cheapest first: what the page states for machines (meta tags, schema.org JSON-LD,
the app's own embedded JSON, tables), then its main text. General rules: no reader knows one site's class names."""

import html as H
import json
import re

from .schema import fact
from .text import iso

META = re.compile(r"<meta\b[^>]*>", re.I)
ATTR = re.compile(r'([\w:.-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.S)
META_KIND = {"og:title": "title", "twitter:title": "title", "og:description": "description", "description": "description",
             "twitter:description": "description", "article:published_time": "published", "article:modified_time": "updated",
             "og:updated_time": "updated", "article:author": "author", "author": "author", "profile:username": "handle",
             "og:image": "image", "twitter:image": "image"}
COUNT = r"([\d][\d.,]*\s?[KkMmBb]?)"
COUNTS = re.compile(COUNT + r"\s+(Followers|Following|Posts|Likes|likes|followers|following|posts|talking about this|"
                            r"Subscribers|subscribers|videos|Videos|Friends|friends)\b")
NAME_HANDLE = re.compile(r"^\s*(.{1,80}?)\s*\(@([\w.]{2,40})\)")
SOCIAL_HOSTS = ("instagram.com", "tiktok.com", "x.com", "twitter.com", "facebook.com", "threads.net", "youtube.com",
                "linkedin.com", "pinterest.com", "snapchat.com", "reddit.com", "twitch.tv", "github.com", "medium.com",
                "soundcloud.com", "strava.com", "flickr.com", "vk.com", "bsky.app", "venmo.com", "linktr.ee")
# the app's own JSON: generic keys across sites → kinds
HANDLE_KEYS = ("uniqueId", "username", "screen_name", "screenName", "unique_id", "userName")
NAME_KEYS = ("nickname", "full_name", "fullName", "displayName", "display_name", "name")
BIO_KEYS = ("signature", "biography", "bio", "description")
COUNT_KEYS = {"followerCount": "followers", "follower_count": "followers", "followers_count": "followers", "followersCount":
              "followers", "followingCount": "following", "following_count": "following", "friends_count": "following",
              "followsCount": "following", "videoCount": "posts_count", "media_count": "posts_count", "statuses_count":
              "posts_count", "postCount": "posts_count", "postsCount": "posts_count", "heartCount": "likes",
              "edge_followed_by": "followers", "edge_follow": "following", "edge_owner_to_timeline_media": "posts_count"}
FLAG_KEYS = {"verified": "verified", "is_verified": "verified", "isVerified": "verified", "privateAccount": "private",
             "is_private": "private", "isPrivate": "private", "protected": "private"}
FOOTER = re.compile(r"©|&copy;|\ball rights reserved\b|\bprivacy policy\b|\bterms of (?:use|service)\b|\bcookie", re.I)
TIME_KEYS = ("createTime", "taken_at_timestamp", "taken_at", "created_at", "createdAt", "uploadDate", "publish_time")
TEXT_KEYS = ("desc", "caption", "full_text", "text", "content")


def number(s) -> int | None:
    """'1,204' → 1204, '1.2K' → 1200, '3M' → 3000000."""
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return int(s)
    m = re.fullmatch(r"([\d][\d.,]*)\s?([KkMmBb]?)", str(s or "").strip())
    if not m:
        return None
    n = m[1].replace(",", "")
    try:
        return int(float(n) * {"": 1, "k": 1e3, "m": 1e6, "b": 1e9}[m[2].lower()])
    except ValueError:
        return None


def metas(page: str) -> list[tuple[str, str]]:
    out = []
    for tag in META.findall(page):
        a = {k.lower(): H.unescape(v if v is not None and v != "" or w is None else w) for k, v, w in ATTR.findall(tag)}
        key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
        if key and a.get("content"):
            out.append((key, a["content"].strip()))
    if m := re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I):
        out.append(("title", " ".join(H.unescape(m[1]).split())))
    if m := re.search(r'<link[^>]+rel=["\']canonical["\'][^>]*href=["\']([^"\']+)', page, re.I):
        out.append(("canonical", m[1]))
    return out


def from_meta(page: str) -> tuple[list[dict], dict]:
    """Meta tags as facts, and the raw {key: content} (og:type, canonical) for the page's type."""
    out, raw = [], {}
    for key, v in metas(page):
        raw.setdefault(key, v)
        kind = META_KIND.get(key)
        if kind in ("published", "updated"):
            if d := iso(v[:10]):
                out.append(fact(kind, d, v, f"meta {key}", "meta"))
        elif kind:
            out.append(fact(kind, v, v, f"meta {key}", "meta"))
        elif key == "title":
            out.append(fact("title", v, v, "title tag", "meta", 0.8))
    return out, raw


def social(raw: dict, url: str) -> list[dict]:
    """The one rule every social site's title and description share: 'Name (@handle)' and '1,204 Followers, 388 Following'."""
    out = []
    for key in ("og:title", "title", "twitter:title"):
        if m := NAME_HANDLE.match(raw.get(key) or ""):
            out += [fact("name", m[1].strip(), raw[key], f"meta {key}", "recipe"),
                    fact("handle", m[2], raw[key], f"meta {key}", "recipe")]
            break
    for key in ("og:description", "description", "twitter:description"):
        desc = raw.get(key) or ""
        for m in COUNTS.finditer(desc):
            kind = {"followers": "followers", "following": "following", "posts": "posts_count", "likes": "likes",
                    "subscribers": "followers", "videos": "posts_count", "friends": "following"}.get(m[2].lower())
            if kind and (n := number(m[1])) is not None:
                out.append(fact(kind, n, desc, f"meta {key}", "recipe"))
        if b := re.search(r'on (?:Instagram|TikTok|Threads): "(.+)"\s*$', desc, re.S):  # Instagram/TikTok put the bio in quotes
            out.append(fact("bio", b[1].strip(), desc, f"meta {key}", "recipe"))
        if (m := NAME_HANDLE.search(desc.split(" from ")[-1])) and not any(f["kind"] == "handle" for f in out):
            out += [fact("name", m[1].strip(), desc, f"meta {key}", "recipe"), fact("handle", m[2], desc, f"meta {key}", "recipe")]
    if "linkedin." in url and (m := re.match(r"^(.+?) - (.+?)(?: - (.+?))? \| LinkedIn", raw.get("og:title") or raw.get("title") or "")):
        out.append(fact("name", m[1], m[0], "meta og:title", "recipe"))
        if m[3]:
            out += [fact("job_title", m[2], m[0], "meta og:title", "recipe"), fact("employer", m[3], m[0], "meta og:title", "recipe")]
    return out


def ld_json(page: str) -> list[dict]:
    """Every schema.org object in the page's ld+json blocks (either quote style), @graph flattened."""
    out = []
    for block in re.findall(r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for d in data if isinstance(data, list) else [data]:
            out += d.get("@graph", [d]) if isinstance(d, dict) else []
    return [d for d in out if isinstance(d, dict)]


def _name(v) -> str | None:
    if isinstance(v, list):
        v = v[0] if v else None
    if isinstance(v, dict):
        v = v.get("name")
    return str(v).strip() if v else None


def from_ld(page: str) -> tuple[list[dict], set[str]]:
    """schema.org objects as facts, and their @types (for the page's type)."""
    out, types = [], set()
    objs = ld_json(page)
    for o in list(objs):  # ProfilePage → its Person
        if isinstance(o.get("mainEntity"), dict):
            objs.append(o["mainEntity"])
    for o in objs:
        t = o.get("@type")
        t = t[0] if isinstance(t, list) and t else t
        t = str(t or "")
        types.add(t)
        w = lambda f: f"ld+json {t}.{f}"
        q = lambda f, v: f'"{f}": "{v}"'
        if t in ("Person",):
            for f, kind in (("name", "name"), ("alternateName", "handle"), ("description", "bio"), ("jobTitle", "job_title")):
                if v := _name(o.get(f)):
                    out.append(fact(kind, v.lstrip("@"), q(f, v), w(f), "ld+json"))
            for f, kind in (("birthDate", "birth"), ("deathDate", "death")):
                if d := iso(str(o.get(f) or "")[:10]):
                    out.append(fact(kind, d, q(f, o[f]), w(f), "ld+json"))
            for f, kind in (("worksFor", "employer"), ("alumniOf", "school")):
                for x in o.get(f) if isinstance(o.get(f), list) else [o.get(f)] if o.get(f) else []:
                    if v := _name(x):
                        out.append(fact(kind, v, q("name", v), w(f), "ld+json"))
            for f in ("address", "homeLocation"):
                a = o.get(f)
                a = a[0] if isinstance(a, list) and a else a
                if isinstance(a, dict):
                    a = a.get("address", a) if isinstance(a.get("address"), dict) else a
                    loc = ", ".join(x for x in (a.get("addressLocality"), a.get("addressRegion")) if x)
                    if loc:
                        out.append(fact("home", loc, q("addressLocality", a.get("addressLocality") or loc), w(f), "ld+json"))
                elif isinstance(a, str) and a.strip():
                    out.append(fact("home", a.strip(), q(f, a), w(f), "ld+json"))
            for s in o.get("sameAs") if isinstance(o.get("sameAs"), list) else [o.get("sameAs")] if o.get("sameAs") else []:
                out.append(fact("link", str(s), q("sameAs", s), w("sameAs"), "ld+json"))
            for st in o.get("interactionStatistic") or []:
                if isinstance(st, dict) and "Follow" in str(st.get("interactionType")) and number(st.get("userInteractionCount")) is not None:
                    out.append(fact("followers", number(st["userInteractionCount"]), q("userInteractionCount", st["userInteractionCount"]),
                                    w("interactionStatistic"), "ld+json"))
        elif "Article" in t or t in ("BlogPosting", "Report", "WebPage") and o.get("headline"):
            if v := o.get("headline"):
                out.append(fact("title", str(v), q("headline", v), w("headline"), "ld+json"))
            for f, kind in (("datePublished", "published"), ("dateModified", "updated")):
                if d := iso(str(o.get(f) or "")[:10]):
                    out.append(fact(kind, d, q(f, o[f]), w(f), "ld+json"))
            if v := _name(o.get("author")):
                out.append(fact("author", v, q("name", v), w("author"), "ld+json"))
        elif t in ("SocialMediaPosting", "VideoObject", "ImageObject", "DiscussionForumPosting") and o.get("url"):
            when = iso(str(o.get("datePublished") or o.get("uploadDate") or o.get("dateCreated") or "")[:10])
            text = str(o.get("articleBody") or o.get("description") or o.get("caption") or o.get("name") or "")
            media = [("video" if t == "VideoObject" else "photo", u) for u in [o.get("contentUrl") or o.get("thumbnailUrl")]
                     if isinstance(u, str)]
            loc = _name(o.get("contentLocation") or o.get("locationCreated"))
            out.append(fact("post", {"url": o["url"], "posted_at": when, "text": text, "media": media,
                                     **({"location": loc} if loc else {})}, text[:200] or o["url"],
                            w("url"), "ld+json"))
    return out, types


def _scripts(page: str) -> list[tuple[str, object]]:
    """(label, data) for every JSON blob the page embeds: <script type=application/json>, <script id=...> with JSON."""
    out = []
    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", page, re.S | re.I):
        attrs, body = m[1], m[2].strip()
        if "ld+json" in attrs or not body[:1] in "{[":
            continue
        if "json" not in attrs.lower() and "id=" not in attrs:
            continue
        try:
            data = json.loads(body)
        except ValueError:
            continue
        label = (re.search(r'id=["\']([^"\']+)', attrs) or re.search(r"(data-[\w-]+)", attrs) or [None, "json"])[1]
        out.append((label, data))
    return out


def _walk(x, path="$"):
    if isinstance(x, dict):
        yield path, x
        for k, v in x.items():
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x[:500]):
            yield from _walk(v, f"{path}[{i}]")


def from_embedded(page: str) -> list[dict]:
    """The account an app page is about (the first object with a handle and a name or bio) and the counts beside it,
    plus every object that looks like a post (a time and a text)."""
    out = []
    for label, data in _scripts(page):
        nodes = list(_walk(data))
        owner = next(((p, d) for p, d in nodes if any(isinstance(d.get(k), str) and d[k] for k in HANDLE_KEYS)
                      and any(isinstance(d.get(k), str) for k in NAME_KEYS + BIO_KEYS)), None)
        if owner:
            path, d = owner
            scope = path.rsplit(".", 1)[0]
            w = lambda k: f"embedded {label} {path}.{k}"
            hk = next(k for k in HANDLE_KEYS if isinstance(d.get(k), str) and d[k])
            out.append(fact("handle", d[hk], f'"{hk}":"{d[hk]}"', w(hk), "embedded"))
            if nk := next((k for k in NAME_KEYS if isinstance(d.get(k), str) and d[k].strip()), None):
                out.append(fact("name", d[nk].strip(), f'"{nk}":"{d[nk]}"', w(nk), "embedded"))
            if bk := next((k for k in BIO_KEYS if isinstance(d.get(k), str) and d[k].strip()), None):
                out.append(fact("bio", d[bk].strip(), f'"{bk}":"{d[bk][:200]}"', w(bk), "embedded"))
            for k, kind in FLAG_KEYS.items():
                if isinstance(d.get(k), bool):
                    out.append(fact(kind, d[k], f'"{k}":{json.dumps(d[k])}', w(k), "embedded"))
            link = d.get("external_url") or (d.get("bioLink") or {}).get("link") if isinstance(d.get("bioLink"), dict) else d.get("external_url")
            if isinstance(link, str) and link:
                out.append(fact("link", link, link, w("link"), "embedded"))
            seen = set()
            for p, x in nodes:  # counts: on the owner itself or a sibling object (TikTok's userInfo.stats)
                if not (p == path or p.startswith(scope)):
                    continue
                for k, kind in COUNT_KEYS.items():
                    v = x.get(k)
                    v = v.get("count") if isinstance(v, dict) else v
                    if kind not in seen and (n := number(v)) is not None:
                        seen.add(kind)
                        out.append(fact(kind, n, f'"{k}":{v}', f"embedded {label} {p}.{k}", "embedded"))
        for p, d in nodes:  # a profile's highlights: titled story collections ("2 Wheels", "Gym")
            for hk, hv in d.items():
                if "highlight" in hk.lower():
                    for hp, hd in _walk(hv):
                        if isinstance(hd.get("title"), str) and hd["title"].strip():
                            out.append(fact("highlight", {"title": hd["title"].strip(), **({"id": str(hd["id"])} if hd.get("id") else {})},
                                            f'"title": "{hd["title"]}"', f"embedded {label} {p}.{hk}", "embedded"))
        for p, d in nodes:
            tk = next((k for k in TIME_KEYS if d.get(k)), None)
            xk = next((k for k in TEXT_KEYS if isinstance(d.get(k), str)), None)
            if not tk or not xk or not (d.get("id") or d.get("shortcode") or d.get("url")):
                continue
            t = d[tk]
            when = None
            if isinstance(t, (int, float)) or str(t).isdigit():
                from datetime import datetime, timezone
                when = datetime.fromtimestamp(int(t), timezone.utc).date().isoformat()
            else:
                when = iso(str(t)[:10])
            url = d.get("url") or ""
            loc = d.get("location") or d.get("poi") or d.get("place") or d.get("locationCreated")
            loc = loc.get("name") or loc.get("full_name") or loc.get("address") if isinstance(loc, dict) else loc
            for tk, tv in d.items():  # the people a post tags: usertags, tagged_users, TikTok's textExtra …
                if re.search(r"(?i)tag|mention|textextra", tk):
                    for _, td in _walk(tv):
                        h = next((td[k] for k in ("username", "uniqueId", "userUniqueId", "screen_name") if isinstance(td.get(k), str) and td[k]), None)
                        if h:
                            nm = next((td[k] for k in ("full_name", "nickname", "name") if isinstance(td.get(k), str) and td[k]), None)
                            out.append(fact("tagged_person", {"handle": h, **({"name": nm} if nm else {}), "post_id": str(d.get("id") or "")},
                                            f'"{tk}": {h}', f"embedded {label} {p}.{tk}", "embedded") | {"about": "other"})
            out.append(fact("post", {"url": url, "id": str(d.get("id") or d.get("shortcode") or ""), "posted_at": when,
                                     "text": d[xk], "media": [], **({"location": str(loc)} if isinstance(loc, str) and loc else {})}, d[xk][:200] or f'"{tk}":{t}', f"embedded {label} {p}", "embedded"))
    return out


def from_tables(page: str) -> list[dict]:
    """Every result table with a header row, one record per row: court, property and jail search results."""
    import lxml.html
    try:
        doc = lxml.html.fromstring(page)
    except (ValueError, lxml.etree.ParserError):
        return []
    out = []
    for ti, table in enumerate(doc.iter("table")):
        rows = table.xpath(".//tr")
        if len(rows) < 2:
            continue
        head = [" ".join(c.text_content().split()) for c in rows[0].xpath("./th|./td")]
        if len(head) < 2 or not rows[0].xpath("./th") and not table.xpath(".//thead"):
            continue
        for ri, r in enumerate(rows[1:], 1):
            cells = [" ".join(c.text_content().split()) for c in r.xpath("./td|./th")]
            if len(cells) != len(head) or not any(cells):
                continue
            rec = {h or f"col{i}": c for i, (h, c) in enumerate(zip(head, cells)) if c}
            out.append(fact("record", rec, " | ".join(cells), f"table {ti} row {ri}", "table"))
    return out


def main_text(page: str) -> str:
    """The page's own words, as markdown (headings and lists kept): nav, ads, cookie banners and footers left out."""
    try:
        import trafilatura
        t = trafilatura.extract(page, output_format="markdown", include_comments=False, include_tables=True,
                                favor_recall=True, with_metadata=False, deduplicate=True)
    except Exception:  # noqa: BLE001  a page trafilatura can't parse: the plain fallback below
        t = None
    t = _refill(t, _plain(page)) if t else _plain(page)
    t = re.sub(r"\\([_*\[\]()#.!-])", r"\1", re.sub(r"\*\*|(?<![\w\\])__|__(?!\w)", "", t))  # markdown's escapes: the page's own characters
    return "\n".join(" ".join(ln.split()) if not ln.lstrip().startswith(("-", "#", "*")) else ln.strip()
                     for ln in t.splitlines() if ln.strip() and not FOOTER.search(ln))


def _plain(page: str) -> str:
    body = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)\b.*?</\1>", " ", page)
    body = re.sub(r"(?i)<(?:br|/p|/div|/li|/h\d|/tr)\b[^>]*>", "\n", body)
    body = re.sub(r"(?i)<li\b[^>]*>", "\n- ", body)
    return re.sub(r"[ \t]+,", ",", H.unescape(re.sub(r"<[^>]+>", " ", body)))


def _refill(t: str, plain: str) -> str:
    """A heading trafilatura kept with nothing under it (it drops lists of links: a people-search page's relatives and
    associates) gets the lines under that heading from the plain text."""
    lines, pl = t.splitlines(), [" ".join(x.split()) for x in plain.splitlines() if x.strip()]
    heads = {ln.lstrip("# ").strip().lower() for ln in lines if ln.lstrip().startswith("#")}
    out = []
    for i, ln in enumerate(lines):
        out.append(ln)
        nxt = next((x for x in lines[i + 1:] if x.strip()), None)
        if ln.lstrip().startswith("#") and (nxt is None or nxt.lstrip().startswith("#")):
            h = ln.lstrip("# ").strip().lower()
            at = next((j for j, x in enumerate(pl) if x.lower() == h), None)
            if at is not None:
                for x in pl[at + 1:at + 40]:
                    if x.lower().lstrip("- ") in heads or x.lower() in heads:
                        break
                    out.append(x)
    return "\n".join(out)


def heading(page: str) -> str | None:
    """The page's first <h1> (else <h2>, <h3>) as text: the person's name on an obituary or a people-search card."""
    for tag in ("h1", "h2", "h3"):
        if m := re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", page, re.S | re.I):
            t = " ".join(H.unescape(re.sub(r"<[^>]+>", " ", m[1])).split())
            if t:
                return t
    return None


def links(page: str, url: str) -> list[dict]:
    """Links to social profiles the page gives (a link-in-bio page, a staff page, an obituary's share buttons excluded)."""
    out, seen = [], set()
    for m in re.finditer(r'<a\b[^>]*href=["\'](https?://[^"\'#?]+)[^>]*>(.*?)</a>', page, re.I | re.S):
        u = m[1].rstrip("/")
        host = re.sub(r"^www\.|^m\.", "", u.split("/")[2].lower())
        if any(host == h or host.endswith("." + h) for h in SOCIAL_HOSTS) and u.count("/") >= 3 and u not in seen \
                and not re.search(r"/(sharer|share|intent|login|signup|privacy|legal|help|about)\b", u) and host not in url:
            seen.add(u)
            label = " ".join(H.unescape(re.sub(r"<[^>]+>", " ", m[2])).split())[:80] or None
            out.append(fact("link", u, label or u, "link", "meta", 0.7) | ({"label": label} if label else {}))
    return out[:30]

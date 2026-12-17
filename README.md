<img src="docs/images/banner.jpg" alt="Hunt: 2,025 sources, every major platform, no logins, no cost" width="100%">

<div align="center">

**2,025 sources · Every major platform · No logins · No cost · Runs locally**

![Python 3.12](https://img.shields.io/badge/python-3.12-lightgrey) ![macOS · Linux · Windows](https://img.shields.io/badge/runs%20on-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey) [![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-ff2d55)](LICENSE)

</div>

<br>

Type what you know about a person. Hunt finds their public accounts, brings in their posts, and writes a dated report where every sentence cites its evidence.

**No logins. No cost.** Hunt works on every major platform without signing in: every source is free and read logged out. (X is the one exception: it asks for a sign-in if you want it.) Cases, evidence and models stay on your own machine.

<br>

## Two parts

### Hunt: find the person

<img src="docs/images/app-home.jpg" alt="Hunt's first screen: one box for everything you know" width="100%">

Type a name, a username, an email, a phone number or a city, or drop in a case file. Hunt checks hundreds of sites and public records at once, scores every account it finds against what you know, and shows its reasons.

<img src="docs/images/app-accounts.jpg" alt="Six possible accounts, four chosen, with reasons" width="100%">

Namesakes are set aside. **You decide** which accounts are theirs.

### Fetch: bring in their posts

<img src="docs/images/app-fetch.jpg" alt="Fetch: AI Investigator or MediaPuller" width="100%">

Two ways in:

| | |
|---|---|
| **AI Investigator** | Reads their posts against the claim. Local models look through every photo and video and bring up the moments that matter, dated against the date of loss. |
| **MediaPuller** | Just their photos and videos. Paste links or handles and pull everything since a date. |

<img src="docs/images/app-footage.jpg" alt="Reviewing a flagged moment: a person loading boxes into a truck" width="100%">

Every moment is yours to keep, skip or put in the report.

<br>

## Sources

**2,025 sources connected**, all read logged out and free.

| | Connected | |
|---|---:|---|
| **Public records** | 1,079 | Official state and county sites in 52 states and territories and 267 counties: registries, property, courts, licences, companies, voter rolls |
| **Username sites** | 861 | Checked through Maigret, WhatsMyName, Sherlock and Social-Analyzer |
| **Social platforms** | 44 | Instagram, TikTok, Facebook, YouTube, X, Threads, Bluesky, Mastodon, Snapchat, LinkedIn, GitHub, Twitch and more |
| **Web and image search** | 19 | SearXNG, DuckDuckGo, Brave, Bing, Google Lens, Yandex, TinEye and more |
| **Email, phone and breach** | 12 | Gravatar, Holehe, XposedOrNot, phone-number parsing and more |
| **People search** | 9 | Opened for the investigator to review, never read automatically |
| **Archive** | 1 | Wayback Machine |

<br>

## Speed

Measured live on one desktop (RTX 5080), through real sites, with every per-site rate budget in force.

| Service | Time |
|---|---:|
| **First possible account** | 8 s |
| **Full account search**, about 100 sources | 3 min 40 s |
| **Media pull: Instagram** | 8 s |
| **Media pull: TikTok** | 10 s |
| **Media pull: Facebook page** | 15 s |
| **Media pull: YouTube channel**, 642 videos listed | 56 s |
| **Report export**, 26 screenshotted exhibits | 2 min 19 s |
| **Photo review**, 4 photos described at once | 7 s |

<br>

## The report

<img src="docs/images/report-shot.jpg" alt="A cited report with a numbered Instagram exhibit" width="100%">

Written from the case's records, never by a language model. PDF, web page and JSON, with numbered, dated exhibits and a SHA-256 evidence bundle anyone can check.

<br>

## Code map

| Step | In the code |
|---|---|
| **Intake** | `hunt/intake.py`, `hunt/seed.py` |
| **Sources** | `hunt/sources/`: one module per site or registry |
| **Match** | `hunt/match.py`, `hunt/search.py`: signals add or subtract weight, mapped to a plain verdict |
| **Detective** | `hunt/detective.py`: next moves, grounded in quotes and links |
| **Collect** | `hunt/posts.py`, `hunt/collect.py`, `hunt/public.py`, `extension/` |
| **Review** | `hunt/scan.py`, `hunt/reel.py`, `hunt/vlm.py`, `hunt/face.py` |
| **Exits** | `hunt/exits.py` |
| **Report** | `hunt/report.py`, `hunt/bundle.py` |
| **App** | `hunt/app.py`, `hunt/api2/`, `hunt/static/v2/` |

<br>

## Engineering highlights

| | |
|---|---|
| **Built to finish fast** | Searches run in phases with hard deadlines. First results come at about 50 s, while slow sources keep working behind them and are cut at 100 s. On a real test today: first account at 8 s, the whole search at 220 s. |
| **Polite to every site** | Each site gets its own adaptive pace per exit, shared by every process through one SQLite file. Instagram, for example, runs between 0.25 s and 8 s per read. A block rests that exit for that site only, starting at 60 s and doubling to 30 min. A dead tunnel is skipped, and the read moves to the next exit. |
| **Grounded AI** | The model only reads and proposes. Every move it suggests has to quote its source and link it, and code checks both before anything happens. Report sentences are written by code from the case's records, never by a language model. |
| **Court-safe wording, enforced** | Every export runs through a wording check in the test suite. It catches anything that reads as automated, claims an account is theirs, or interprets what a photo shows. A merge that breaks a rule fails the build. |
| **Evidence you can verify** | Every file is stored by its SHA-256, checked again at export, and shipped with a manifest. Readable exhibit names are added only at export, so storage never depends on them. |
| **Live progress, resumable** | Jobs stream typed events (`stage`, `source`, `account`, `hit`, …) over SSE, with replay, so a browser that reconnects picks up where it left off. |
| **No-build frontend** | Plain ES modules and one stylesheet. Open the file, change it, reload. |
| **Tested offline** | 177 self-checks run against made-up people and saved pages, with no network, on every push (`.github/workflows/checks.yml`). A 260-case synthetic set scores the AI detective's choices. |

**Scale:** about 67k lines of Python, 96 source modules, 32 API modules. Runs on Windows with CUDA, and on macOS and Linux.

<br>

## Bring it to your stack

Hunt is a reference build. Every part is meant to be swapped.

**Models.** Any OpenAI-style server. Point `HUNT_VLM_HOST` at it and name the model with `HUNT_VLM`. Use `HUNT_CHAT_HOST` and `HUNT_CHAT_MODEL` for reasoning, and `HUNT_WHISPER` for speech. List several hosts to spread photo review across machines: `HUNT_VLM_HOST=http://helper-1:8090,http://helper-2:8090,http://engine:8090`. Helpers come first, and the last host is the shared fallback. One model can do everything: a vision-capable chat model set as both `HUNT_VLM` and `HUNT_CHAT_MODEL` never swaps. By default nothing leaves your network. To use a hosted model, put a gateway such as LiteLLM in front of it, so the key lives in the gateway, not in Hunt.

**Exits and rate budgets.** `HUNT_EXITS=vps1=socks5h://127.0.0.1:1083,vps2=…` names the ways out. Each site gets its own pace per exit, shared by every process through one small SQLite file. A block means rest, never retry harder.

**Sources and collectors.** Drop a module in `hunt/sources/` and register it. It only has to return the shapes below.

**UI.** Plain ES modules served by the same Starlette app. No bundler, no framework.

### Shared shapes

| Shape | Contract |
|---|---|
| **Post** | `{url, posted_at, text, media: [(kind, url)]}`. Extra fields go in a JSON side column, never new table columns |
| **File** | Stored as `evidence/<sha256>.<ext>`. Readable exhibit names are applied only at export |
| **Candidate** | An account that may be theirs. The investigator's call is `him`, `not him` or `unsure` |
| **Clue** | `{type, weight, url, quote}`. Nothing counts without a URL |
| **Hit** | A flagged moment in a photo or video, with its time and what was seen |
| **Job** | A background task streaming `stage`, `source`, `account`, `scan`, `hit`, `log`, `done`, `error` |

<br>

## Principles

**Describe, never interpret.** The report says what a post shows and when, never what it means about the person.

**Never contact the subject.** No follows, likes, messages or new accounts, and nothing that shows the subject who looked.

**Public pages only.** What anyone can see logged out.

**Gentle by design.** Every site has its own rate budget. A block means wait, not retry.

**Cite everything.** No sentence without its evidence. Every file is hashed when saved and checked again at export.

<br>

## Run it yourself

A reference implementation, not a packaged product: bring your own model server and, if you want them, exits and API keys.

It runs on macOS, Linux or Windows. You need Python 3.12, [uv](https://docs.astral.sh/uv/), and about 6 GB of disk.

```bash
uv sync
uv run hunt setup     # asks before downloading a browser (~0.2 GB) and a vision model (~3.3 GB)
uv run hunt demo      # adds a fully fictional case to click through
uv run hunt           # opens the app
```

Optional free keys (GitHub, Gravatar, OpenFEC, CourtListener) unlock more from some sources. They're entered in the app and stay on the machine.

The self-checks run offline against made-up people:

```bash
scripts/check.sh
```

<br>

## Credits

Built by **Aaron Smith**, co-authored with **Laura G.**.

Hunt stands on open-source work, including [Maigret](https://github.com/soxoj/maigret), [WhatsMyName](https://github.com/WebBreacher/WhatsMyName), [Sherlock](https://github.com/sherlock-project/sherlock), [holehe](https://github.com/megadose/holehe), [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [Playwright](https://playwright.dev). Demo photos from [Unsplash](https://unsplash.com); the demo case and everyone in it are fictional.

## License

[AGPL-3.0-or-later](LICENSE). Security notes are in [SECURITY.md](SECURITY.md).

<br>

<sub>Use Hunt only for lawful, permitted purposes, on public information, and within each site's terms. You are responsible for how you use it.</sub>

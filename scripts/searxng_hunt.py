"""Hunt's own web search: a self-hosted SearXNG on the host PC, tuned for Hunt .

SearXNG lives in C:\\Hunt\\searxng (src = its git checkout, .venv = its own Python). This script writes its settings
(limiter off, JSON on, only the engines that answer from the PC's lines, outgoing requests on the PC's direct line)
and serves it on 127.0.0.1:8888 for websearch.py. No browser is involved.

  python scripts/searxng_hunt.py serve      run it (the "Hunt SearXNG" scheduled task does this at logon)
  python scripts/searxng_hunt.py selftest   ask the running instance one query per engine and print counts
"""

import json
import os
import pathlib
import secrets
import sys
import types
import urllib.parse
import urllib.request

HOME = pathlib.Path(os.environ.get("SEARXNG_HOME", r"C:\Hunt\searxng"))
PORT = 8888
# measured 2026-12-05 from the PC, every SearXNG web engine in a fresh process : these answer.
# google cse = Google's own results through a public Custom Search id, 20 a page, no key. Google, Qwant, Brave,
# DuckDuckGo, Yep refuse scripts; Startpage and Mojeek need a proof-of-work CAPTCHA (never solved here).
ENGINES = ["google cse", "yahoo", "bing", "yandex", "mwmbl", "seznam"]
SITE_ENGINES = ["google cse", "yahoo", "yandex"]  # the ones that honour site: (Bing ignores it, Mwmbl and Seznam return nothing)


def settings() -> str:
    key = HOME / "secret.txt"
    if not key.exists():
        key.write_text(secrets.token_hex(16))
    lines = ["use_default_settings:", "  engines:", "    keep_only: [" + ", ".join(ENGINES) + "]",
             "server:", f"  secret_key: \"{key.read_text().strip()}\"", "  bind_address: 127.0.0.1", f"  port: {PORT}",
             "  limiter: false", "  public_instance: false", "search:", "  formats: [html, json]", "outgoing:",
             "  request_timeout: 8.0", "engines:"]
    # shortcut: direct line only (Yahoo answers "parsing error" through SearXNG's proxies); add the exits if one line gets blocked
    lines += [f"  - name: {e}\n    disabled: false" for e in ENGINES]
    return "\n".join(lines) + "\n"


def serve():
    cfg = HOME / "settings.yml"
    cfg.write_text(settings())
    os.environ["SEARXNG_SETTINGS_PATH"] = str(cfg)
    sys.path.insert(0, str(HOME / "src"))
    # searx imports pwd (Unix only) for a user name; Windows has none
    sys.modules.setdefault("pwd", types.SimpleNamespace(getpwuid=lambda uid: types.SimpleNamespace(pw_name="hunt")))
    from searx.webapp import app
    app.run(host="127.0.0.1", port=PORT, threaded=True, use_reloader=False)


def ask(q: str, engines: str = "") -> dict:
    url = f"http://127.0.0.1:{PORT}/search?" + urllib.parse.urlencode(
        {"q": q, "format": "json", "language": "en-US", **({"engines": engines} if engines else {})})
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def selftest():
    assert "limiter: false" in settings() and "keep_only: [google cse, yahoo" in settings()
    up = 0
    for e in ENGINES:
        d = ask("Orlando Florida", e)
        n = sum(e in x.get("engines", []) for x in d.get("results", []))
        up += n > 0
        print(f"{e:8} {n:3} results" + (f"  down: {d['unresponsive_engines']}" if d.get("unresponsive_engines") else ""))
    assert up >= 4, f"only {up} of {len(ENGINES)} engines answered"
    print(f"ok: {up} of {len(ENGINES)} engines answer")


if __name__ == "__main__":
    {"serve": serve, "selftest": selftest}[sys.argv[1] if len(sys.argv) > 1 else "selftest"]()

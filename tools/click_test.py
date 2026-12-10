#!/usr/bin/env python3
"""Use every control on a generated audit page in a headless browser and print what happened.

  python3 tools/click_test.py path/to/page.html

Walks every scene, the guess, the signals, all 16 types, the reading, each share card, copy, save and Details.
Set CHROME to choose the browser. Exits 1 if anything is wrong.
"""
import html, json, os, pathlib, re, shutil, subprocess, sys, tempfile

BROWSERS = [
    os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    shutil.which("google-chrome"), shutil.which("chromium"),
]
CHROME = next((b for b in BROWSERS if b and os.path.exists(b)), None)
HERE = os.path.dirname(os.path.abspath(__file__))


def run(page):
    js = open(os.path.join(HERE, "click_test.js"), encoding="utf-8").read()
    src = open(page, encoding="utf-8").read().replace("</body>", "<script>\n" + js + "</script></body>")
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as fh:
        fh.write(src)
    try:
        dom = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--window-size=1440,820", "--virtual-time-budget=30000", "--dump-dom", pathlib.Path(fh.name).as_uri()], capture_output=True, encoding="utf-8", timeout=120).stdout
    finally:
        os.remove(fh.name)
    m = re.search(r'<pre id="__test">@@@(.*?)@@@</pre>', dom, re.S)
    return json.loads(html.unescape(m.group(1))) if m else {"exception": "no result: the page script did not finish"}


if __name__ == "__main__":
    if not CHROME:
        sys.exit("No Chrome or Edge found. Set CHROME to its path.")
    sys.stdout.reconfigure(encoding="utf-8")
    bad = 0
    for page in sys.argv[1:]:
        r = run(page)
        ok = bool(r.get("ok"))
        bad += 0 if ok else 1
        print(("PASS " if ok else "FAIL ") + page)
        print(json.dumps(r, indent=1, ensure_ascii=False))
    sys.exit(1 if bad else 0)

"""Redbus price watcher: Chennai (SIPCOT Siruseri) <-> Puducherry.

Every run: for each upcoming Friday (Siruseri -> Puducherry) and Sunday
(Puducherry -> Siruseri), load the redbus search page, keep buses departing
18:30-23:59, sort by price, take the 3 cheapest, and alert if the cheapest
price is a new all-time low for that route+date.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import smtplib
import sys
import time
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

#from dotenv import load_dotenv

#load_dotenv()

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state" / "state.json"
DEBUG_DIR = ROOT / "debug"

WEEKS_AHEAD = int(os.getenv("WEEKS_AHEAD", "1"))  # how many upcoming Fridays/Sundays
TOP_N = 3
WINDOW_START = {4: dt.time(18, 30), 6: dt.time(16, 00)}  # Friday and Sunday
WINDOW_END = {4: dt.time(23, 59), 6: dt.time(23, 59)}

# `{d}` is replaced with the travel date, e.g. 27-Nov-2026
ROUTES = [
    {
        "key": "siruseri-pondy",
        "label": "SIPCOT Siruseri → Puducherry",
        "weekday": 4,  # Friday
        "url": (
            "https://www.redbus.in/search?fromCityName=SIPCOT%20Siruseri%2C%20Chennai"
            "&fromCityId=80279&srcCountry=IND&fromCityType=AREA&toCityName=Puducherry"
            "&toCityId=233&destCountry=IND&toCityType=CITY&onward={d}&doj={d}&ref=home"
        ),
    },
    {
        "key": "pondy-siruseri",
        "label": "Puducherry → SIPCOT Siruseri",
        "weekday": 6,  # Sunday
        "url": (
            "https://www.redbus.in/search?fromCityName=Puducherry&fromCityId=233"
            "&srcCountry=IND&fromCityType=CITY&toCityName=SIPCOT%20Siruseri%2C%20Chennai"
            "&toCityId=80279&destCountry=IND&toCityType=AREA&onward={d}&doj={d}&ref=modifySearch"
        ),
    },
]

# Redbus uses hashed CSS class suffixes, so match on prefixes only.
CARD_SELECTOR = 'ul[data-autoid="exact"] [class*="tupleWrapper"]'#'[class*="tupleWrapper"]
FARE_SELECTOR = '[class*="finalFare"]'
NAME_SELECTOR = '[class*="travelsName"]'


# ----------------------------------------------------------------- pure logic
def upcoming_dates(weekday: int, n: int, today: dt.date) -> list[dt.date]:
    first = today + dt.timedelta(days=(weekday - today.weekday()) % 7)
    return [first + dt.timedelta(weeks=i) for i in range(n)]


def parse_price(text: str) -> int | None:
    nums = [int(x.replace(",", "")) for x in re.findall(r"₹\s*([\d,]+)", text)]
    nums = [n for n in nums if n >= 50]
    return min(nums) if nums else None


def parse_time(text: str) -> dt.time | None:
    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    return dt.time(int(m.group(1)), int(m.group(2))) if m else None


def parse_card(card_text: str, fare_text: str = "", name_text: str = "") -> dict | None:
    price = parse_price(fare_text) or parse_price(card_text)
    dep = parse_time(card_text)
    if price is None or dep is None:
        return None
    name = name_text.strip() or (card_text.strip().splitlines() or ["?"])[0]
    return {"operator": name, "departure": dep.strftime("%H:%M"), "price": price}


def in_window(hhmm: str,weekday: int) -> bool:
    h, m = map(int, hhmm.split(":"))
    return WINDOW_START[weekday] <= dt.time(h, m) <= WINDOW_END[weekday]


def top_cheapest(buses: list[dict], n: int = TOP_N) -> list[dict]:
    seen, unique = set(), []
    for b in buses:
        k = (b["operator"], b["departure"], b["price"])
        if k not in seen:
            seen.add(k)
            unique.append(b)
    return sorted(unique, key=lambda b: (b["price"], b["departure"]))[:n]


def evaluate(state: dict, observations: list[dict], now_iso: str):
    """Returns (drops, baselines). Mutates state: min price only ever decreases."""
    drops, baselines = [], []
    for obs in observations:
        if not obs["top"]:
            continue
        k = f"{obs['route_key']}|{obs['date']}"
        best = obs["top"][0]
        prev = state.get(k)
        rec = {"min": best["price"], "bus": f"{best['operator']} {best['departure']}", "at": now_iso}
        if prev is None:
            state[k] = rec
            baselines.append(obs)
        elif best["price"] < prev["min"]:
            drops.append((obs, prev["min"]))
            state[k] = rec
    return drops, baselines


def prune_state(state: dict, today: dt.date) -> None:
    for k in list(state):
        d = dt.datetime.strptime(k.split("|")[1], "%d-%b-%Y").date()
        if d < today:
            del state[k]


def fmt_obs(obs: dict) -> str:
    day = dt.datetime.strptime(obs["date"], "%d-%b-%Y").strftime("%a %d %b")
    lines = [f"{obs['label']} | {day}"]
    for i, b in enumerate(obs["top"], 1):
        lines.append(f"  {i}. ₹{b['price']} - {b['operator']} ({b['departure']})")
    lines.append(f"  {obs['url']}")
    return "\n".join(lines)


def build_message(drops, baselines) -> str | None:
    parts = []
    if drops:
        parts.append("📉 NEW LOWEST PRICE")
        for obs, old in drops:
            parts.append(f"(was ₹{old}, now ₹{obs['top'][0]['price']})\n{fmt_obs(obs)}")
    if baselines:
        parts.append("👀 Now tracking (baseline prices)")
        parts.extend(fmt_obs(o) for o in baselines)
    return "\n\n".join(parts) if parts else None


# ------------------------------------------------------------------- scraping
def smooth_scroll(page, total_distance=6000, step=500, delay_ms=300):
    scrolled = 0
    while scrolled < total_distance:
        current_step = min(step, total_distance - scrolled)
        page.mouse.wheel(0, current_step)
        scrolled += current_step
        page.wait_for_timeout(delay_ms)

def scrape_page(page, url: str, tag: str) -> list[dict]:
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    try:
        page.wait_for_selector(CARD_SELECTOR, timeout=45_000)
    except Exception:
        body = page.inner_text("body")[:2000].lower()
        if "no buses found" in body or "no bus" in body:
            return []
        save_debug(page, tag)
        raise RuntimeError("bus list never appeared (blocked or page layout changed)")

    # results are lazy-loaded; scroll until the card count stops growing
    last = -1
    for _ in range(25):
        count = page.locator(CARD_SELECTOR).count()
        if count == last:
            break
        last = count
        #page.mouse.wheel(0, 6000)
        smooth_scroll(page)
        page.wait_for_timeout(1200)

    buses = []
    for card in page.locator(CARD_SELECTOR).all():
        def txt(sel):
            loc = card.locator(sel).first
            return loc.inner_text() if loc.count() else ""
        parsed = parse_card(card.inner_text(), txt(FARE_SELECTOR), txt(NAME_SELECTOR))
        if parsed:
            buses.append(parsed)
    if not buses:
        save_debug(page, tag)
    return buses


def save_debug(page, tag: str) -> None:
    DEBUG_DIR.mkdir(exist_ok=True)
    try:
        page.screenshot(path=str(DEBUG_DIR / f"{tag}.png"), full_page=True)
        (DEBUG_DIR / f"{tag}.html").write_text(page.content(), encoding="utf-8")
    except Exception:
        pass


def collect(today: dt.date) -> tuple[list[dict], int, int]:
    from playwright.sync_api import sync_playwright

    observations, attempted, failed = [], 0, 0
    with sync_playwright() as p:
        # On GitHub Actions: real Google Chrome (BROWSER_CHANNEL=chrome) running
        # headed under xvfb, optionally through an Indian proxy (PROXY_SERVER).
        launch_kwargs = {
            "headless": False,
            "args": ["--disable-blink-features=AutomationControlled", "--disable-http2"],
        }
        if os.getenv("BROWSER_CHANNEL"):
            launch_kwargs["channel"] = os.environ["BROWSER_CHANNEL"]
        if os.getenv("PROXY_SERVER"):
            launch_kwargs["proxy"] = {
                "server": os.environ["PROXY_SERVER"],
                "username": os.getenv("PROXY_USER") or None,
                "password": os.getenv("PROXY_PASS") or None,
            }
        browser = p.chromium.launch(**launch_kwargs)
        ctx = browser.new_context(
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            viewport={"width": 1366, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
        )
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
        page = ctx.new_page()
        for route in ROUTES:
            for d in upcoming_dates(route["weekday"], WEEKS_AHEAD, today):
                ds = d.strftime("%d-%b-%Y")
                url = route["url"].replace("{d}", ds)
                attempted += 1
                try:
                    buses = scrape_page(page, url, f"{route['key']}_{ds}")
                    window = [b for b in buses if in_window(b["departure"],route["weekday"])]
                    top = top_cheapest(window)
                    with open(f'{route['label']}_{d}.txt','w') as f :
                        for buss in top :
                            f.write(f'{buss['operator']} - {buss['departure']} - Rs.{buss['price']}\n')
                        f.write(f'\nLast Updated : {dt.datetime.now(IST)}')

                    print(f"[ok] {route['label']} {ds}: {len(buses)} buses, "
                          f"{len(window)} in window, cheapest={top[0]['price'] if top else '-'}")
                    observations.append({"route_key": route["key"], "label": route["label"],
                                         "date": ds, "url": url, "top": top})
                except Exception as e:
                    failed += 1
                    print(f"[fail] {route['label']} {ds}: {e}", file=sys.stderr)
                time.sleep(random.uniform(3, 7))
        browser.close()
    return observations, attempted, failed


# -------------------------------------------------------------------- alerting
def send_telegram(text: str) -> bool:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    for i in range(0, len(text), 4000):
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": 'Hello' + text[i:i + 4000], "disable_web_page_preview": True},
            timeout=30,
        )
        r.raise_for_status()
    return True


def send_email(text: str) -> bool:
    host, to = os.getenv("SMTP_HOST"), os.getenv("EMAIL_TO")
    user, pw = os.getenv("SMTP_USER"), os.getenv("SMTP_PASS")
    if not (host and to and user and pw):
        return False
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = "Redbus price alert", user, to
    msg.set_content(text)
    with smtplib.SMTP_SSL(host, int(os.getenv("SMTP_PORT") or 465)) as s:
        s.login(user, pw)
        s.send_message(msg)
    return True


def alert(text: str) -> None:
    sent = False
    for fn in (send_telegram, send_email):
        try:
            sent = fn(text) or sent
        except Exception as e:
            print(f"[alert error] {fn.__name__}: {e}", file=sys.stderr)
    if not sent:
        print("[warn] no alert channel configured/working; message below:\n" + text)


# ------------------------------------------------------------------------ main
def main() -> int:
    now = dt.datetime.now(IST)
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    observations, attempted, failed = collect(now.date())

    drops, baselines = evaluate(state, observations, now.isoformat(timespec="minutes"))
    prune_state(state, now.date())
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))

    msg = build_message(drops, baselines)
    if msg:
        alert(msg)

    if attempted and failed == attempted:
        print("All pages failed - likely blocked by redbus.", file=sys.stderr)
        return 1  # makes the GitHub Actions run fail, so you get notified
    return 0


if __name__ == "__main__":
    sys.exit(main())
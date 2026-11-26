# Redbus price watcher

Tracks the cheapest evening buses (18:30–23:59) for:
- **Fri**: SIPCOT Siruseri → Puducherry
- **Sun**: Puducherry → SIPCOT Siruseri

for the next 4 Fridays/Sundays (`WEEKS_AHEAD` in `scraper.py`). Every 6 hours it takes the 3 cheapest
buses per date and sends a Telegram alert when the cheapest fare is a new all-time low for that date.
Lowest prices are stored in `state/state.json` (committed back by the workflow).

## Setup
1. Telegram: message **@BotFather** → `/newbot` → copy the token. Send any message to your new bot, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.
2. Push this folder to a GitHub repo. In *Settings → Secrets and variables → Actions* add
   `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
   (Optional email fallback: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `EMAIL_TO`.)
3. *Actions → redbus-price-watch → Run workflow* to test. First run sends a "Now tracking" baseline message.

## Notes
- Schedule is `0 */6 * * *` UTC (05:30/11:30/17:30/23:30 IST); GitHub may delay runs a few minutes.
- If redbus blocks GitHub's IPs or changes its markup, the run fails (you get GitHub's failure email) and
  screenshots/HTML are saved in the `debug` artifact of that run. Selectors are at the top of `scraper.py`.
- Local test of the logic: `python test_logic.py`

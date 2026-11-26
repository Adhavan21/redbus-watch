import datetime as dt
from scraper import *

# Fridays/Sundays from Thu 26 Nov 2026
t = dt.date(2026, 11, 26)
assert upcoming_dates(4, 2, t) == [dt.date(2026,11,27), dt.date(2026,12,4)]
assert upcoming_dates(6, 2, t) == [dt.date(2026,11,29), dt.date(2026,12,6)]

assert in_window("18:30") and in_window("23:59") and not in_window("18:29") and not in_window("02:00")
c = parse_card("Orange Travels\n21:30 06:00 8h 30m\n₹1,200 ₹999\nAC Sleeper", fare_text="₹999")
assert c == {"operator": "Orange Travels", "departure": "21:30", "price": 999}, c

buses = [{"operator":"A","departure":"19:00","price":700},{"operator":"B","departure":"20:00","price":500},
         {"operator":"B","departure":"20:00","price":500},{"operator":"C","departure":"21:00","price":900},
         {"operator":"D","departure":"22:00","price":600}]
top = top_cheapest(buses)
assert [b["price"] for b in top] == [500, 600, 700]

st = {}
obs = [{"route_key":"r","label":"L","date":"27-Nov-2026","url":"u","top":top}]
d, b = evaluate(st, obs, "now"); assert not d and len(b) == 1
d, b = evaluate(st, obs, "now"); assert not d and not b          # same price -> silent
obs[0]["top"] = [{"operator":"Z","departure":"20:00","price":450}]
d, b = evaluate(st, obs, "now"); assert len(d) == 1 and st["r|27-Nov-2026"]["min"] == 450
obs[0]["top"] = [{"operator":"Z","departure":"20:00","price":800}]
d, b = evaluate(st, obs, "now"); assert not d and st["r|27-Nov-2026"]["min"] == 450  # rise keeps min
prune_state(st, dt.date(2026,11,28)); assert not st
print(build_message([(obs[0], 500)], []))
print("all ok")

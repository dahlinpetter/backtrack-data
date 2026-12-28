"""Probe: are the trains on Østerport's live board the same Öresund trains we see at København H and Ørestad? Prints a summary."""
import os, sys, json
sys.path.insert(0, ".")
import collect
key = os.environ["TRAFIKLAB_KEY"].strip()
boards = {}
for name, sid in [("Østerport", "860000650"), ("København H", "860000626"), ("Ørestad", None)]:
    if not sid:
        cache = collect.load_json(collect.STATIONS_CACHE, {}); sid = cache.get(name, {}).get("id")
    b = collect.http_get_json(f"{collect.API}/arrivals/{sid}?key={key}")
    boards[name] = {(c.get("trip") or {}).get("trip_id"): c for c in b.get("arrivals", [])}
    print(name, sid, len(boards[name]), "arrivals", flush=True)
ex = next(iter(boards["Østerport"].values()), None)
if ex: print("one Østerport call:", json.dumps({k: ex.get(k) for k in ("route", "trip", "agency", "scheduled", "realtime", "delay", "is_realtime")}, ensure_ascii=False)[:700])
both = set(boards["Østerport"]) & set(boards["København H"])
print("trips at both Østerport and København H:", len(both), "of", len(boards["Østerport"]))
for t in list(both)[:8]:
    a, b = boards["København H"][t], boards["Østerport"][t]
    print(" ", (a.get("route") or {}).get("designation"), (a.get("route") or {}).get("direction"), "| Kbh H", a.get("scheduled")[11:16], a.get("delay"), "| Østerport", b.get("scheduled")[11:16], b.get("delay"))
both2 = set(boards["Østerport"]) & set(boards["Ørestad"])
print("trips at both Østerport and Ørestad:", len(both2))

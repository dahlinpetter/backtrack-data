"""Probe: does Trafiklab's realtime API have Østerport/Nørreport, with live delays for the Öresund trains? Prints a summary."""
import os, sys, urllib.parse
sys.path.insert(0, ".")
import collect
key = os.environ["TRAFIKLAB_KEY"].strip()
for name in ["Østerport", "Nørreport", "København H"]:
    res = collect.http_get_json(f"{collect.API}/stops/name/{urllib.parse.quote(name)}?key={key}")
    gs = [g for g in res.get("stop_groups", []) if "TRAIN" in g.get("transport_modes", [])][:3]
    print(name, "->", [(g["name"], g["id"]) for g in gs], flush=True)
    if not gs: continue
    for ep in ("arrivals", "departures"):
        b = collect.http_get_json(f"{collect.API}/{ep}/{gs[0]['id']}?key={key}")
        calls = b.get(ep, [])
        trains = [c for c in calls if (c.get("route") or {}).get("transport_mode") == "TRAIN"]
        rt = [c for c in trains if c.get("is_realtime")]
        sample = [((c.get("route") or {}).get("designation"), (c.get("trip") or {}).get("trip_id", "")[-6:], c.get("scheduled"), c.get("realtime"), c.get("delay"), ((c.get("agency") or {}).get("name"))) for c in trains[:6]]
        print(f"  {ep}: {len(calls)} calls, {len(trains)} trains, {len(rt)} realtime; sample {sample}", flush=True)

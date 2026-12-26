"""One-off study: how often are Skåne buses 20+ minutes late at commute times?

Reads Skånetrafiken's GTFS-Realtime history from Trafiklab KoDa (the same archive the train data comes from),
keeps every bus trip seen in the given hours, and stores per trip: line, the stop where it was last seen
(its final stop as far as the feed tells), and its delay there, plus Höllviken and Malmö stop details.

    KODA_KEY=... python tools/bus_study.py --start 2026-10-27 --end 2026-11-05 --hours 5-8,14-17 --out part.json
    python tools/bus_study.py --combine part*.json --out study
"""
import argparse, csv, json, os, sys, tempfile, time, glob
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import koda_backfill as kb  # get(), extract(), BASE, OPERATOR

TZ = ZoneInfo("Europe/Stockholm")
BUS_TYPES = {3} | set(range(700, 718))


def load_static(key, day, work):
    arch = work / "static.bin"
    if not kb.get(f"{kb.BASE}/gtfs-static/{kb.OPERATOR}?date={day}", key, dest=arch, tries=20, wait=30):
        raise RuntimeError(f"no static {day}")
    d = work / "static"
    if d.exists():
        import shutil; shutil.rmtree(d)
    d.mkdir()
    kb.extract(arch, d)
    stops, routes, trips = {}, {}, {}
    with open(next(d.rglob("stops.txt")), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            stops[r["stop_id"]] = r["stop_name"].strip()
    with open(next(d.rglob("routes.txt")), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if int(r.get("route_type") or 0) in BUS_TYPES:
                routes[r["route_id"]] = (r.get("route_short_name") or "").strip(), (r.get("route_long_name") or "").strip(), int(r.get("route_type") or 0)
    with open(next(d.rglob("trips.txt")), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["route_id"] in routes:
                trips[r["trip_id"]] = (r["route_id"], (r.get("trip_headsign") or "").strip())
    import shutil; shutil.rmtree(d, ignore_errors=True)
    return stops, routes, trips


def parse_hour(files, trips, acc, step):
    from google.transit import gtfs_realtime_pb2
    files = sorted(files)
    for path in files[::step] + files[-1:]:
        msg = gtfs_realtime_pb2.FeedMessage()
        try:
            msg.ParseFromString(Path(path).read_bytes())
        except Exception:
            continue
        for ent in msg.entity:
            if not ent.HasField("trip_update"):
                continue
            tu = ent.trip_update
            tid = tu.trip.trip_id
            if tid not in trips:
                continue
            k = tu.trip.start_date + "|" + tid
            t = acc.setdefault(k, {"c": 0, "s": {}})
            if tu.trip.schedule_relationship == 3:
                t["c"] = 1
            for su in tu.stop_time_update:
                ev = su.arrival if su.HasField("arrival") and su.arrival.time else su.departure if su.HasField("departure") and su.departure.time else None
                if ev is None:
                    continue
                # [stop_id, actual time, delay seconds]; the last snapshot that mentions a stop wins
                t["s"][su.stop_sequence] = [su.stop_id, ev.time, ev.delay]


def collect(a):
    key = os.environ["KODA_KEY"].strip()
    work = Path(tempfile.mkdtemp())
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    hours = kb.parse_hours(a.hours)
    out, days_ok, days_missing = [], [], []
    stops = routes = trips = None
    static_day = None
    day = start
    while day <= end:
        if day.weekday() < 5:
            if static_day is None or (day - static_day).days >= 7:
                try:
                    stops, routes, trips = load_static(key, day.isoformat(), work); static_day = day
                except Exception as e:
                    print(f"::warning::static {day}: {e}", flush=True)
                    if stops is None:
                        day += timedelta(days=1); continue
            acc, got = {}, 0
            for h in hours:
                arch = work / f"rt_{h}.bin"; d = work / f"rt_{h}"
                try:
                    if not kb.get(f"{kb.BASE}/gtfs-rt/{kb.OPERATOR}/TripUpdates?date={day}&hour={h:02d}", key, dest=arch, tries=24, wait=30):
                        continue
                    d.mkdir(exist_ok=True); kb.extract(arch, d)
                    parse_hour([p for p in d.rglob("*") if p.is_file()], trips, acc, a.step); got += 1
                except Exception as e:
                    print(f"::warning::{day} {h}h: {str(e)[:120]}", flush=True)
                finally:
                    import shutil; shutil.rmtree(d, ignore_errors=True)
                    try: arch.unlink()
                    except Exception: pass
            (days_ok if got == len(hours) else days_missing).append(day.isoformat())
            for k, t in acc.items():
                sd, tid = k.split("|", 1)
                rid, head = trips[tid]
                seq = sorted(t["s"])
                if not seq:
                    continue
                st = [[stops.get(t["s"][q][0], t["s"][q][0]), t["s"][q][1], t["s"][q][2]] for q in seq]
                last = st[-1]
                hv = next((x for x in st if "höllviken" in x[0].lower()), None)
                mc = next((x for x in reversed(st) if x[0].lower().startswith(("malmö c", "malmö central"))), None)
                ml = next((x for x in reversed(st) if x[0].lower().startswith("malmö")), None)
                sched_last = last[1] - last[2]
                out.append({"d": day.isoformat(), "r": routes[rid][0], "rl": routes[rid][1], "rt": routes[rid][2], "h": head, "c": t["c"],
                            "last": [last[0], sched_last, round(max(last[2], 0) / 60)],
                            "hv": [hv[0], hv[1] - hv[2], round(max(hv[2], 0) / 60)] if hv else None,
                            "mc": [mc[0], mc[1] - mc[2], round(max(mc[2], 0) / 60)] if mc else None,
                            "ml": [ml[0], ml[1] - ml[2], round(max(ml[2], 0) / 60)] if ml else None,
                            "n": len(st)})
            print(f"{day}: {got}/{len(hours)} hours, {len(acc)} bus trips", flush=True)
        day += timedelta(days=1)
    Path(a.out).write_text(json.dumps({"trips": out, "ok": days_ok, "missing": days_missing}))


def local(ts):
    dt = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(TZ)
    return dt.hour * 60 + dt.minute


def combine(a):
    trips, ok, missing = [], [], []
    for f in a.combine:
        j = json.loads(Path(f).read_text()); trips += j["trips"]; ok += j["ok"]; missing += j["missing"]
    lvl = lambda m: 100 if m >= 60 else 75 if m >= 40 else 50 if m >= 20 else 0
    peak = lambda m: 360 <= m < 570 or 900 <= m < 1140  # 06:00–09:30, 15:00–19:00 local

    def stats(rows, idx):
        rows = [r for r in rows if r[idx] and peak(local(r[idx][1]))]
        n = len(rows); c = sum(r["c"] for r in rows)
        l20 = [r for r in rows if not r["c"] and r[idx][2] >= 20]
        days = sorted({r["d"] for r in l20})
        return {"trips": n, "cancelled": c, "late20": len(l20), "late40": sum(r[idx][2] >= 40 for r in l20), "late60": sum(r[idx][2] >= 60 for r in l20),
                "share20": round(100 * len(l20) / n, 2) if n else 0, "days_with_late20": len(days), "value_pct_sum": sum(lvl(r[idx][2]) for r in l20)}

    by_line = {}
    for r in trips:
        by_line.setdefault((r["r"], r["rl"]), []).append(r)
    lines = []
    for (name, long_), rows in by_line.items():
        s = stats(rows, "last"); s.update(line=name, name=long_, type=rows[0]["rt"])
        if s["trips"] >= 40:
            lines.append(s)
    lines.sort(key=lambda s: -s["share20"])

    # Höllviken → Malmö: trips that stop in Höllviken and later in Malmö (arrival delay at the last Malmö stop and at Malmö C)
    hm = [r for r in trips if r["hv"] and r["ml"] and r["ml"][1] > r["hv"][1]]
    mh = [r for r in trips if r["hv"] and r["ml"] and r["ml"][1] < r["hv"][1]]
    def corridor(rows, idx, org):
        per = {}
        for r in rows:
            per.setdefault(r["r"], []).append(r)
        res = {"all": stats(rows, idx), "lines": {k: stats(v, idx) for k, v in per.items()}}
        late = [r for r in rows if r[idx] and peak(local(r[idx][1])) and not r["c"] and r[idx][2] >= 20]
        res["examples"] = sorted([[r["d"], r["r"], "%02d:%02d" % divmod(local(r[idx][1]), 60), r[idx][0], r[idx][2]] for r in late])[-40:]
        # per-commuter view: one fixed departure every weekday; how many late arrivals in the period?
        dep = {}
        for r in rows:
            if r[idx] and peak(local(r[idx][1])) and not r["c"]:
                k = (r["r"], "%02d:%02d" % divmod(local(r[org][1]), 60))
                dep.setdefault(k, []).append(r[idx][2])
        res["by_departure"] = sorted([{"line": k[0], "dep": k[1], "days": len(v), "late20": sum(x >= 20 for x in v), "max": max(v)} for k, v in dep.items() if len(v) >= 10],
                                     key=lambda x: -x["late20"])[:25]
        return res
    out = {"period": [min(ok + missing), max(ok + missing)] if ok + missing else None, "weekdays_complete": len(set(ok)), "weekdays_incomplete": sorted(set(missing)),
           "bus_trips": len(trips), "lines": lines,
           "hollviken_to_malmo": {"last_malmo_stop": corridor(hm, "ml", "hv"), "malmo_c": corridor([r for r in hm if r["mc"]], "mc", "hv")},
           "malmo_to_hollviken": corridor(mh, "hv", "ml")}
    Path(a.out + ".json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps({k: out[k] for k in ("period", "weekdays_complete", "bus_trips")}))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start"); ap.add_argument("--end"); ap.add_argument("--hours", default="5-8,14-17")
    ap.add_argument("--step", type=int, default=4); ap.add_argument("--out", required=True)
    ap.add_argument("--combine", nargs="*")
    a = ap.parse_args()
    combine(a) if a.combine else collect(a)

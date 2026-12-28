"""Every train on the Lund–Malmö–Copenhagen stretch, all day, every day, from Trafikverket's open API.

Feeds the app's "Any trip" lookup for days the KoDa history doesn't cover yet (it lags a week or more),
and for evenings and weekends the live log never sees.

    TRAFIKVERKET_KEY=... python tools/anytrip.py            # today and yesterday (Swedish time)
    TRAFIKVERKET_KEY=... python tools/anytrip.py 70         # backfill: the last 70 days, skipping days already saved
    FORCE=1 ... python tools/anytrip.py 25                   # re-fetch saved days too (e.g. after adding stops)

Writes data/anytrip/YYYY-MM-DD.json in the same shape as delays.json:
  {"day", "updated", "stops", "trains": [{"d","n","c","s":[[stop, sched_arr, arr_delay, sched_dep, dep_delay], ...]}]}
Times are minutes after midnight on the train's day; delays are minutes, or null when the train hasn't got there yet.
"c" is 1 only when the train is cancelled at all our stops; a stop where only that part was cancelled carries a 6th value:
2 = cancelled there both ways, 3 = the arrival there cancelled (you can't get off), 4 = the departure cancelled (can't get on).
Trafikverket only reports Swedish stations. For trains that run to or from Denmark, Kastrup, Ørestad and København H are
added from the usual running time to Hyllie (learned from the KoDa history), with the delay measured at Hyllie; such stops
carry a 6th value 1 ("estimated").
Files older than KEEP_DAYS are deleted.
"""
import json, os, sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, str(Path(__file__).parent))
from trv_route import ask

TZ = ZoneInfo("Europe/Stockholm")
STOPS = ["Lund C", "Malmö C", "Triangeln", "Hyllie", "Kastrup", "Ørestad", "København H",  # same order as delays.json
         "Eslöv", "Höör", "Hässleholm C", "Osby", "Älmhult"]  # Malmö–Älmhult line, appended so older indexes stay valid
LINE = set(range(7, len(STOPS)))  # stops beyond the Öresund stretch: the live log (delays.json) doesn't collect these
NAMES = {"Lund C": ["Lund C", "Lund"], "Malmö C": ["Malmö C", "Malmö"], "Triangeln": ["Triangeln", "Malmö Triangeln"],
         "Hyllie": ["Hyllie"], "Kastrup": ["Kastrup", "Københavns Lufthavn", "Kastrup lufthavn"], "Ørestad": ["Ørestad"],
         "København H": ["København H", "Köpenhamn H", "København"],
         "Eslöv": ["Eslöv"], "Höör": ["Höör"], "Hässleholm C": ["Hässleholm C", "Hässleholm"], "Osby": ["Osby"], "Älmhult": ["Älmhult"]}
KEEP_DAYS = 75
HYLLIE = STOPS.index("Hyllie")
# minutes between Hyllie and each Danish stop: (towards Denmark, towards Sweden), median from the KoDa history
DK_OFFSET = {STOPS.index("Kastrup"): (14, 12), STOPS.index("Ørestad"): (21, 20), STOPS.index("København H"): (29, 28)}
OUT = Path(__file__).resolve().parents[1] / "data" / "anytrip"
OUT.mkdir(parents=True, exist_ok=True)


def signatures():
    sig = {}
    for stop, names in NAMES.items():
        for nm in names:
            q = (f'<QUERY objecttype="TrainStation" schemaversion="1.4"><FILTER><EQ name="AdvertisedLocationName" value="{nm}"/></FILTER>'
                 f'<INCLUDE>LocationSignature</INCLUDE></QUERY>')
            st = ask(q).get("TrainStation", [])
            if st:
                sig[st[0]["LocationSignature"]] = STOPS.index(stop)
                print(f"{stop}: {st[0]['LocationSignature']}", flush=True)
                break
        else:
            print(f"{stop}: not in Trafikverket's station list, skipped", flush=True)
    return sig


def fetch(sig, d):
    """All advertised arrivals and departures at our stops whose advertised time falls on day d (local)."""
    n = d + timedelta(days=1)
    locs = "".join(f'<EQ name="LocationSignature" value="{s}"/>' for s in sig)
    inc = "".join(f"<INCLUDE>{f}</INCLUDE>" for f in ["AdvertisedTrainIdent", "AdvertisedTimeAtLocation", "TimeAtLocation", "Canceled",
                                                          "ActivityType", "LocationSignature", "ScheduledDepartureDateTime", "FromLocation", "ToLocation", "InformationOwner"])
    q = (f'<QUERY objecttype="TrainAnnouncement" schemaversion="1.9" limit="20000"><FILTER><AND><OR>{locs}</OR>'
         f'<EQ name="Advertised" value="true"/><GTE name="AdvertisedTimeAtLocation" value="{d}T00:00:00"/>'
         f'<LT name="AdvertisedTimeAtLocation" value="{n}T00:00:00"/></AND></FILTER>{inc}</QUERY>')
    return ask(q).get("TrainAnnouncement", [])


def build(sig, d, rows):
    trains = {}
    for r in rows:
        day = (r.get("ScheduledDepartureDateTime") or r["AdvertisedTimeAtLocation"])[:10]
        t = trains.setdefault((day, r["AdvertisedTrainIdent"]), {"d": day, "n": r["AdvertisedTrainIdent"], "c": 0, "_s": {}, "dk": None, "o": ""})
        if r.get("InformationOwner"):
            t["o"] = r["InformationOwner"].strip()
        locs = lambda k: [x.get("LocationName", "") for x in r.get(k, [])]
        if any(x.startswith("Dk.") for x in locs("ToLocation")):
            t["dk"] = "to"
        elif any(x.startswith("Dk.") for x in locs("FromLocation")):
            t["dk"] = "from"
        adv = datetime.fromisoformat(r["AdvertisedTimeAtLocation"])
        mins = adv.hour * 60 + adv.minute + (date.fromisoformat(adv.date().isoformat()) - date.fromisoformat(day)).days * 1440
        delay = None
        if r.get("TimeAtLocation"):
            delay = round((datetime.fromisoformat(r["TimeAtLocation"]) - adv).total_seconds() / 60)
        st = t["_s"].setdefault(sig[r["LocationSignature"]], [None, None, None, None])
        # per stop and per direction: long trains are often cancelled on one part only (beyond Älmhult, over the bridge),
        # e.g. ending at Malmö C: the arrival there runs, only the departure onwards is cancelled
        x = t.setdefault("_x", {}).setdefault(sig[r["LocationSignature"]], {})
        x["a" if r["ActivityType"] == "Ankomst" else "d"] = bool(r.get("Canceled"))
        if r["ActivityType"] == "Ankomst":
            st[0], st[1] = mins, delay
        else:
            st[2], st[3] = mins, delay
    out = []
    for t in trains.values():
        if len(t["_s"]) < 2:  # only trains that run between two of our stops
            continue
        def flag(x):  # 2 = cancelled here both ways, 3 = can't get off here (arrival cancelled), 4 = can't get on here
            if not x or not any(x.values()):
                return 0
            if all(x.values()):
                return 2
            return 3 if x.get("a") else 4
        fl = {i: flag(t.get("_x", {}).get(i)) for i in t["_s"]}
        t["c"] = 1 if all(v == 2 for v in fl.values()) else 0  # the whole train (at our stops) cancelled
        s = []
        for i, (sa, ad, sd, dd) in t["_s"].items():
            sa = sa if sa is not None else sd
            sd = sd if sd is not None else sa
            ad = ad if ad is not None else (dd if sa == sd else None)
            dd = dd if dd is not None else ad
            s.append([i, sd, ad, sa, dd] + ([fl[i]] if fl[i] and not t["c"] else []))  # stop, dep, arr delay, arr, dep delay[, 2/3/4 cancelled here]
        h = next((x for x in s if x[0] == HYLLIE), None)
        if h and t["dk"]:
            for i, (to_dk, to_se) in DK_OFFSET.items():
                if any(x[0] == i for x in s):
                    continue
                if t["dk"] == "to":  # leaves Hyllie for Denmark: arrival there estimated from Hyllie's departure
                    m = h[1] + to_dk
                    s.append([i, m, h[4], m, h[4], 2 if len(h) > 5 and h[5] in (2, 4) else 1])
                else:  # comes from Denmark: departure estimated from the arrival at Hyllie
                    m = h[3] - to_se
                    s.append([i, m, None, m, None, 2 if len(h) > 5 and h[5] in (2, 3) else 1])
        s.sort(key=lambda x: x[1])
        out.append({"d": t["d"], "n": t["n"], "c": t["c"], "s": s, "o": t["o"]})
    out.sort(key=lambda t: t["s"][0][1])
    return out


def real_dk(trains, day):
    """Swap estimated Danish stops for real ones from the Trafiklab live log (delays.json), where it saw the train."""
    f = OUT.parent / "delays.json"
    if not f.exists():
        return 0
    live = json.loads(f.read_text())
    if live.get("example"):
        return 0
    names = live["stops"]
    seen = {(t["d"], str(t["n"])): t for t in live["trains"] if t["d"] == day}
    n = 0
    for t in trains:
        lt = seen.get((t["d"], str(t["n"])))
        if not lt:
            continue
        real = {STOPS.index(names[x[0]]): x for x in lt["s"] if names[x[0]] in STOPS}
        for k, x in enumerate(t["s"]):
            if len(x) > 5 and x[5] == 1 and x[0] in real:
                r = real[x[0]]
                if r[2] is None and r[4] is None:
                    continue
                t["s"][k] = [x[0], r[1], r[2], r[3], r[4] if len(r) > 4 else None]
                n += 1
        # Danish stops Trafikverket left out (since 15 Dec 2026 no train from Denmark into Sweden gets them,
        # so the app's Other trips lost every trip from Copenhagen): take them from the live log
        have = {x[0] for x in t["s"]}
        add = [[i, r[1], r[2], r[3], r[4] if len(r) > 4 else None] for i, r in real.items() if i in DK_OFFSET and i not in have]
        if add:
            t["s"] = sorted(t["s"] + add, key=lambda x: x[1])
            n += len(add)
    return n


def main():
    back = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    today = datetime.now(TZ).date()
    sig = signatures()
    days = [today - timedelta(days=k) for k in range(back, -1, -1)]
    for d in days:
        f = OUT / f"{d}.json"
        if back > 1 and f.exists() and d < today - timedelta(days=1) and not os.environ.get("FORCE"):
            continue
        rows = fetch(sig, d)
        trains = [t for t in build(sig, d, rows) if t["d"] == d.isoformat()]
        swapped = real_dk(trains, d.isoformat())
        if not trains:
            print(d, "no data", flush=True)
            continue
        doc = {"day": d.isoformat(), "updated": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"), "stops": STOPS, "trains": trains}
        f.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        print(d, len(rows), "announcements,", len(trains), "trains,", swapped, "Danish stops with real times", flush=True)
    for f in OUT.glob("*.json"):
        if f.stem < (today - timedelta(days=KEEP_DAYS)).isoformat():
            f.unlink()
    write_recent_extra(today)


NOT_REGIONAL = ("SJ", "Snälltåget", "VY", "VR", "Tågab", "MTR", "Flix", "Arlanda", "Norrtåg", "DSB")


def regional(owner):
    """Regional trains on the southern-Sweden tickets (Öresundståg, Pågatåg, Krösatåg); SJ and other operators' own trains
    don't take those tickets, so they never count for a claim. Unknown owner (older files) counts as regional."""
    return not owner or not any(owner.startswith(x) for x in NOT_REGIONAL)


def claimable_missing(today, seen, days=61):
    """Trains Trafikverket saw that could be claimed for (cancelled, or 20+ min late somewhere) but that neither the
    official archive (history.json) nor the live log (delays.json) has, over the whole two-month claim window.
    Without this they never reach Your commute (7 Dec QA: 28 such trains, mostly cancelled Pågatåg around Lund–Hyllie).
    Only regional trains through the City Tunnel, the same set the health check compares."""
    known = set()
    for name in ("history.json", "delays.json"):
        p = OUT.parent / name
        if p.exists():
            known |= {(t["d"], str(t["n"])) for t in json.loads(p.read_text()).get("trains", [])}
    tunnel = {STOPS.index("Triangeln"), STOPS.index("Hyllie")}
    add = []
    for k in range(days, -1, -1):
        f = OUT / f"{(today - timedelta(days=k)).isoformat()}.json"
        if not f.exists():
            continue
        doc = json.loads(f.read_text())
        fst = doc.get("stops", STOPS)
        for t in doc.get("trains", []):
            key = (t["d"], str(t["n"]))
            if key in known or key in seen or not regional(t.get("o")):
                continue
            s = [[STOPS.index(fst[x[0]])] + list(x[1:]) for x in t["s"] if fst[x[0]] in STOPS]
            if not any(x[0] in tunnel for x in s):
                continue
            if t.get("c") or max([x[2] or 0 for x in s if len(x) > 2] + [0]) >= 20:
                add.append({"d": t["d"], "n": t["n"], "c": t.get("c", 0), "s": s})
                seen.add(key)
    return add


def write_recent_extra(today, days=30):
    """data/recent_extra.json: trains that call at the Malmö–Älmhult line stops, for days the official history
    (history.json) doesn't have yet. The app merges it with history and the live log, so the line has recent days too."""
    hist = OUT.parent / "history.json"
    have = set()
    if hist.exists():
        h = json.loads(hist.read_text())
        idx = {i for i, n in enumerate(h.get("stops", [])) if STOPS.index(n) in LINE} if all(n in STOPS for n in h.get("stops", [])) else set()
        cnt = {}
        for t in h.get("trains", []):
            if any(x[0] in idx for x in t["s"]):
                cnt[t["d"]] = cnt.get(t["d"], 0) + 1
        have = {d for d, n in cnt.items() if n >= 20}  # history has the line for that day (weekends run fewer trains)
    # fallback: the nightly Malmö C ⇄ Älmhult file (data/trv, since 5 Nov) for days neither source has the line
    trv_f = OUT.parent / "trv" / "malmo-almhult.json"
    trv = json.loads(trv_f.read_text()) if trv_f.exists() else {"days": {}}
    trv_sig = {"Mc": STOPS.index("Malmö C"), "Äh": STOPS.index("Älmhult")}
    out = []
    for k in range(days, -1, -1):
        d = (today - timedelta(days=k)).isoformat()
        if d in have:
            continue
        f = OUT / f"{d}.json"
        got = [t for t in json.loads(f.read_text())["trains"] if any(x[0] in LINE for x in t["s"]) and regional(t.get("o"))] if f.exists() else []
        if not got and d in trv["days"]:
            rows = [r for v in trv["days"][d].values() for r in v]
            got = [t for t in build(trv_sig, date.fromisoformat(d), rows) if regional(t.get("o"))]
        out += [{k: v for k, v in t.items() if k != "o"} for t in got]
    out += claimable_missing(today, {(t["d"], str(t["n"])) for t in out})
    doc = {"example": False, "updated": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"), "stops": STOPS, "trains": out}
    (OUT.parent / "recent_extra.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
    print("recent_extra.json:", len(out), "trains", flush=True)


if __name__ == "__main__":
    main()

"""Probe: does Skånetrafiken's KoDa archive hold real delays at Nørreport/Østerport (past København H)?
Prints counts and a delay comparison only (Dec 2026)."""
import os, sys, csv, tempfile, collections, glob
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import koda_backfill as kb
key = os.environ["KODA_KEY"].strip(); day = sys.argv[1]; hours = [int(h) for h in (sys.argv[2] if len(sys.argv) > 2 else "7,16").split(",")]
work = Path(tempfile.mkdtemp()); arch = work / "s.bin"
if not kb.get(f"{kb.BASE}/gtfs-static/{kb.OPERATOR}?date={day}", key, dest=arch, tries=20, wait=30): sys.exit("no static")
d = work / "st"; d.mkdir(); kb.extract(arch, d); f = lambda n: next(d.rglob(n))
want = {"Østerport": ["österport", "østerport", "osterport"], "Nørreport": ["nørreport", "norreport", "nörreport"], "København H": ["köpenhamn h", "københavn h", "köpenhamn central", "københavn central"]}
stops = {}
for r in csv.DictReader(open(f("stops.txt"), encoding="utf-8-sig")):
    n = r["stop_name"].lower()
    for lab, pats in want.items():
        if any(n.startswith(p) for p in pats): stops[r["stop_id"]] = lab
print("static stops:", sorted(set((v, k) for k, v in stops.items())))
cnt = collections.Counter(stops[r["stop_id"]] for r in csv.DictReader(open(f("stop_times.txt"), encoding="utf-8-sig")) if r["stop_id"] in stops)
print("timetabled stop_times:", dict(cnt))
from google.transit import gtfs_realtime_pb2
seen = collections.Counter(); pairs = []; same = 0
for h in hours:
    a = work / f"rt{h}.bin"
    if not kb.get(f"{kb.BASE}/gtfs-rt/{kb.OPERATOR}/TripUpdates?date={day}&hour={h:02d}", key, dest=a, tries=24, wait=30): print("no rt", h); continue
    rd = work / f"rt{h}"; rd.mkdir(); kb.extract(a, rd)
    files = sorted(glob.glob(str(rd / "**" / "*.pb"), recursive=True)) or sorted(p for p in glob.glob(str(rd / "**" / "*"), recursive=True) if os.path.isfile(p))
    last = {}
    for p in files[::6] + files[-1:]:
        m = gtfs_realtime_pb2.FeedMessage()
        try: m.ParseFromString(Path(p).read_bytes())
        except Exception: continue
        for e in m.entity:
            if not e.HasField("trip_update"): continue
            for su in e.trip_update.stop_time_update:
                lab = stops.get(su.stop_id)
                if not lab: continue
                d0 = su.arrival.delay if su.HasField("arrival") else (su.departure.delay if su.HasField("departure") else None)
                if d0 is None: continue
                last.setdefault(e.trip_update.trip.trip_id, {})[lab] = d0
    for tid, v in last.items():
        for lab in v: seen[lab] += 1
        if "Østerport" in v and "København H" in v:
            pairs.append((v["København H"], v["Østerport"])); same += v["København H"] == v["Østerport"]
print("trips with realtime delays, by stop:", dict(seen))
print(f"trips with both København H and Østerport: {len(pairs)}, identical delay: {same}")
print("sample (Kbh H s, Østerport s):", pairs[:15])
diff = [abs(a - b) for a, b in pairs]
if diff: print("mean |difference| s:", round(sum(diff) / len(diff)), "max:", max(diff))

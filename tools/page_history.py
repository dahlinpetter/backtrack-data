"""Write data/page_history.json: the last ~62 days of history.json, for the Kvitt page."""
import json
from datetime import date, timedelta
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
h = json.loads((ROOT / "data" / "history.json").read_text(encoding="utf-8"))
cut = (date.today() - timedelta(days=62)).isoformat()
h["trains"] = [t for t in h["trains"] if t["d"] >= cut]
# The archive can mark a whole train cancelled when one feed snapshot skipped a stop, even though the train ran
# (14 Dec QA: 222 such trains in a month, e.g. 7 Dec 1031 arrived København H +5 but showed as cancelled).
# Trafikverket's every-train file says per stop: where it saw the train run, keep only its per-stop cancellations.
tv = {}
for f in (ROOT / "data" / "anytrip").glob("*.json"):
    doc = json.loads(f.read_text(encoding="utf-8"))
    for t in doc.get("trains", []):
        if not t.get("c") and any(x[2] is not None for x in t["s"]):
            tv[(t["d"], str(t["n"]))] = {doc["stops"][x[0]]: x[5] for x in t["s"] if len(x) > 5 and (x[5] or 0) >= 2}
fixed = 0
for t in h["trains"]:
    gone = tv.get((t["d"], str(t["n"])))
    if t.get("c") and gone is not None:
        t["c"] = 0; fixed += 1
        for x in t["s"]:
            flag = gone.get(h["stops"][x[0]])
            if flag:
                x[:] = (x + [None] * 5)[:5] + [flag]   # 6th value: cancelled at this stop (2 both ways, 3 arrival, 4 departure)
(ROOT / "data" / "page_history.json").write_text(json.dumps(h, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(len(h["trains"]), "trains from", cut, "·", fixed, "cancel flags corrected from Trafikverket")

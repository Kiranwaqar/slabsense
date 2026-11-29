"""Generate a Grafana comparison snapshot from Member 2's recorded CSV; no invented timestamps."""
import csv
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "results/edge_vs_cloud.csv"
OUTPUT = ROOT / "dashboards/edge-cloud.json"


def build(source=SOURCE):
    raw = source.read_bytes()
    rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    if not rows:
        raise ValueError("Metrics CSV is empty")
    numeric = [k for k in rows[0] if k not in ("mode", "model")]
    for row in rows:
        if row["mode"] not in ("edge", "cloud_only"):
            raise ValueError("Unknown experiment mode")
        for key in numeric:
            row[key] = float(row[key])
            if not math.isfinite(row[key]):
                raise ValueError("Non-finite metric")
        row["scenario"] = f"{row['mode']} / {row['wan_delay_ms']:g} ms added delay"
    # Flux array.from produces ordinary table rows: no database writes or synthetic _time.
    records = ",\n".join("{" + ", ".join(k + ": " + json.dumps(v) for k, v in row.items()) + "}" for row in rows)
    base = 'import "array"\narray.from(rows: [\n' + records + '\n])'
    panels = [{"type":"text", "title":"Member 2 recorded experiments", "options":{"mode":"markdown", "content":
        f"Source: `results/edge_vs_cloud.csv` ? **{len(rows)} recorded runs** ? SHA-256 `{hashlib.sha256(raw).hexdigest()}`. "
        "These are Member 2's existing experiment results, not a new run or live telemetry. "
        "Each scenario shows the median across recorded runs; latency uses the median of per-run p50 values, not a pooled packet median. "
        "WAN delay is artificially added on one host. Bytes exclude TCP/IP and TLS overhead. "
        "The CSV has no timestamps or individual house IDs: these comparisons intentionally ignore the time picker. "
        "All original columns are available below. Live MQTT metrics transport remains pending."}}]
    for title, field, unit in [
        ("Uplink bytes ? median per run", "bytes_sent", "bytes"),
        ("Latency ? median of run p50", "latency_ms_p50", "ms"),
        ("Cloud messages ? median per run", "uplink_messages", "short"),
        ("Raw readings leaving home ? median per run", "raw_readings_up", "short")]:
        query = base + f' |> group(columns: ["scenario"]) |> median(column: "{field}", method: "exact_mean") |> keep(columns: ["scenario", "{field}"]) |> group() |> sort(columns: ["scenario"])'
        panels.append({"title":title,"type":"barchart", "datasource":{"type":"influxdb","uid":"slabsense"},
            "targets":[{"refId":"A","query":query}], "fieldConfig":{"defaults":{"unit":unit},"overrides":[]},
            "options":{"xField":"scenario","orientation":"horizontal","showValue":"always","legend":{"showLegend":False}}})
    panels.append({"title":"All recorded runs ? original CSV columns", "type":"table", "datasource":{"type":"influxdb","uid":"slabsense"},
        "targets":[{"refId":"A","query":base+' |> drop(columns: ["scenario"]) |> sort(columns: ["run", "mode", "wan_delay_ms"])'}],"options":{"showHeader":True}})
    for i, panel in enumerate(panels):
        panel['id']=i+1
        panel['gridPos'] = ({'x':0,'y':0,'w':24,'h':5} if i==0 else
                            {'x':0,'y':23,'w':24,'h':12} if i==5 else
                            {'x':((i-1)%2)*12,'y':5+((i-1)//2)*9,'w':12,'h':9})
    return {"uid":"edge-cloud","title":"SlabSense Edge versus Cloud","schemaVersion":39,"version":2,
            "tags":["SlabSense","recorded experiments"],"panels":panels,"refresh":"",
            "time":{"from":"2026-06-01T00:00:00Z","to":"2026-07-01T00:00:00Z"},"templating":{"list":[]}}


if __name__ == "__main__":
    OUTPUT.write_text(json.dumps(build(), indent=2)+"\n", encoding="utf-8")
    print("Updated", OUTPUT.name, "from", SOURCE.name)

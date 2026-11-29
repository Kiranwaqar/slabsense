# Provisioned dashboards

`household.json`, `edge-cloud.json`, and `multi-house.json` load automatically via
`deploy/grafana/`. Datasource UID is `slabsense`, Flux, bucket/org `slabsense`.
June 2026 is the default simulated range. Energy sums windows; projection panels
use last() within the selected range, separately per house. Blank cross_date means
no crossing. The edge/cloud comparison displays Member 2 recorded CSV experiments, independent of the time picker. See deploy/README.md.

## Refresh recorded comparisons

Run `python -m deploy.build_metrics_dashboard` after Member 2 updates
`results/edge_vs_cloud.csv`. Grafana automatically reloads the mounted JSON; refresh
the browser afterward. No additional plugin, credentials, database fields, or timestamps
are required. The generated Flux array contains the original CSV rows; four bar charts
show medians across runs grouped by mode and added WAN delay, and a table preserves
all original columns. Latency is the median of per-run p50, not a pooled median.
This snapshot is not live telemetry. InfluxDB must still be available to execute Flux.

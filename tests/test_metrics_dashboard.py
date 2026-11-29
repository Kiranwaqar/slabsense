import csv
import json
from pathlib import Path
from deploy.build_metrics_dashboard import build


def test_generated_snapshot_matches_source_and_preserves_runs():
    dashboard=build()
    assert dashboard==json.loads(Path('dashboards/edge-cloud.json').read_text())
    source=list(csv.DictReader(Path('results/edge_vs_cloud.csv').read_text().splitlines()))
    query=dashboard['panels'][-1]['targets'][0]['query']
    records=query.split('array.from(rows: [\n',1)[1].split('\n])',1)[0]
    assert len(records.splitlines())==len(source)==12
    for field in source[0]:
        assert field+':' in records
    assert '_time:' not in records
    assert 'v.timeRange' not in query
    for panel in dashboard['panels'][1:5]:
        q=panel['targets'][0]['query']
        assert 'group(columns: ["scenario"])' in q
        assert 'method: "exact_mean"' in q
    assert 'median of per-run p50' in dashboard['panels'][0]['options']['content']

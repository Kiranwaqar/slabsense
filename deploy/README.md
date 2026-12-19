# Member 4 deployment

Run from the repository root. Requires Docker Desktop with Linux containers and Python 3.

## First run

```powershell
python deploy/setup.py
docker compose up -d --build --wait
```

If certificate setup was interrupted before server.crt was created, resume with
`python deploy/setup.py --certs-only`. Setup refuses to overwrite existing credentials.
Setup selects Compose project slabsense-member4, preserving any older slabsense volumes.
Stop older containers if their ports conflict; do not delete their volumes.
Certificates last 365 days and cover localhost, 127.0.0.1 and the Compose hostname
mosquitto. For renewal, back up the private directory, then replace certificates
with the same CA or distribute the new CA to every client. Never disable verification.

Grafana: http://localhost:3000 (admin; GRAFANA_PASSWORD in your local .env).
Influx: http://localhost:8086 (admin; INFLUX_PASSWORD). Open the SlabSense folder.
Default dashboard dates are June 2026, not the current day. Data at June 4 00:00
closes the final window of the three-day fixture. Fixture bill/projection/alert values
are deliberately synthetic, not model accuracy or tariff evidence.

The optional fixture can be run with `docker compose --profile fixture run --rm fixture`.

```powershell
# Two synthetic houses
docker compose --profile fixture run --rm fixture python -m deploy.fixture --houses h01 h02
# Focused actual TLS MQTT -> writer -> Influx test (reserved house h998)
docker compose --profile test run --build --rm e2e
# Pure mapping tests
python -m venv .venv
.venv/Scripts/python -m pip install -r deploy/requirements.txt
.venv/Scripts/python -m pytest -q tests/test_cloud_writer.py tests/test_schemas.py
# Stop and preserve data
docker compose --profile edge --profile cloud_only --profile multi_house down
```

Do not use `down -v` unless intentionally deleting all stored data. Existing Influx
and Grafana volumes retain their original credentials: editing .env does not rotate
them. If upgrading an earlier insecure local stack, keep its actual Influx token in
.env or perform a deliberate database migration. The stack binds published ports to
loopback. Influx/Grafana HTTP are local development endpoints, not public hosting.

## Real-data demonstration

Grafana is the project's web interface. This demo runs real PRECON household
readings through Member 1's trained CNN, Member 2's edge service, and Member 3's
slab engine. The meter is simulated by replay, appliance values are model estimates,
and the forecast and bill are estimates, not an actual utility bill. See
`slab/README.md` for assumptions and limitations.

After first-run setup and starting the base services, run:

```powershell
docker compose --profile edge up -d --build slab edge
docker compose logs -f slab edge
# In another terminal, once both services say listening:
docker compose --profile edge run --rm replayer samples/h01_30days.csv --days 3 --shift-to 2026-07-01
```

Open http://localhost:3000, sign in with `admin` and the `GRAFANA_PASSWORD` in
`.env`, and open the SlabSense household dashboard. Select house `h01` and set an
absolute time range from 2026-07-01 00:00 to 2026-07-04 00:15 (UTC). The July
timestamps are shifted from June 2018 and keep the demo separate from the June
2026 fixture. A three-day replay takes about 72 seconds at the default speed; allow
time for the model and writer to catch up. Alerts depend on the actual data and
the engine's warning rules, so an empty alert panel is possible. For a longer demo,
change `--days 3` to a number up to 30 and extend the time range.

Use a fresh replay month when rerunning, after restarting both edge and slab. Influx
points persist, so replays into a previously used range can mix with older results.
Normal services publish a window when the next window starts; the final partial
window may not appear until another reading arrives. Their state is in memory, so
do not restart them during a replay.

## Other real-model modes

Choose exactly one processing mode. Start only the named services, wait for the
edge log to say **listening**, and then start the replayer. This matters because the
model loads before subscribing. CPU PyTorch is installed only for these images.

```powershell
docker compose --profile edge up -d --build edge
docker compose logs -f edge
# In another terminal, after listening:
docker compose --profile edge run --rm replayer
```

For cloud-only use `docker compose --profile cloud_only up -d --build cloud-only`,
wait for its listening log, then `docker compose --profile cloud_only run --rm replayer`.
Stop edge before using cloud-only. The 50 ms WAN delay is an emulation, not a measured
network. Both modes currently run on the same Docker host.

```powershell
# Multi-house: same sample under two IDs, NOT independent household evidence
docker compose --profile multi_house up -d --build edge
# Wait for listening, then:
docker compose --profile multi_house run --rm replayer samples/h01_30days.csv samples/h01_30days.csv=h02 --days 3 --shift-to 2026-06-01
```

Do not run `up` with a profile and no service selection: that also starts replayer
without waiting for model readiness. At replay end the last partial window is flushed
only when Member 2's service exits via --exit-after-idle-s; for a finite complete replay,
start edge with `docker compose --profile edge run --rm edge python -m edge.service
--exit-after-idle-s 30` and then run replayer in another terminal. Normal long-running
edge closes windows on the next incoming sample. Interrupted/repeated real replays
have upstream state limitations; reset/restart intentionally before a new experiment.

Existing Member 2 clients accept SLABSENSE_MQTT_HOST, SLABSENSE_MQTT_PORT=8883,
SLABSENSE_MQTT_USERNAME, SLABSENSE_MQTT_PASSWORD and SLABSENSE_MQTT_CA.
Use the matching role credentials from .env and deploy/secrets/ca.crt on the host.
No anonymous/plaintext listener remains. Writer reads only cloud topics; fixture can
write only h01/h02/h998; replayer writes only h01/h02 aggregate; edge and slab have
role-scoped topics across houses. This is a trusted multi-house course gateway, not
per-tenant isolation. Add explicit house ACLs/accounts before deploying to independent homes.
The slab service is wired above; plug credentials are available for the optional
virtual plug, which is not started by this demo. Member 2's comparison script combines replayer and edge roles under one
credential and is not directly supported by these least-privilege role accounts.

## Writer semantics and unresolved contracts

Schemas are loaded unchanged with date/date-time format validation. Topic/payload house
must agree. NaN/Infinity and invalid messages are rejected and ACKed so poison messages
do not block valid traffic. One summary yields one appliance_energy point per appliance;
watts_avg = kwh * 1000 * 60 / window_min. Every point uses the message timestamp.
QoS 1 subscriptions persist for seven days. Database failures are retried without ACK;
shutdown leaves pending messages for broker redelivery. Duplicate writes overwrite the
same measurement/tags/time. Broker queue is finite (100,000); this is not unlimited
outage retention. HTTP write errors, including permanent configuration errors, keep
retrying and are logged; fix credentials/schema conflicts instead of discarding data.
Writer readiness indicates the subscription is acknowledged, not ongoing database health.
Fractional seconds are preserved up to Influx nanosecond precision; finer fractions
are truncated. Existing samples and Member 2 emit whole seconds. Do not run multiple writers with the same client ID.

Influx has no null field: cross_date is stored as an empty string for null, which also
clears an old date on deterministic replay. Projection top_appliance/top_share and alert
cross_date are not stored because they are absent from the agreed database layout.
The contradictory paragraph mentioning raw appliances storage remains unresolved:
this writer follows the topic table and subscribes only to summary/projection/alert.
No contract/schema was changed.

Member 2 writes edge metrics to CSV (persistent edge-metrics volume). No agreed metrics
transport/schema exists, so live metrics remain unavailable. The comparison dashboard instead shows the existing
results/edge_vs_cloud.csv experiments, including all original columns. Regenerate it with
`python -m deploy.build_metrics_dashboard` when the CSV changes; Grafana reloads the JSON.
It groups by mode and added WAN delay and shows medians across runs, without inventing
timestamps or individual house IDs. The time picker does not filter recorded experiments.
Fixtures cannot establish forecasting or tariff correctness; the real-data demo uses
Member 3's engine.

## Troubleshooting

- `docker compose ps` and `docker compose logs writer mosquitto influxdb grafana` show failures.
- TLS failure: use a listed certificate hostname and the generated CA; check expiry.
- Authentication failure: check role/password and original volume credentials. Secrets
  are ignored by Git and excluded from Docker builds. Do not paste .env into reports.
- Empty Grafana: choose simulated dates, correct house, and confirm writer logs and bucket.
- Missing end window: use Member 2's finite idle-exit mode described above.
- Database unavailable: writer retries; do not remove broker volume with pending messages.
- Docker permission error in an agent sandbox requires approved Docker execution;
  Docker Desktop itself may still be running.

# Member 4: deployment, security and cloud integration

## Problem and architecture
SlabSense connects household appliance energy summaries with a 200-kWh usage threshold
view. The deployment path is MQTT summary/projection/alert -> schema validation ->
InfluxDB -> Grafana. Simulated message time makes historical accelerated replay visible.
No raw appliance stream is stored by the cloud writer; the contradictory contracts
paragraph remains a team decision. Related-work claims require Member 1's contribution
and verified references; none are invented here.

## Security and privacy
Mosquitto requires TLS and role credentials. The generated CA signs a server certificate
with explicit local hostnames; clients verify it. ACLs constrain publisher/subscriber
roles, with explicit fixture houses. Credentials, password hashes and private keys are
ignored by Git and excluded from image builds. Public ports bind to loopback. Cross-house
edge/slab accounts assume a trusted course gateway and do not provide tenant isolation.
Summary-only cloud ingestion reduces temporal detail but does not anonymize house data.
Local HTTP database/dashboard endpoints and use of the bootstrap Influx token are demo
limitations; production needs HTTPS, scoped tokens, rotation and secret management.

## Storage and visualization
Each appliance/window has kwh and watts_avg = kwh * 1000 * 60 / window_min. Timestamp
identity makes repeated delivery idempotent. The writer validates schema formats and
house identity; malformed messages are rejected, database failures remain unacknowledged
and retry, and persistent MQTT sessions recover pending QoS 1 deliveries. Cross-date
null is an empty string because Influx does not support null fields. Payload attributes
missing from the agreed layout are deliberately not added as new fields.

Three provisioned dashboards cover household energy/projection/bill/alerts, edge versus
cloud metrics, and multi-house totals. Window energy is summed, while cumulative
projection values use the latest sample per house. Historical dates are explicit.
The comparison dashboard displays Member 2 recorded CSV experiments as four median
comparison charts and a full run table. Added WAN delays remain labelled as emulated.
No timestamps are invented; live metrics transport is still missing. These results
are attributed to Member 2 and are not claimed as rerun by Member 4.

## Evaluation scope and limitations
Pure tests exercise schemas, dates, simulated timestamps, conversion and rejection.
The fixture integration test uses the real TLS MQTT/writer/database path with 288
synthetic 15-minute windows over three days: 864 appliance points, 288 projection
points and one labelled alert. Expected energy is 43.2 kWh. These are fixture expectations,
not measured model/tariff outcomes. Execution results are recorded in deploy/CHECKS.md.
Member 2's CSV metrics and existing report remain attributed to Member 2. Member 3's
engine is now connected in Compose; the real full-system forecast/alert path still
requires a live integration run for verification. Broker queue/session
limits, upstream replay state and lack of per-tenant isolation remain limitations.

## Contribution and conclusion
Member 4 supplies deployment/security, cloud persistence, dashboard provisioning,
fixture integration tests and operating instructions. This makes cloud integration
independently testable while leaving missing forecasting and metrics interfaces explicit.
No model retraining, new dataset downloads or changes to other members' implementations
were needed.

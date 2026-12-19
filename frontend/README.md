# SlabSense frontend

The dashboard queries the same InfluxDB measurements used by Grafana. Its server-side API keeps the InfluxDB token out of browser code. The dashboard polls every 15 seconds, displays the latest projection's simulated timestamp, month-to-date appliance energy estimates, and the latest recorded alert in that month. Alerts are events and do not necessarily represent the current warning state. A connected database may still contain historical replay or fixture data; check its source and timestamp.

## Local demonstration

Run from the repository root after `python deploy/setup.py` (only if setup has not already been done):

```powershell
docker compose --profile frontend up -d --build --wait
docker compose --profile edge up -d --build slab edge
docker compose logs -f slab edge
# In a second terminal, after both say listening:
docker compose --profile edge run --rm replayer samples/h01_30days.csv --days 3 --shift-to 2026-07-01
```

Open http://localhost:3001 and scroll to the dashboard. It can show previously stored results immediately; choose a fresh replay month to avoid mixing earlier fixture or replay points. The latest timestamp can be in the future or past because it is simulated. Data updates as it arrives, once the services publish and write each window. Grafana remains at http://localhost:3000. See `../deploy/README.md` for full replay instructions and limitations. The local frontend is bound to localhost and is intended for a course demo.

## Vercel

Import the repository and set the project Root Directory to `frontend`. The `api/dashboard.js` file is a Vercel serverless function; no separate build is required. Configure server-side environment variables `INFLUX_URL`, `INFLUX_TOKEN`, `INFLUX_ORG`, `INFLUX_BUCKET`, and optionally `SLABSENSE_HOUSE` (default `h01`). Do not use a public prefix for the token; use a read-only, bucket-scoped token for a hosted deployment.

Your current InfluxDB is bound to your own computer's localhost. Vercel cannot reach it, and a Grafana password does not solve this: a separately hosted, securely reachable InfluxDB and running ingestion services are required. The API currently has **no user authentication**: anyone who can access the deployed site can request the configured household's readings. Add appropriate authentication and access control before exposing private household data. A Vercel deployment without configured and reachable InfluxDB displays a disconnected state instead of invented data.

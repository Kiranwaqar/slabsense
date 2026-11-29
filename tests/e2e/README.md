# Fixture integration versus full-system testing

`docker compose --profile test run --build --rm e2e` runs the actual TLS broker,
cloud writer and database path using deterministic synthetic inputs (h998 reserved).
It checks three days: 288 windows, 864 energy points, 288 projections, one labelled
alert, 43.2 kWh total, 400 W AC average, and simulated first/last timestamps.
Repeating the test is idempotent by database point identity. Use an isolated Compose
project/volumes if h998 has been used for unrelated data.

This is NOT a real NILM/slab full-system test. Member 3's missing engine/service blocks
that test. Once available, subscribe before replaying the three-day repository sample,
verify real summary counts against upstream window behavior, and derive expected alerts
from the agreed tariff engine rather than asserting fixture values. No real-system
forecast/alert outcome is claimed here.

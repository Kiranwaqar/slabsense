# End-to-end fixture test

`docker compose --profile test run --build --rm e2e` runs the real TLS broker, cloud writer and InfluxDB path with fixed synthetic inputs (house `h998` is reserved for it).

It checks three simulated days: 288 windows, 864 energy points, 288 projections, one labelled alert, 43.2 kWh in total, a 400 W AC average, and the first and last simulated timestamps. Running it again is safe because points are written with the same identity.

The fixture values test the messaging and storage path only. The full system with the real CNN and slab engine was checked by replaying `samples/h01_30days.csv` through the demo (see the root `README.md`).

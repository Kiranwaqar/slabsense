# 7. Edge service and messaging

My part of the project was the path from the meter to the appliance estimates: a replayer that acts as the smart meter, the edge service that runs the NILM model at the home, and a small virtual smart plug for the actuation step. I also measured how much the edge design saves compared with sending everything to the cloud (Section 10).

## 7.1 Replaying a smart meter

Since we had no hardware, I wrote a replayer (`replayer/replay.py`) that plays back the recorded whole-house power from the PRECON and REWDP datasets as if it were coming from a live meter. For every minute of data it publishes one MQTT message on `slabsense/{house}/aggregate`, for example:

```json
{"ts": "2026-06-01T14:03:00Z", "house": "h01", "p_w": 1840.0}
```

The most important decision here was to put the reading's own timestamp in every message and make the rest of the system use that time instead of the computer's clock. This is what lets us replay a whole month in a few minutes. At the default speed (3600x), 30 days of data takes 12 minutes. I also made sure the replayer gives exactly the same messages in the same order every time it runs with the same input, so our tests and results can be repeated. When several houses are replayed together, their readings are merged in time order.

If the dataset has no reading for a minute, the replayer simply does not send anything for that minute. I did this on purpose because a real meter also drops readings now and then, and I wanted the edge service to deal with that properly.

## 7.2 The edge service

The edge service (`edge/service.py`) plays the role of a small gateway inside the house. Every time a reading arrives it:

1. gives the reading to the NILM model from Section 6 (the model looks at the last 240 minutes);
2. publishes the estimated power of each appliance on `slabsense/{house}/appliances`, once a minute, for the slab engine;
3. keeps adding up the energy of each appliance, and every 15 simulated minutes publishes a `summary` with the kWh used in that window. These summaries are the only thing that goes to the cloud.

I chose MQTT because it is lightweight and built for exactly this kind of device-to-broker messaging. All messages use QoS 1, so each one is delivered at least once. This can occasionally cause a duplicate, so the edge service checks the timestamp and ignores any reading it has already seen.

One problem I found while testing was that if the edge service was restarted, or just took a few seconds to load the model, every reading sent during that time was lost. To fix this I used an MQTT v5 persistent session, so the broker keeps the readings while the service is down. I also changed the service so it only acknowledges a reading after it has finished processing it. To check that this works, I replayed 951 minutes while the edge service was switched off and then started it. All 951 readings were processed and none were lost.

For gaps in the data, I tell the model about short gaps (up to 30 minutes) as missing minutes, so its 240-minute history stays lined up in time. After a longer gap the model's history is cleared and it starts again. Missing minutes are not counted as energy, because I did not want the edge to make up readings that never happened. Every incoming message is also checked against our agreed JSON schema, and anything that does not match is logged and skipped.

To measure latency without changing the agreed message format, the replayer attaches the time it sent each reading as an MQTT v5 user property. The edge service reads this when it publishes the estimate, so the JSON messages stay exactly as in our contract.

## 7.3 Virtual smart plug

When the warning level changes, the slab engine can send a `command` message, for example asking to limit the AC. I wrote a virtual smart plug (`edge/plug.py`) that receives these commands, keeps track of whether each appliance is normal or limited, and logs every change. It is a software stand-in for a real plug with a relay, and it completes the loop of sensing, deciding and acting.

---

# 10.x Evaluation: edge vs cloud-only

To show what the edge design actually saves, I compared two setups using one day (1,440 minutes) of the sample house, replayed through a local Mosquitto broker at 3600x with the real CNN model running on my laptop's CPU:

- **Edge:** the model runs at the home, and only the 15-minute summaries are sent to the cloud.
- **Cloud-only:** every raw reading is sent to the cloud and the model runs there.

Since everything ran on one laptop, there was no real internet connection between the home and the cloud. To account for it, I added a fixed delay of 0, 50 or 150 ms to each reading in the cloud-only setup. These values are assumptions to show the trend, not measurements of a real network. Each setting was run three times. Latency is measured from the moment the meter sends a reading to the moment the appliance estimate is ready where the warning is decided. Byte counts are the size of the MQTT packets (header, topic and JSON), not including TCP/IP or TLS overhead.

| Setup | Added delay | Messages to cloud per day | Bytes to cloud per day | Raw readings leaving the home | Median latency (3 runs) |
| --- | --- | --- | --- | --- | --- |
| Edge | none | 96 | 15,574 | 0 | 25 to 36 ms |
| Cloud-only | 0 ms | 1,440 | 124,126 | 1,440 | 27 to 31 ms |
| Cloud-only | 50 ms | 1,440 | 124,126 | 1,440 | 63 to 65 ms |
| Cloud-only | 150 ms | 1,440 | 124,126 | 1,440 | 165 to 168 ms |

The clearest result is the amount of data. The edge setup sends only 12.6% of the bytes that the cloud-only setup sends, which is 87% less, and 15 times fewer messages, while the cloud still gets the per-appliance energy it needs for the dashboard.

There is also a privacy benefit. In the edge setup no raw minute-by-minute readings ever leave the house. Minute-level power data can show when people wake up, leave or go to sleep, while 15-minute appliance totals give away much less.

For latency, the two setups are the same when there is no network delay, at about 30 ms, which is mostly the local broker and the model itself. The model is fast enough to run at the edge, at about 5 ms per minute of data on a laptop CPU. So the edge design saves exactly the time it takes to reach the cloud, and the slower the real connection is, the bigger that saving becomes.

There are some limitations to this test. The network delay was a fixed added value with no jitter or packet loss, and the broker and all the programs ran on the same laptop. About 10 to 20 ms of every latency value comes from Docker Desktop forwarding traffic to the broker on Windows. I also noticed that the averages and 95th percentiles sometimes jumped to around one second because of other programs running on the laptop, which is why I report the median and ran each setting three times.

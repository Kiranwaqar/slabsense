# edge/  (Member 2)

The edge service: reads `aggregate`, calls the model, publishes `appliances` and `summary`. Also contains the cloud-only mode used to measure how much data and delay the edge design saves. Results go to `results/edge_vs_cloud.csv`.

Optional (actuation): a small "virtual smart plug" program that subscribes to `slabsense/{house}/command` and logs or publishes the limited/restored state of an appliance. It is a software stand-in for a smart plug with a relay.

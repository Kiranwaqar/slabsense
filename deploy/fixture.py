"""Synthetic integration inputs, NOT model predictions or tariff calculations."""
import argparse
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from deploy.writer import map_message

def messages(house='h01'):
    start = datetime(2026,6,1,tzinfo=timezone.utc)
    for i in range(1,289):
        ts = (start+timedelta(minutes=15*i)).isoformat().replace('+00:00','Z')
        common = {'ts':ts,'house':house}
        summary = dict(common, window_min=15, kwh={'ac':0.1,'fridge':0.02,'other':0.03})
        projection = dict(common, mtd_kwh=round(i*0.15,2), projected_kwh=432.0,
                          margin_kwh=-232.0, cross_date='2026-06-14',est_bill_pkr=12345.0,
                          top_appliance='ac',top_share=2/3)
        for kind, msg in [('summary',summary),('projection',projection)]:
            yield f'slabsense/{house}/{kind}', msg
        if i == 192:
            yield f'slabsense/{house}/alert', dict(common,level='warn',cross_date='2026-06-14',
                 top_appliance='ac',top_share=2/3,message='FIXTURE: synthetic threshold warning; not a tariff result.')

def publish(houses, invalid_probe=False):
    import paho.mqtt.client as mqtt
    connected = threading.Event()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5)
    client.username_pw_set('fixture',os.environ['MQTT_PASSWORD'])
    client.tls_set(ca_certs=os.environ['MQTT_CA'])
    def on_connect(c,u,f,reason,p):
        if not reason.is_failure: connected.set()
    client.on_connect=on_connect
    client.connect(os.environ.get('MQTT_HOST','localhost'),int(os.environ.get('MQTT_PORT','8883')))
    client.loop_start()
    try:
        if not connected.wait(15): raise RuntimeError('fixture broker connection failed')
        if invalid_probe:
            # Bad JSON and a house mismatch must be dropped without stopping the writer.
            for payload in ('{', json.dumps(dict(next(messages('h997'))[1]))):
                client.publish('slabsense/h998/summary', payload, qos=1).wait_for_publish(timeout=15)
        for house in houses:
            for topic,msg in messages(house):
                payload=json.dumps(msg,allow_nan=False)
                map_message(topic,payload)
                info=client.publish(topic,payload,qos=1)
                info.wait_for_publish(timeout=15)
                if not info.is_published(): raise RuntimeError('fixture publish timeout')
    finally:
        client.disconnect()
        client.loop_stop()
    print('FIXTURE published: 288 windows / 3 simulated days per house; no real model or tariff results.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--houses',nargs='+',default=['h01'])
    publish(parser.parse_args().houses)

"""Actual TLS MQTT -> writer -> Influx integration, with synthetic upstream inputs."""
import csv
import io
import json
import os
import time
import pytest
from deploy.fixture import publish
from deploy.writer import influx_request
pytestmark=pytest.mark.skipif(os.environ.get('RUN_E2E')!='1',reason='requires running Docker stack')


def query():
    flux = 'from(bucket: "slabsense") |> range(start: 2026-06-01T00:00:00Z, stop: 2026-06-04T00:00:01Z) |> filter(fn: (r) => r.house == "h998")'
    raw=influx_request('/api/v2/query?org=slabsense',json.dumps({'query':flux,'dialect':{'annotations':[]}}).encode(),'application/json').decode()
    # Flux CSV can repeat headers between tables.
    rows=[];header=[]
    for row in csv.reader(io.StringIO(raw)):
        if '_measurement' in row and '_field' in row:
            header=row
        elif row and header:
            item=dict(zip(header,row))
            if item.get('_measurement') in ('appliance_energy','projection','alert'):rows.append(item)
    return rows


def test_three_day_fixture_database():
    publish(['h998'], invalid_probe=True)
    deadline=time.monotonic()+90
    while True:
        rows=query()
        energy=[r for r in rows if r['_measurement']=='appliance_energy' and r['_field']=='kwh']
        projections=[r for r in rows if r['_measurement']=='projection' and r['_field']=='projected_kwh']
        alerts=[r for r in rows if r['_measurement']=='alert' and r['_field']=='message']
        if len(energy)==864 and len(projections)==288 and len(alerts)==1:break
        if time.monotonic()>deadline:pytest.fail(f'counts: energy={len(energy)}, projection={len(projections)}, alert={len(alerts)}')
        time.sleep(1)
    assert sum(float(r['_value']) for r in energy)==pytest.approx(43.2)
    assert {float(r['_value']) for r in projections}=={432.0}
    assert 'FIXTURE' in alerts[0]['_value']
    assert min(r['_time'] for r in energy).startswith('2026-06-01T00:15:00')
    assert max(r['_time'] for r in energy).startswith('2026-06-04T00:00:00')
    watts=[r for r in rows if r['_measurement']=='appliance_energy' and r['_field']=='watts_avg' and r.get('appliance')=='ac']
    assert len(watts)==288 and {float(r['_value']) for r in watts}=={400.0}


def test_broker_rejects_anonymous_and_forbidden_publish():
    import threading
    import paho.mqtt.client as mqtt
    for authenticated in (False, True):
        done=threading.Event(); result=[]
        client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,protocol=mqtt.MQTTv5)
        client.tls_set(ca_certs=os.environ['MQTT_CA'])
        if authenticated:client.username_pw_set('fixture',os.environ['MQTT_PASSWORD'])
        def connected(c,u,f,reason,p):
            if not authenticated:
                result.append(reason.is_failure);done.set()
            elif reason.is_failure:
                result.append(False);done.set()
            else:c.publish('slabsense/h998/aggregate','{}',qos=1)
        def published(c,u,mid,reason,p):
            result.append(reason.is_failure);done.set()
        client.on_connect=connected;client.on_publish=published
        client.connect(os.environ.get('MQTT_HOST','localhost'),8883)
        client.loop_start()
        try:
            assert done.wait(15), 'broker did not respond'
            assert result==[True]
        finally:
            client.disconnect();client.loop_stop()

import json
from datetime import datetime, timezone
import pytest
from deploy.writer import map_message
from deploy.fixture import messages


def example(kind):
    return json.loads(open(f'schemas/examples/{kind}.json').read())


def test_summary_energy_timestamp():
    msg=example('summary')
    lines=map_message('slabsense/h01/summary',json.dumps(msg)).splitlines()
    assert len(lines)==3
    assert 'appliance=ac kwh=0.31,watts_avg=1240.0' in lines[0]
    stamp=int(datetime(2026,6,1,14,15,tzinfo=timezone.utc).timestamp())*10**9
    assert all(line.endswith(str(stamp)) for line in lines)
    assert map_message('slabsense/h01/summary',json.dumps(msg))=='\n'.join(lines)


def test_projection_null_and_layout():
    msg=example('projection');msg['cross_date']=None
    line=map_message('slabsense/h01/projection',json.dumps(msg))
    assert 'cross_date=""' in line
    assert 'top_share' not in line and 'top_appliance' not in line


@pytest.mark.parametrize('field,value',[('ts','yesterday'),('ts','2026-02-30T00:00:00Z'),
 ('ts','2026-06-01T00:00:00'),('cross_date','2026-02-30'),('house','h02'),
 ('mtd_kwh',float('nan')),('projected_kwh',float('inf'))])
def test_invalid_projection(field,value):
    msg=example('projection');msg[field]=value
    with pytest.raises(ValueError):map_message('slabsense/h01/projection',json.dumps(msg))


@pytest.mark.parametrize('payload',['{','null','[]','123','{"ts": "x"}',b'\xff'])
def test_invalid_json(payload):
    with pytest.raises((ValueError,UnicodeError)):map_message('slabsense/h01/summary',payload)


def test_window_and_topic_validation():
    msg=example('summary');msg['window_min']=0
    with pytest.raises(ValueError):map_message('slabsense/h01/summary',json.dumps(msg))
    with pytest.raises(ValueError):map_message('slabsense/h01/appliances','{}')


def test_three_day_fixture_mapping():
    outputs=[(topic,map_message(topic,json.dumps(msg))) for topic,msg in messages()]
    assert len(outputs)==577
    assert sum(len(lines.splitlines()) for topic,lines in outputs if topic.endswith('/summary'))==864
    assert sum(topic.endswith('/alert') for topic,_ in outputs)==1
    assert 'FIXTURE' in next(lines for topic,lines in outputs if topic.endswith('/alert'))


def test_fractional_timestamp_and_offset():
    msg=example('summary');msg['ts']='2026-06-01T19:15:00.123456789+05:00'
    line=map_message('slabsense/h01/summary',json.dumps(msg)).splitlines()[0]
    base=int(datetime(2026,6,1,14,15,tzinfo=timezone.utc).timestamp())*10**9
    assert line.endswith(str(base+123456789))

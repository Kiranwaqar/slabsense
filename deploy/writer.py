"""Validated MQTT cloud sink. QoS 1 is acknowledged only after durable HTTP write."""
import json
import logging
import math
import os
import queue
import re
import signal
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from jsonschema import Draft202012Validator, FormatChecker

KINDS = ('summary', 'projection', 'alert')
ROOT = Path(__file__).resolve().parents[1]
VALIDATORS = {k: Draft202012Validator(json.loads((ROOT / 'schemas' / f'{k}.schema.json').read_text()),
                                     format_checker=FormatChecker()) for k in KINDS}


def finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError('non-finite number')
    if isinstance(value, dict):
        for v in value.values():
            finite(v)
    if isinstance(value, list):
        for v in value:
            finite(v)


def escape(value):
    return str(value).replace('\\', '\\\\').replace(' ', '\\ ').replace(',', '\\,').replace('=', '\\=')


def map_message(topic, payload):
    match = re.fullmatch(r'slabsense/(h[0-9]{2,3})/(summary|projection|alert)', topic)
    if not match:
        raise ValueError('unsupported topic')
    house, kind = match.groups()
    msg = json.loads(payload)
    finite(msg)
    errors = list(VALIDATORS[kind].iter_errors(msg))
    if errors:
        raise ValueError(errors[0].message)
    if msg['house'] != house:
        raise ValueError('topic house differs from payload')
    ts = datetime.fromisoformat(msg['ts'].replace('Z', '+00:00'))
    delta = ts.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    fraction = re.search(r'T\d{2}:\d{2}:\d{2}\.(\d+)', msg['ts'], re.IGNORECASE)
    nanos = int((fraction.group(1)[:9] if fraction else '').ljust(9, '0'))
    stamp = (delta.days * 86400 + delta.seconds) * 1000000000 + nanos
    points = []
    if kind == 'summary':
        for appliance, kwh in msg['kwh'].items():
            points.append(('appliance_energy', {'house': house, 'appliance': appliance},
                           {'kwh': float(kwh), 'watts_avg': kwh * 1000.0 * 60 / msg['window_min']}))
    elif kind == 'projection':
        fields = {k: float(msg[k]) for k in ('mtd_kwh', 'projected_kwh', 'margin_kwh', 'est_bill_pkr')}
        # Influx has no null fields. Empty string clears a previous crossing on same-key replay.
        fields['cross_date'] = msg['cross_date'] or ''
        points.append(('projection', {'house': house}, fields))
    else:
        points.append(('alert', {'house': house, 'level': msg['level']},
                       {k: msg[k] for k in ('top_appliance', 'top_share', 'message')}))
    lines = []
    for measurement, tags, fields in points:
        finite(fields)
        def field(v):
            if isinstance(v, str):
                return '"' + v.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '\\r') + '"'
            return repr(float(v))
        # Reject line breaks in tag keys, which line protocol cannot represent safely.
        if any('\n' in str(v) or '\r' in str(v) for v in tags.values()):
            raise ValueError('line break in tag')
        lines.append(measurement + ',' + ','.join(f'{k}={escape(v)}' for k, v in tags.items())
                     + ' ' + ','.join(f'{k}={field(v)}' for k, v in fields.items()) + f' {stamp}')
    return '\n'.join(lines)


def influx_request(path, data=None, content_type='text/plain'):
    req = Request(os.environ.get('INFLUX_URL', 'http://localhost:8086') + path, data=data,
                  headers={'Authorization': 'Token ' + os.environ['INFLUX_TOKEN'], 'Content-Type': content_type})
    with urlopen(req, timeout=10) as response:
        return response.read()


def write(lines):
    params = urlencode({'org': os.environ.get('INFLUX_ORG', 'slabsense'),
                        'bucket': os.environ.get('INFLUX_BUCKET', 'slabsense'), 'precision': 'ns'})
    influx_request('/api/v2/write?' + params, lines.encode())


def main():
    import paho.mqtt.client as mqtt
    from paho.mqtt.properties import Properties
    from paho.mqtt.packettypes import PacketTypes
    logging.basicConfig(level=logging.INFO)
    stop = threading.Event()
    inbox = queue.Queue(maxsize=1000)
    ready = Path('/tmp/writer-ready')
    ready.unlink(missing_ok=True)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='slabsense-cloud-writer',
                         protocol=mqtt.MQTTv5, manual_ack=True)
    client.username_pw_set('writer', os.environ['MQTT_PASSWORD'])
    client.tls_set(ca_certs=os.environ['MQTT_CA'])
    client.reconnect_delay_set(1, 30)
    def connected(c, userdata, flags, reason, props):
        if not reason.is_failure:
            c.subscribe([(f'slabsense/+/{kind}', 1) for kind in KINDS])
    def subscribed(c, userdata, mid, reasons, props):
        if all(not reason.is_failure for reason in reasons):
            ready.touch()
    def disconnected(*_):
        ready.unlink(missing_ok=True)
    def received(c, userdata, msg):
        try:
            inbox.put_nowait(msg)
        except queue.Full:
            # Exit without ACK; restart restores the persistent broker session.
            logging.error('queue full; restarting for redelivery')
            stop.set()
    client.on_connect, client.on_subscribe = connected, subscribed
    client.on_disconnect, client.on_message = disconnected, received
    props = Properties(PacketTypes.CONNECT)
    props.SessionExpiryInterval = 604800
    props.ReceiveMaximum = 100
    while not stop.is_set():
        try:
            influx_request('/health')
            client.connect(os.environ.get('MQTT_HOST', 'localhost'), int(os.environ.get('MQTT_PORT', '8883')),
                           clean_start=False, properties=props)
            break
        except (OSError, ValueError) as exc:
            logging.warning('waiting for services: %s', type(exc).__name__)
            stop.wait(2)
    if stop.is_set():
        return
    client.loop_start()
    try:
        while not stop.is_set():
            try:
                msg = inbox.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                lines = map_message(msg.topic, msg.payload)
            except (ValueError, UnicodeError, OverflowError) as exc:
                logging.warning('rejected message on %s: %s', msg.topic, type(exc).__name__)
                client.ack(msg.mid, msg.qos)
                continue
            while not stop.is_set():
                try:
                    write(lines)
                    client.ack(msg.mid, msg.qos)
                    break
                except OSError as exc:
                    logging.warning('database write pending: %s', type(exc).__name__)
                    stop.wait(2)
    finally:
        ready.unlink(missing_ok=True)
        client.disconnect()
        client.loop_stop()


if __name__ == '__main__':
    main()

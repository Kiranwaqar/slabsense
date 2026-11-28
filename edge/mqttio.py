"""Small MQTT helpers shared by the replayer, the edge service and the virtual smart plug (Member 2).

Connection settings come from command-line options or environment variables, so Member 4 can switch on
passwords and TLS without code changes:

    SLABSENSE_MQTT_HOST      (default localhost)
    SLABSENSE_MQTT_PORT      (default 1883)
    SLABSENSE_MQTT_USERNAME  (default: none)
    SLABSENSE_MQTT_PASSWORD  (default: none)
    SLABSENSE_MQTT_CA        path to a CA certificate; when set, TLS is used

All clients use MQTT v5 so the replayer can attach its send time as a user property ("sent_ns").
The JSON payloads stay exactly as in docs/contracts.md; the property is only used to measure latency.
"""
import json
import os
import time

import paho.mqtt.client as mqtt

PREFIX = "slabsense"
SENT_NS = "sent_ns"  # MQTT v5 user property: wall-clock send time in nanoseconds (latency measurement only)


def topic(house, kind):
    """slabsense/{house}/{kind}, for example topic("h01", "aggregate")."""
    return f"{PREFIX}/{house}/{kind}"


def split_topic(name):
    """'slabsense/h01/aggregate' -> ('h01', 'aggregate'). Raises ValueError for other topics."""
    parts = name.split("/")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise ValueError(f"not a SlabSense topic: {name}")
    return parts[1], parts[2]


def encode(message):
    """Compact JSON bytes, the same for the same message (keys keep their order)."""
    return json.dumps(message, separators=(",", ":"), allow_nan=False).encode("utf-8")


def publish_size(topic_name, payload, qos=1):
    """Bytes of one MQTT v5 PUBLISH packet on the wire (without TCP/IP headers), with no properties.

    fixed header (1 byte + remaining-length bytes) + topic (2 + len) + packet id (2, only for QoS > 0)
    + property length (1, empty) + payload.
    """
    remaining = 2 + len(topic_name.encode("utf-8")) + (2 if qos > 0 else 0) + 1 + len(payload)
    length_bytes = 1
    while remaining >= 128 ** length_bytes:
        length_bytes += 1
    return 1 + length_bytes + remaining


def add_connection_args(parser):
    parser.add_argument("--host", default=os.environ.get("SLABSENSE_MQTT_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("SLABSENSE_MQTT_PORT", "1883")))
    parser.add_argument("--username", default=os.environ.get("SLABSENSE_MQTT_USERNAME"))
    parser.add_argument("--password", default=os.environ.get("SLABSENSE_MQTT_PASSWORD"))
    parser.add_argument("--ca", default=os.environ.get("SLABSENSE_MQTT_CA"), help="CA certificate; turns on TLS")


def connect(args, client_id, on_message=None, subscriptions=(), timeout_s=10.0, session_expiry_s=0, manual_ack=False):
    """Connect, subscribe (QoS 1) after every (re)connect, start the network thread, and return the client.

    session_expiry_s > 0 asks the broker to keep this client's subscriptions and to queue its QoS 1 messages for
    that many seconds while it is offline (MQTT v5 persistent session), so a restart loses no readings.
    manual_ack=True: received QoS 1 messages are acknowledged only when the caller calls client.ack(mid, qos),
    so a message is not lost if the program stops before it has been handled.
    The client id must then stay the same between runs. Mosquitto queues up to max_queued_messages (default 1000).
    """
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv5,
                         manual_ack=manual_ack)
    if args.username:
        client.username_pw_set(args.username, args.password)
    if args.ca:
        client.tls_set(ca_certs=args.ca)
    # Let up to 100 QoS 1 messages be in flight so a fast replay is not limited by acknowledgements.
    client.max_inflight_messages_set(100)
    client.max_queued_messages_set(0)  # 0 = no limit on the client's outgoing queue

    connected = {"ok": False, "reason": None}

    def on_connect(c, userdata, flags, reason_code, properties):
        connected["reason"] = reason_code
        if not reason_code.is_failure:
            connected["ok"] = True
            for sub in subscriptions:
                c.subscribe(sub, qos=1)

    client.on_connect = on_connect
    if on_message is not None:
        client.on_message = on_message
    connect_props = None
    if session_expiry_s > 0:
        from paho.mqtt.packettypes import PacketTypes
        from paho.mqtt.properties import Properties

        connect_props = Properties(PacketTypes.CONNECT)
        connect_props.SessionExpiryInterval = int(session_expiry_s)
    client.connect(args.host, args.port, keepalive=60, clean_start=session_expiry_s <= 0, properties=connect_props)
    client.loop_start()
    deadline = time.monotonic() + timeout_s
    while not connected["ok"]:
        if connected["reason"] is not None and connected["reason"].is_failure:
            client.loop_stop()
            raise ConnectionError(f"broker refused the connection: {connected['reason']}")
        if time.monotonic() > deadline:
            client.loop_stop()
            raise ConnectionError(f"no answer from the broker at {args.host}:{args.port}")
        time.sleep(0.05)
    return client


def sent_ns_of(msg):
    """The replayer's send time (ns) from a received message, or None if it has none."""
    props = getattr(msg, "properties", None)
    for key, value in getattr(props, "UserProperty", None) or []:
        if key == SENT_NS:
            try:
                return int(value)
            except ValueError:
                return None
    return None


def properties_with_sent_time():
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.properties import Properties

    props = Properties(PacketTypes.PUBLISH)
    props.UserProperty = [(SENT_NS, str(time.time_ns()))]
    return props

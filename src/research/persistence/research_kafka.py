"""Authenticated Kafka transport for scope-filtered research initiation wakeups."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .research_notifications import research_notification_scope


TOPIC = "recursion.research.requested.v1"
DEAD_LETTER_TOPIC = "recursion.research.dlq.v1"
CONSUMER_GROUP = "recursion-research-workers"
DEFAULT_CA = ".local/aiven-kafka-ca.pem"
KAFKA_ENV_KEYS = (
    "KAFKA_ENABLED", "KAFKA_BOOTSTRAP_SERVERS", "KAFKA_SECURITY_PROTOCOL", "KAFKA_SASL_MECHANISM",
    "KAFKA_SASL_USERNAME", "KAFKA_SASL_PASSWORD", "KAFKA_SSL_CA_LOCATION", "KAFKA_RESEARCH_TOPIC",
    "KAFKA_DLQ_TOPIC", "KAFKA_CONSUMER_GROUP",
)


@dataclass(frozen=True)
class KafkaSettings:
    connection: dict = field(repr=False)
    topic: str = TOPIC
    dead_letter_topic: str = DEAD_LETTER_TOPIC
    consumer_group: str = CONSUMER_GROUP

    @classmethod
    def from_environment(cls, env, *, root: Path):
        if env.get("KAFKA_ENABLED", "").strip().lower() not in ("1", "true"):
            return None

        def require(name):
            value = env.get(name, "").strip()
            if not value or value.startswith("<"):
                raise ValueError(f"Set {name} in local secret configuration.")
            return value

        broker = require("KAFKA_BOOTSTRAP_SERVERS")
        try:
            for address in broker.split(","):
                parsed = urlsplit(f"//{address}")
                if (not parsed.hostname or not parsed.port or parsed.username is not None
                        or parsed.path or parsed.query or parsed.fragment or re.search(r"\s", address)):
                    raise ValueError
        except ValueError:
            raise ValueError("KAFKA_BOOTSTRAP_SERVERS must contain host:port addresses.") from None
        if env.get("KAFKA_SECURITY_PROTOCOL", "SASL_SSL") != "SASL_SSL":
            raise ValueError("Kafka requires SASL_SSL.")
        if env.get("KAFKA_SASL_MECHANISM", "SCRAM-SHA-256") != "SCRAM-SHA-256":
            raise ValueError("Kafka requires SCRAM-SHA-256.")
        username, password = require("KAFKA_SASL_USERNAME"), require("KAFKA_SASL_PASSWORD")
        ca = root / Path(env.get("KAFKA_SSL_CA_LOCATION", DEFAULT_CA)).expanduser()
        if not ca.is_file():
            raise ValueError("KAFKA_SSL_CA_LOCATION must point to the downloaded CA PEM file.")
        topic = env.get("KAFKA_RESEARCH_TOPIC", TOPIC)
        dead_letter = env.get("KAFKA_DLQ_TOPIC", DEAD_LETTER_TOPIC)
        group = env.get("KAFKA_CONSUMER_GROUP", CONSUMER_GROUP)
        if (topic == dead_letter or any(value in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]{1,180}", value)
                                          for value in (topic, dead_letter, group))):
            raise ValueError("Kafka topic and group names must be valid and topics must be distinct.")
        return cls({
            "bootstrap.servers": broker, "security.protocol": "SASL_SSL", "sasl.mechanism": "SCRAM-SHA-256",
            "sasl.username": username, "sasl.password": password, "ssl.ca.location": str(ca.resolve()),
            "enable.ssl.certificate.verification": True, "ssl.endpoint.identification.algorithm": "https",
            "builtin.features": "ssl,sasl,sasl_scram",
        }, topic, dead_letter, group)


@contextmanager
def initiation_transport(settings: KafkaSettings, workspace, wakeup, *, scope_allowed=None):
    # Use the same consumer group and offset stream; workspace discovery is
    # still owned by the worker and independent of the received message.
    if scope_allowed is None:
        def scope_allowed(scope):
            return scope.workspace_id == workspace
    from confluent_kafka import Consumer, KafkaException, Producer, TopicPartition

    config = settings.connection
    producer = Producer(config | {"enable.idempotence": True, "acks": "all", "message.timeout.ms": 5000,
                                  "allow.auto.create.topics": False})
    consumer = Consumer(config | {"group.id": f"{settings.consumer_group}-{workspace}", "enable.auto.commit": False,
                                  "enable.auto.offset.store": False, "allow.auto.create.topics": False,
                                  "auto.offset.reset": "earliest"})
    consumer.subscribe([settings.topic])

    def send(topic, key, payload):
        results = []
        producer.produce(topic, key=key, value=payload, on_delivery=lambda error, _: results.append(error))
        if producer.flush(6) or not results or results[0] is not None:
            raise RuntimeError("Kafka did not acknowledge research notification")

    def publish(key, payload):
        scope = research_notification_scope(key.encode(), payload)
        if scope is None or not scope_allowed(scope):
            raise ValueError("Research notification is invalid or outside the publisher scope.")
        send(settings.topic, key, payload)

    def receive():
        # Kafka wakes this poll immediately on delivery. Idle polls also drive the
        # full PostgreSQL outbox sweep, so do not scan every project five times/s.
        message = consumer.poll(1.0)
        if message is None:
            return
        if message.error():
            raise KafkaException(message.error())
        key = message.key()
        committed = False
        try:
            routed = research_notification_scope(key, message.value())
            accepted = routed is not None and scope_allowed(routed)
            if routed is None:
                receipt = {"version": 1, "reason": "invalid_envelope", "partition": message.partition(),
                           "offset": message.offset()}
                coordinates = f"{settings.topic}:{message.partition()}:{message.offset()}"
                send(settings.dead_letter_topic, sha256(coordinates.encode()).hexdigest(), json.dumps(receipt).encode())
            elif accepted:
                wakeup.set()
            # Replay only wakes the same poller. The consumer never admits work.
            for offset in consumer.commit(message=message, asynchronous=False) or ():
                if offset.error:
                    raise KafkaException(offset.error)
                committed |= (offset.topic == settings.topic and offset.partition == message.partition()
                              and offset.offset == message.offset() + 1)
            if not committed:
                raise RuntimeError("Kafka did not acknowledge the research notification offset")
        except Exception:
            try:
                consumer.seek(TopicPartition(settings.topic, message.partition(), message.offset()))
            except KafkaException:
                consumer.unsubscribe()
                consumer.subscribe([settings.topic])
            raise
        if committed and accepted:
            # The valid key is a canonical event UUID; never print the envelope.
            print(f"Kafka research wakeup committed: event={key.decode('ascii')} "
                  f"partition={message.partition()} offset={message.offset()}", flush=True)

    try:
        yield publish, receive
    finally:
        consumer.close()

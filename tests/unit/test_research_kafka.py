"""Regression coverage for Aiven configuration and lossless offset handling."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.persistence.research_kafka import DEFAULT_CA, KafkaSettings, initiation_transport


class KafkaTest(TestCase):
    def test_requires_tls_with_verified_hostname_and_redacts_credentials(self):
        env = {"KAFKA_ENABLED": "true", "KAFKA_BOOTSTRAP_SERVERS": "broker.example:22448",
               "KAFKA_SASL_USERNAME": "test-username", "KAFKA_SASL_PASSWORD": "test-password"}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ca = root / DEFAULT_CA
            ca.parent.mkdir()
            with self.assertRaisesRegex(ValueError, "CA PEM"):
                KafkaSettings.from_environment(env, root=root)
            ca.write_text("fixture", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "requires SASL_SSL"):
                KafkaSettings.from_environment(env | {"KAFKA_SECURITY_PROTOCOL": "PLAINTEXT"}, root=root)
            cfg = KafkaSettings.from_environment(env, root=root)
            self.assertIs(cfg.connection["enable.ssl.certificate.verification"], True)
            self.assertEqual(cfg.connection["ssl.endpoint.identification.algorithm"], "https")
            self.assertEqual(cfg.connection["sasl.mechanism"], "SCRAM-SHA-256")
            self.assertEqual(cfg.connection["ssl.ca.location"], str(ca.resolve()))
            self.assertNotIn("test-password", repr(cfg))
            self.assertIsNone(KafkaSettings.from_environment(env | {"KAFKA_ENABLED": "false"}, root=root))

    def test_failed_dead_letter_rewinds_and_acknowledges_only_redacted_record(self):
        class KafkaException(Exception):
            pass

        producer, consumer = Mock(), Mock()
        producer.flush.return_value = 0
        consumer.commit.side_effect = lambda *, message, asynchronous: [
            SimpleNamespace(topic=KafkaSettings({}).topic, partition=message.partition(),
                            offset=message.offset() + 1, error=None)
        ]
        receiver = Mock()
        receiver.error.return_value = None
        receiver.partition.return_value = 0
        receiver.offset.return_value = 42
        receiver.key.return_value = b"private-token"
        receiver.value.return_value = b'{"complete_prompt":"private document"}'
        consumer.poll.return_value = receiver
        delivery_failed = True
        writes = []

        def produce(topic, *, key, value, on_delivery):
            writes.append((topic, key, value))
            on_delivery(RuntimeError("offline") if delivery_failed else None, None)

        producer.produce.side_effect = produce
        sdk = SimpleNamespace(Producer=Mock(return_value=producer), Consumer=Mock(return_value=consumer),
                              KafkaException=KafkaException, TopicPartition=lambda *parts: parts)
        settings = KafkaSettings({"bootstrap.servers": "broker.example:22448"})
        wakeup = Event()
        with patch.dict(sys.modules, {"confluent_kafka": sdk}):
            with initiation_transport(settings, uuid4(), wakeup) as (publish, receive):
                with self.assertRaisesRegex(ValueError, "invalid"):
                    publish("private-token", b'{"complete_prompt":"private document"}')
                with self.assertRaisesRegex(RuntimeError, "acknowledge"):
                    receive()
                consumer.commit.assert_not_called()
                consumer.seek.assert_called_once_with((settings.topic, 0, 42))
                delivery_failed = False
                receive()
        consumer.commit.assert_called_once_with(message=receiver, asynchronous=False)
        self.assertEqual(writes[0], writes[1])
        topic, key, payload = writes[1]
        self.assertEqual(topic, settings.dead_letter_topic)
        self.assertNotIn("private", key)
        self.assertEqual(json.loads(payload), {"version": 1, "reason": "invalid_envelope", "partition": 0, "offset": 42})
        self.assertFalse(wakeup.is_set())


    def test_shared_worker_routes_only_discovered_projects_and_tracks_changes(self):
        from research.kernel import Scope

        producer, consumer = Mock(), Mock()
        producer.flush.return_value = 0
        producer.produce.side_effect = lambda *args, **opts: opts["on_delivery"](None, None)
        consumer.commit.side_effect = lambda *, message, asynchronous: [
            SimpleNamespace(topic=KafkaSettings({}).topic, partition=message.partition(),
                            offset=message.offset() + 1, error=None)
        ]
        sdk = SimpleNamespace(Producer=Mock(return_value=producer), Consumer=Mock(return_value=consumer),
                              KafkaException=RuntimeError, TopicPartition=lambda *parts: parts)
        settings = KafkaSettings({"bootstrap.servers": "broker.example:22448"})
        lab, regular, unrelated = (Scope(workspace_id=uuid4(), project_id=uuid4()) for _ in range(3))
        undiscovered = Scope(workspace_id=regular.workspace_id, project_id=uuid4())
        discovered = {lab}

        def envelope(scope):
            key = str(uuid4())
            return key, json.dumps({"version": 1, "event": key, "workspace": str(scope.workspace_id),
                                    "project": str(scope.project_id), "plan": str(uuid4()),
                                    "revision": 1}).encode()

        wakeup = Event()
        with patch.dict(sys.modules, {"confluent_kafka": sdk}):
            with initiation_transport(settings, lab.workspace_id, wakeup,
                                      scope_allowed=lambda scope: scope in discovered) as (publish, receive):
                for scope in (lab, regular, undiscovered, unrelated, lab):
                    key, payload = envelope(scope)
                    message = Mock()
                    message.error.return_value = None
                    message.partition.return_value = 0
                    message.offset.return_value = 20
                    message.key.return_value = key.encode()
                    message.value.return_value = payload
                    consumer.poll.return_value = message
                    if scope not in discovered:
                        with self.assertRaisesRegex(ValueError, "outside"):
                            publish(key, payload)
                    else:
                        publish(key, payload)
                    receive()
                    receive()
                    self.assertEqual(wakeup.is_set(), scope in discovered)
                    wakeup.clear()
                    if scope == lab:
                        discovered.discard(lab)
                        discovered.add(regular)
        self.assertEqual(producer.produce.call_count, 2)
        self.assertEqual(consumer.commit.call_count, 10)
        self.assertEqual(sdk.Consumer.call_args.args[0]["group.id"],
                         f"{settings.consumer_group}-{lab.workspace_id}")

    def test_receipt_requires_verified_commit_for_an_allowed_event(self):
        producer, consumer = Mock(), Mock()
        sdk = SimpleNamespace(Producer=Mock(return_value=producer), Consumer=Mock(return_value=consumer),
                              KafkaException=RuntimeError, TopicPartition=lambda *parts: parts)
        settings = KafkaSettings({"bootstrap.servers": "broker.example:22448"})
        workspace, project, plan, event = uuid4(), uuid4(), uuid4(), uuid4()
        message = Mock()
        message.error.return_value = None
        message.partition.return_value = 2
        message.offset.return_value = 42
        message.key.return_value = str(event).encode()
        message.value.return_value = json.dumps({"version": 1, "event": str(event), "workspace": str(workspace),
                                                "project": str(project), "plan": str(plan), "revision": 1}).encode()
        consumer.poll.return_value = message
        with patch.dict(sys.modules, {"confluent_kafka": sdk}), patch("builtins.print") as emit:
            with initiation_transport(settings, workspace, Event()) as (_, receive):
                consumer.commit.return_value = [
                    SimpleNamespace(topic=settings.topic, partition=2, offset=43, error="unavailable")
                ]
                with self.assertRaisesRegex(RuntimeError, "unavailable"):
                    receive()
                emit.assert_not_called()
                consumer.seek.assert_called_once_with((settings.topic, 2, 42))

                for receipt in (None, [], [SimpleNamespace(topic=settings.topic, partition=2,
                                                            offset=42, error=None)]):
                    consumer.commit.return_value = receipt
                    with self.assertRaisesRegex(RuntimeError, "did not acknowledge"):
                        receive()
                    self.assertEqual(consumer.seek.call_args.args[0], (settings.topic, 2, 42))
                    emit.assert_not_called()
                self.assertEqual(consumer.seek.call_count, 4)

                consumer.commit.return_value = [
                    SimpleNamespace(topic=settings.topic, partition=2, offset=43, error=None)
                ]

                receive()
                emit.assert_called_once_with(
                    f"Kafka research wakeup committed: event={event} partition=2 offset=42", flush=True,
                )
                emit.reset_mock()
                other = json.loads(message.value.return_value) | {"workspace": str(uuid4())}
                message.value.return_value = json.dumps(other).encode()
                receive()
                emit.assert_not_called()

    def test_scope_failure_still_publishes_later_scope_and_receives(self):
        from research.persistence.research_notifications import poll_research_notifications_once

        scopes = [SimpleNamespace(project_id=uuid4()), SimpleNamespace(project_id=uuid4())]
        connect, publish, receive = Mock(), Mock(), Mock()
        with patch("research.persistence.research_notifications.publish_research_initiation",
                   side_effect=[RuntimeError("unavailable"), True]) as dispatch, self.assertLogs():
            self.assertTrue(poll_research_notifications_once(
                connect, lambda: iter(scopes), "worker", publish, receive, Event(),
            ))
        self.assertEqual([c.args[1] for c in dispatch.call_args_list], scopes)
        receive.assert_called_once_with()

    def test_discovery_failure_still_receives_without_publishing(self):
        from research.persistence.research_notifications import poll_research_notifications_once

        connect, publish, receive = Mock(), Mock(), Mock()
        with self.assertLogs():
            self.assertTrue(poll_research_notifications_once(
                connect, Mock(side_effect=RuntimeError("unavailable")), "worker", publish, receive, Event(),
            ))
        publish.assert_not_called()
        receive.assert_called_once_with()

    def test_primary_only_passes_broker_credentials_to_research_worker(self):
        from research.development.primary_profile import configure_kafka

        env = {"KAFKA_ENABLED": "1", "KAFKA_BOOTSTRAP_SERVERS": "broker.example:22448",
               "KAFKA_SASL_USERNAME": "user-fixture", "KAFKA_SASL_PASSWORD": "secret-fixture"}
        primary = {"PRIMARY_API_ENV": {"KAFKA_ENABLED": "0"},
                   "PRIMARY_WORKERS": (("knowledge", [], {}), ("research", [], {"KAFKA_ENABLED": "0"}),
                                       ("execution", [], {}), ("evaluation", [], {}))}
        self.assertIs(configure_kafka(Path("."), primary, {}), primary)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ca = root / DEFAULT_CA
            ca.parent.mkdir()
            ca.write_text("fixture", encoding="ascii")
            with patch("research.development.primary_profile.find_spec", return_value=object()):
                result = configure_kafka(root, primary, env)

        self.assertEqual(result["PRIMARY_API_ENV"], {"KAFKA_ENABLED": "0",
                         "RECURSION_RESEARCH_INITIATION_OUTBOX": "1"})
        for name, _, worker_env in result["PRIMARY_WORKERS"]:
            if name == "research":
                self.assertEqual(worker_env["KAFKA_SASL_PASSWORD"], "secret-fixture")
                self.assertEqual(worker_env["KAFKA_ENABLED"], "1")
            else:
                self.assertEqual(worker_env, {})

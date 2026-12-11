"""Inspect or create the two configured Recursion research topics."""

import argparse

from confluent_kafka import KafkaError, KafkaException, libversion, version
from confluent_kafka.admin import AdminClient, ConfigResource, NewTopic

from research.api.settings import merge_environment, repo_root
from research.persistence.research_kafka import KafkaSettings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true", help="Create missing topics with bounded retention")
    args = parser.parse_args()
    settings = KafkaSettings.from_environment(merge_environment(), root=repo_root())
    if settings is None:
        parser.error("Set KAFKA_ENABLED=true in local secret configuration.")
    admin = AdminClient(settings.connection | {"allow.auto.create.topics": False})
    metadata = admin.list_topics(timeout=12)
    retentions = {settings.topic: 86_400_000, settings.dead_letter_topic: 259_200_000}
    missing = [name for name in retentions if name not in metadata.topics]
    if missing and not args.create:
        parser.error("Required research topics are missing or not visible to this identity.")
    if missing:
        requests = [NewTopic(name, num_partitions=1, replication_factor=-1, config={
            "retention.ms": str(retentions[name]), "retention.bytes": str(16 * 1024**2), "cleanup.policy": "delete",
        }) for name in missing]
        for result in admin.create_topics(requests, request_timeout=15).values():
            try:
                result.result(timeout=17)
            except KafkaException as error:
                if error.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                    raise
    metadata = admin.list_topics(timeout=12)
    resources = [ConfigResource(ConfigResource.Type.TOPIC, name) for name in retentions]
    for resource, future in admin.describe_configs(resources, request_timeout=12).items():
        configs = future.result(timeout=14)
        partitions = len(metadata.topics[resource.name].partitions)
        expiration = int(configs["retention.ms"].value)
        size = int(configs["retention.bytes"].value)
        if partitions != 1 or not 0 < expiration <= retentions[resource.name] or not 0 < size <= 16 * 1024**2:
            parser.error(f"{resource.name} does not match the one-partition or retention bounds.")
        if "delete" not in configs["cleanup.policy"].value.split(","):
            parser.error(f"{resource.name} requires a cleanup policy that deletes expired records.")
        print(f"{resource.name}: {partitions} partition, retention {expiration} ms, {size} bytes per partition")
    print(f"Authenticated Kafka metadata verified with confluent-kafka {version()} / librdkafka {libversion()[0]}.")


if __name__ == "__main__":
    try:
        main()
    except (KafkaException, TimeoutError) as error:
        code = error.args[0].name() if isinstance(error, KafkaException) else "TIMEOUT"
        raise SystemExit(f"Kafka topic administration failed ({code}).")

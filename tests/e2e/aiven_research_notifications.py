"""Exercise authorized Aiven topics using synthetic identifiers only."""

from dataclasses import replace
import json
from threading import Event
from time import monotonic
from uuid import uuid4

from research.api.settings import merge_environment, repo_root
from research.persistence.research_kafka import KafkaSettings, initiation_transport


def main():
    settings = KafkaSettings.from_environment(merge_environment(), root=repo_root())
    if settings is None:
        raise SystemExit("Configure the local Kafka credentials and enable Kafka before acceptance.")
    settings = replace(settings, consumer_group=f"recursion-kafka-qa-{uuid4().hex}")
    workspace, project, plan = uuid4(), uuid4(), uuid4()
    wakeup = Event()

    def event():
        ident = str(uuid4())
        return ident, json.dumps({"version": 1, "event": ident, "workspace": str(workspace),
                                  "project": str(project), "plan": str(plan), "revision": 1}).encode()

    def poll(receive, seconds, expected):
        end, observed = monotonic() + seconds, 0
        while monotonic() < end:
            receive()
            if wakeup.is_set():
                observed += 1
                wakeup.clear()
            if expected and observed >= expected:
                break
        assert observed == expected, (observed, expected)

    with initiation_transport(settings, workspace, wakeup) as (publish, receive):
        same = event()
        publish(*same)
        publish(*same)
        poll(receive, 35, 2)
    with initiation_transport(settings, workspace, wakeup) as (publish, receive):
        # A fresh client with the original group resumes from the committed offset.
        poll(receive, 12, 0)
        publish(*event())
        poll(receive, 20, 1)
    print("Authenticated broker delivery, duplicate wakeups, committed offsets and client reconnect passed.")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        raise SystemExit(str(error)) from None

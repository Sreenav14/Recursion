import { describe, expect, it } from "vitest";
import { EventLog, parseFrame, splitFrames } from "./events";

/**
 * The wire format below is campaigns/events.py verbatim: SSE frames
 * with `id: <sequence>`, `event: <event_type>` and a `data:` JSON body
 * in the CampaignEvent.to_dict() shape (C-4).
 */

const frame1 =
  'id: 1\nevent: campaign.created\ndata: {"workspace_id":"w","project_id":"p","campaign_id":"c","sequence":1,"event_type":"campaign.created","schema_version":1,"payload":{},"created_at":"2026-11-29T00:00:00+00:00"}\n\n';
const frame2 =
  'id: 2\nevent: campaign.queued\ndata: {"workspace_id":"w","project_id":"p","campaign_id":"c","sequence":2,"event_type":"campaign.queued","schema_version":1,"payload":{"status":"queued"},"created_at":"2026-11-29T00:00:01+00:00"}\n\n';
const resetFrame =
  'event: snapshot_reset\ndata: {"id":"c","status":"running","event_sequence":5,"row_version":"4"}\n\n';

describe("SSE parsing (C-4 shapes)", () => {
  it("parses real frames, carrying the transition status from the payload", () => {
    const { frames, rest } = splitFrames(frame1 + frame2);
    expect(rest).toBe("");
    expect(frames).toHaveLength(2);
    const first = parseFrame(frames[0]!);
    expect(first?.kind).toBe("event");
    if (first?.kind === "event") {
      expect(first.event.sequence).toBe(1);
      expect(first.event.event_type).toBe("campaign.created");
      expect(first.event.status).toBeNull();
    }
    const second = parseFrame(frames[1]!);
    if (second?.kind === "event") {
      expect(second.event.status).toBe("queued");
    } else {
      throw new Error("expected an event frame");
    }
  });

  it("keeps a partial trailing frame in the remainder", () => {
    const { frames, rest } = splitFrames(frame1 + frame2.slice(0, 20));
    expect(frames).toHaveLength(1);
    expect(rest).toBe(frame2.slice(0, 20));
  });

  it("recognizes snapshot_reset (no id line, CampaignView data)", () => {
    const { frames } = splitFrames(resetFrame);
    const parsed = parseFrame(frames[0]!);
    expect(parsed?.kind).toBe("snapshot_reset");
    if (parsed?.kind === "snapshot_reset") {
      expect(parsed.view.event_sequence).toBe(5);
    }
  });
});

describe("EventLog replay semantics", () => {
  const event = (sequence: number) => ({
    sequence,
    event_type: "campaign.queued",
    campaign_id: "c",
    status: "queued",
    payload: { status: "queued" },
    created_at: "",
  });

  it("dedupes replays and advances the cursor contiguously", () => {
    const log = new EventLog();
    expect(log.add(event(1))).toBe(true);
    expect(log.add(event(1))).toBe(false); // replay duplicate
    expect(log.add(event(3))).toBe(true);
    expect(log.cursor).toBe(1); // gap at 2: cursor must not jump
    expect(log.hasGap).toBe(true);
    expect(log.add(event(2))).toBe(true);
    expect(log.cursor).toBe(3);
    expect(log.hasGap).toBe(false);
    expect(log.list().map((e) => e.sequence)).toEqual([1, 2, 3]);
  });

  it("reset adopts the snapshot head after a stale cursor", () => {
    const log = new EventLog();
    log.add(event(1));
    log.reset(5);
    expect(log.size).toBe(0);
    expect(log.cursor).toBe(5);
    expect(log.add(event(6))).toBe(true);
    expect(log.cursor).toBe(6);
  });
});

it("rejects malformed SSE payloads without throwing or adopting an invalid reset cursor", () => {
  for (const data of ["null", "[]", '"event"', "7"]) {
    expect(parseFrame({ id: "1", event: "campaign.updated", data })).toBeNull();
  }
  for (const data of ["{}", '{"event_sequence": -1}', '{"event_sequence": 1.5}', '{"event_sequence": "3"}',
    '{"event_sequence": 9007199254740992}']) {
    expect(parseFrame({ event: "snapshot_reset", data })).toBeNull();
  }
  expect(parseFrame({ event: "snapshot_reset", data: '{"event_sequence": 0}' }))
    .toEqual({ kind: "snapshot_reset", view: { event_sequence: 0 } });
  expect(parseFrame({ event: "campaign.updated", data: '{"sequence":9007199254740992}' })).toBeNull();
});

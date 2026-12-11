import { ApiError, isProblem } from "./problem";
import type { CampaignView } from "./types";

/**
 * Campaign event stream client (handoff §6, contract C-4).
 *
 * The wire shape is campaigns/events.py `CampaignEvent.to_dict()`:
 * `{workspace_id, project_id, campaign_id, sequence, event_type,
 * schema_version, payload, created_at}`, framed as SSE with
 * `id: <sequence>` and `event: <event_type>`. Transition payloads carry
 * the resulting `status`. The endpoint replays every event after the
 * Last-Event-ID cursor and then closes, so this is fetch-based
 * (EventSource cannot send Authorization or Last-Event-ID headers):
 * the hook reconnects with the advanced cursor.
 *
 * A cursor past the end of the log yields ONE `snapshot_reset` frame
 * whose data is the current CampaignView (no `id:` line); the hook
 * treats it as "discard the local log and reconcile the snapshot".
 */

export interface CampaignEvent {
  sequence: number;
  event_type: string;
  campaign_id: string;
  /** Resulting campaign status on transition events; null otherwise. */
  status: string | null;
  payload: Record<string, unknown>;
  /** ISO-8601 timestamp from the server. */
  created_at: string;
}

type ResetCursor = Pick<CampaignView, "event_sequence">;

type ParsedFrame =
  | { kind: "event"; event: CampaignEvent }
  | { kind: "snapshot_reset"; view: ResetCursor };

/**
 * Ordered, deduplicated event log. `cursor` is the highest *contiguous*
 * sequence seen; it is the value sent as Last-Event-ID on reconnect, so
 * a replay can fill a gap instead of being dropped as stale.
 */
export class EventLog {
  private bySequence = new Map<number, CampaignEvent>();
  cursor = 0;

  /** Returns true when the event was new (not a replay/duplicate). */
  add(event: CampaignEvent): boolean {
    if (this.bySequence.has(event.sequence)) return false;
    this.bySequence.set(event.sequence, event);
    while (this.bySequence.has(this.cursor + 1)) this.cursor += 1;
    return true;
  }

  /**
   * Discard the log after a snapshot_reset: the server told us our
   * cursor was past the end, so the snapshot's event_sequence is the
   * true head of the log.
   */
  reset(toSequence: number): void {
    this.bySequence.clear();
    this.cursor = toSequence;
  }

  /** True when events exist beyond a hole in the sequence. */
  get hasGap(): boolean {
    for (const seq of this.bySequence.keys()) {
      if (seq > this.cursor) return true;
    }
    return false;
  }

  list(): CampaignEvent[] {
    return [...this.bySequence.values()].sort((a, b) => a.sequence - b.sequence);
  }

  get size(): number {
    return this.bySequence.size;
  }
}

interface RawFrame {
  id?: string;
  event?: string;
  data: string;
}

/** Split a streaming buffer into complete SSE frames plus the remainder. */
export function splitFrames(buffer: string): { frames: RawFrame[]; rest: string } {
  const frames: RawFrame[] = [];
  const parts = buffer.split(/\r?\n\r?\n/);
  const rest = parts.pop() ?? "";
  for (const part of parts) {
    if (!part.trim()) continue;
    const frame: RawFrame = { data: "" };
    const dataLines: string[] = [];
    for (const line of part.split(/\r?\n/)) {
      if (line.startsWith(":")) continue; // comment / heartbeat
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
      if (field === "id") frame.id = value;
      else if (field === "event") frame.event = value;
      else if (field === "data") dataLines.push(value);
    }
    frame.data = dataLines.join("\n");
    frames.push(frame);
  }
  return { frames, rest };
}

export function parseFrame(frame: RawFrame): ParsedFrame | null {
  let decoded: unknown;
  try {
    decoded = JSON.parse(frame.data);
  } catch {
    return null;
  }
  if (!decoded || typeof decoded !== "object" || Array.isArray(decoded)) return null;
  const data = decoded as Record<string, unknown>;
  if (frame.event === "snapshot_reset") {
    const head = data.event_sequence;
    if (typeof head !== "number" || !Number.isSafeInteger(head) || head < 0) return null;
    return { kind: "snapshot_reset", view: { event_sequence: head } };
  }
  const sequence =
    typeof data.sequence === "number" ? data.sequence : Number(frame.id);
  if (!Number.isSafeInteger(sequence) || sequence < 1) return null;
  const payload =
    typeof data.payload === "object" && data.payload !== null
      ? (data.payload as Record<string, unknown>)
      : {};
  return {
    kind: "event",
    event: {
      sequence,
      event_type:
        typeof data.event_type === "string" ? data.event_type : (frame.event ?? "unknown"),
      campaign_id: typeof data.campaign_id === "string" ? data.campaign_id : "",
      status: typeof payload.status === "string" ? payload.status : null,
      payload,
      created_at: typeof data.created_at === "string" ? data.created_at : "",
    },
  };
}

interface StreamOptions {
  url: string;
  /** Bearer credential from the session module (memory only). */
  bearer: string;
  /** Last-Event-ID cursor; the server replays everything after it. */
  after: number;
  signal: AbortSignal;
  onEvent: (event: CampaignEvent) => void;
  onSnapshotReset: (view: ResetCursor) => void;
  /** Called once the response is open and streaming. */
  onOpen?: () => void;
}

/**
 * One connection: resolves when the server closes the stream (normal —
 * reconnect with the new cursor), rejects on HTTP or network failure.
 */
export async function streamCampaignEvents(opts: StreamOptions): Promise<void> {
  const headers = new Headers();
  headers.set("Authorization", `Bearer ${opts.bearer}`);
  headers.set("Last-Event-ID", String(opts.after));
  headers.set("Accept", "text/event-stream");
  const response = await fetch(opts.url, { headers, signal: opts.signal });
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    if (isProblem(body)) throw new ApiError(body);
    throw new Error(`event stream failed with HTTP ${response.status}`);
  }
  if (!response.body) throw new Error("event stream has no body");
  opts.onOpen?.();
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { frames, rest } = splitFrames(buffer);
    buffer = rest;
    for (const frame of frames) {
      const parsed = parseFrame(frame);
      if (!parsed) continue;
      if (parsed.kind === "snapshot_reset") opts.onSnapshotReset(parsed.view);
      else opts.onEvent(parsed.event);
    }
  }
}

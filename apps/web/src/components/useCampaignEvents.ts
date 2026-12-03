import { useEffect, useRef, useState } from "react";
import { useSession } from "../api/session";
import {
  type CampaignEvent,
  EventLog,
  streamCampaignEvents,
} from "../lib/events";
import type { CampaignScope } from "../lib/types";
import { ApiError } from "../lib/problem";

export type StreamState = "connecting" | "live" | "disconnected";
const REPLAY_BATCH_SIZE = 100;

interface UseCampaignEventsResult {
  events: CampaignEvent[];
  state: StreamState;
  /**
   * True after a disconnect (or a snapshot_reset) until a reconnect +
   * snapshot reconciliation completes. While stale, campaign mutations
   * must stay disabled — the on-screen status may not be the server's
   * (handoff §6).
   */
  stale: boolean;
  /** Status carried by the newest transition event, if any. */
  lastConfirmedStatus: string | null;
}

/**
 * Subscribe to a campaign's SSE log with Last-Event-ID reconnect,
 * sequence dedupe, gap detection, snapshot_reset handling and snapshot
 * reconciliation (spec §12.2). The stream closes on scope change or
 * sign-out via the effect cleanup.
 */
export function useCampaignEvents(
  scope: CampaignScope,
  reconcile: () => Promise<void>,
  enabled = true,
): UseCampaignEventsResult {
  const { client, expire } = useSession();
  const [events, setEvents] = useState<CampaignEvent[]>([]);
  const [state, setState] = useState<StreamState>("connecting");
  const [stale, setStale] = useState(true);
  const reconcileRef = useRef(reconcile);
  reconcileRef.current = reconcile;

  const { workspaceId, projectId, campaignId } = scope;
  const token = client.bearerToken;
  const activeScope = useRef<{ workspaceId: string; projectId: string; campaignId: string; token: string | null } | null>(null);

  useEffect(() => {
    activeScope.current = { workspaceId, projectId, campaignId, token };
    const log = new EventLog();
    setEvents([]);
    setState("connecting");
    setStale(true);
    if (!token || !enabled) return;

    const controller = new AbortController();
    const url = client.eventsUrl({ workspaceId, projectId, campaignId });
    let cancelled = false;
    let failures = 0;

    const sleep = (ms: number) =>
      new Promise<void>((resolve) => {
        const finish = () => {
          clearTimeout(timer);
          controller.signal.removeEventListener("abort", finish);
          resolve();
        };
        const timer = setTimeout(finish, ms);
        controller.signal.addEventListener("abort", finish, { once: true });
      });

    const run = async () => {
      let needsReconcile = true; // first connect reconciles the snapshot
      while (!cancelled && !controller.signal.aborted) {
        let addedAny = false;
        let received = 0;
        try {
          await streamCampaignEvents({
            url,
            bearer: token,
            after: log.cursor,
            signal: controller.signal,
            onOpen: () => {
              failures = 0;
              setState("live");
            },
            onEvent: (event) => {
              received += 1;
              if (log.add(event)) {
                addedAny = true;
                setEvents(log.list());
              }
            },
            onSnapshotReset: (view) => {
              // Our cursor was past the end of the log: the local log
              // cannot be trusted, so drop it, adopt the snapshot's
              // head sequence, and reconcile before trusting again.
              log.reset(view.event_sequence);
              setEvents([]);
              setStale(true);
              needsReconcile = true;
            },
          });
        } catch (error) {
          if (cancelled || controller.signal.aborted) return;
          if (error instanceof ApiError && error.status === 401) {
            expire(token);
            return;
          }
          if (error instanceof ApiError && (error.status === 403 || error.status === 404)) {
            setEvents([]);
            setState("disconnected");
            setStale(true);
            return;
          }
          failures += 1;
          setState("disconnected");
          setStale(true);
          needsReconcile = true;
          await sleep(Math.min(8_000, 1_000 * 2 ** (failures - 1)));
          continue;
        }
        if (cancelled || controller.signal.aborted) return;
        if (received >= REPLAY_BATCH_SIZE && !log.hasGap && addedAny) {
          setStale(true);
          needsReconcile = true;
          continue;
        }
        if (log.hasGap) setStale(true);
        // Server closed after replay. Reconcile when anything changed,
        // a gap remains, or we are recovering from a disconnect/reset.
        if (needsReconcile || addedAny || log.hasGap) {
          try {
            await reconcileRef.current();
            if (cancelled || controller.signal.aborted) return;
            setStale(log.hasGap);
            needsReconcile = false;
          } catch {
            // Snapshot failed too; stay stale and retry next cycle.
          }
        }
        await sleep(2_000);
      }
    };

    void run();
    return () => {
      cancelled = true;
      controller.abort();
    };
    // client identity changes with the token; scope IDs pin the stream.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, projectId, campaignId, token, expire, enabled]);

  if (!enabled || activeScope.current?.token !== token || activeScope.current?.workspaceId !== workspaceId ||
      activeScope.current?.projectId !== projectId || activeScope.current?.campaignId !== campaignId) {
    return { events: [], state: "connecting", stale: true, lastConfirmedStatus: null };
  }
  const lastStatus = [...events].reverse().find((e) => e.status !== null)?.status ?? null;
  return { events, state, stale, lastConfirmedStatus: lastStatus };
}

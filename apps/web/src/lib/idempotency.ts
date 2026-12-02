/**
 * Idempotency keys (spec §4.1, handoff §6): one stable key per user
 * action, reused across retries of that same action, never reused for a
 * different action. A key is settled (forgotten) once the server has
 * answered authoritatively; a failed attempt keeps its key so a retry
 * replays instead of duplicating.
 */
import { useMemo } from "react";
import { ApiError } from "./problem";

const pending = new Map<string, string>();

function idempotencyKeyFor(action: string): string {
  const existing = pending.get(action);
  if (existing) return existing;
  const key = crypto.randomUUID();
  pending.set(action, key);
  return key;
}

export function clearIdempotencyKeys(): void {
  pending.clear();
}

/**
 * Runner for command hooks: executes `fn` with the action's stable key.
 * The key settles when the server answers authoritatively — success, or
 * an authoritative client error. Transport and server failures keep
 * the key, so retry can recover a committed operation.
 */
export function useIdempotentAction() {
  return useMemo(
    () => ({
      async run<T>(
        action: string,
        fn: (idempotencyKey: string) => Promise<T>,
      ): Promise<T> {
        const key = idempotencyKeyFor(action);
        const settle = () => {
          if (pending.get(action) === key) pending.delete(action);
        };
        try {
          const result = await fn(key);
          settle();
          return result;
        } catch (err) {
          if (err instanceof ApiError && err.status >= 400 && err.status < 500) {
            settle();
          }
          throw err;
        }
      },
    }),
    [],
  );
}

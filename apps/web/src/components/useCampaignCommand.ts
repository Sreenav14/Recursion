import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { sha256Hex } from "../api/client";
import type { CampaignCommand } from "../api/client";
import { useSession } from "../api/session";
import { useIdempotentAction } from "../lib/idempotency";
import { ApiError } from "../lib/problem";
import type { CampaignScope, CampaignView, FreezeRequestInput } from "../lib/types";

/**
 * Runs one lifecycle command against the authoritative API (C-3):
 * one Idempotency-Key per user action (reused across retries of that
 * action), If-Match from the view's decimal-string row_version, and
 * the cache updated from the SERVER's returned view — the UI never
 * shows success before the authoritative response (handoff §6).
 */
export function useCampaignCommand(scope: CampaignScope) {
  const { client } = useSession();
  const queryClient = useQueryClient();
  const action = useIdempotentAction();
  const [pending, setPending] = useState<CampaignCommand | null>(null);
  const [problem, setProblem] = useState<unknown>(null);

  const campaignKey = ["campaign", scope.workspaceId, scope.projectId, scope.campaignId];

  async function run(
    command: CampaignCommand,
    campaign: CampaignView,
    body?: FreezeRequestInput,
  ): Promise<CampaignView | null> {
    setPending(command);
    setProblem(null);
    try {
      const digest = body ? await sha256Hex(new Blob([JSON.stringify(body)])) : "";
      const key = [scope.workspaceId, scope.projectId, scope.campaignId, command, digest].join(":");
      const view = await action.run(key, (idempotencyKey) =>
        client.command(scope, command, {
          ifMatch: campaign.row_version,
          idempotencyKey,
          body,
        }),
      );
      queryClient.setQueryData<{ view: CampaignView; etag: string | null }>(campaignKey, (current) =>
        current && BigInt(current.view.row_version) > BigInt(view.row_version) ? current : { view, etag: null },
      );
      void queryClient.invalidateQueries({
        queryKey: ["campaigns", scope.workspaceId, scope.projectId],
      });
      void queryClient.invalidateQueries({ queryKey: ["campaigns-across"] });
      return view;
    } catch (err) {
      if (err instanceof ApiError && err.status === 412) {
        void queryClient.invalidateQueries({ queryKey: campaignKey });
      }
      setProblem(err);
      return null;
    } finally {
      setPending(null);
    }
  }

  return { run, pending, problem, clearProblem: () => setProblem(null) };
}

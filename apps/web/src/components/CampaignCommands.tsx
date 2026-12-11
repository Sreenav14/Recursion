import { Pause, Play, RotateCcw, XCircle } from "lucide-react";
import { useState } from "react";
import type { CampaignCommand } from "../api/client";
import type { CampaignStatus, CampaignView } from "../lib/types";
import { Link } from "../lib/router";
import { TERMINAL_STATUSES } from "../lib/types";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { Notice, ProblemNotice } from "./ui/Notice";
import { useCampaignCommand } from "./useCampaignCommand";

interface CampaignCommandsProps {
  campaign: CampaignView;
  /** True while the event stream is stale: mutations stay disabled. */
  streamStale: boolean;
  onOpenReport: () => void;
}

/**
 * Lifecycle commands for the C-1 state machine (campaigns/state.py).
 * Availability mirrors TRANSITIONS exactly:
 *   start: draft (and frozen — the service rejects an unfrozen start)
 *   pause: running · resume: paused
 *   cancel: any non-terminal state except cancelling
 * Freeze is its own surface (FreezePanel) because it carries a body.
 * Every unavailable command is an honest disabled-with-reason control,
 * never a hidden or dead button (handoff §6).
 */
const CANCELLABLE: ReadonlySet<CampaignStatus> = new Set([
  "draft",
  "queued",
  "running",
  "pausing",
  "paused",
  "awaiting_approval",
  "finalizing",
]);

const CONFIRM_COPY: Partial<Record<CampaignCommand, { title: string; body: string }>> = {
  start: {
    title: "Start this campaign?",
    body: "Run the frozen configurations and publish a development report. Confirmation runs if a candidate clears the validation threshold.",
  },
  cancel: {
    title: "Cancel this campaign?",
    body: "The campaign stops at the next attempt boundary. Its settled spend remains recorded.",
  },
};

export function CampaignCommands({ campaign, streamStale, onOpenReport }: CampaignCommandsProps) {
  const scope = {
    workspaceId: campaign.workspace_id,
    projectId: campaign.project_id,
    campaignId: campaign.id,
  };
  const { run, pending, problem, clearProblem } = useCampaignCommand(scope);
  const [confirming, setConfirming] = useState<CampaignCommand | null>(null);

  const status = campaign.status;
  const terminal = TERMINAL_STATUSES.has(status);
  const busy = pending !== null;

  const execute = async (command: CampaignCommand) => {
    if (disabledReason(command)) return;
    setConfirming(null);
    await run(command, campaign);
  };

  const askOrRun = (command: CampaignCommand) => {
    if (CONFIRM_COPY[command]) setConfirming(command);
    else void execute(command);
  };

  const disabledReason = (command: CampaignCommand): string | null => {
    if (streamStale) return "The event stream is stale; commands unlock once the snapshot reconciles.";
    if (busy) return "Another command is in flight.";
    if (command === "start") {
      if (status !== "draft") return `A campaign can only start from draft (it is ${status}).`;
      if (!campaign.frozen) return "Freeze the campaign first — start requires sealed inputs.";
    }
    if (command === "pause" && status !== "running")
      return `Only a running campaign can pause (it is ${status}).`;
    if (command === "resume" && status !== "paused")
      return `Only a paused campaign can resume (it is ${status}).`;
    if (command === "cancel" && !CANCELLABLE.has(status))
      return `A ${status} campaign cannot be cancelled.`;
    return null;
  };

  if (terminal) {
    return (
      <section aria-label="Campaign commands" className="grid gap-3">
        <h2 className="text-[15px] font-semibold">Commands</h2>
        <p className="text-sm text-muted">
          {status === "completed"
            ? "This campaign completed. Its immutable report is on the Report tab."
            : status === "cancelled"
              ? "This campaign was cancelled. It cannot be resumed; create a new campaign to run again."
              : campaign.wait_reason === "model_quota_exhausted"
                ? "Model quota prevented the run from continuing. Check the event log for quota details."
                : campaign.wait_reason === "model_route_denied"
                  ? "The model gateway denied the configured route. Check its eligibility before starting another campaign."
                  : "This campaign failed. The event log records where it stopped; create a new campaign to run again."}
        </p>
        {status === "completed" && <div><Button onClick={onOpenReport}>View report</Button></div>}
      </section>
    );
  }

  const confirm = confirming ? CONFIRM_COPY[confirming] : null;

  return (
    <section aria-label="Campaign commands" className="grid gap-3">
      <h2 className="text-[15px] font-semibold">Commands</h2>
      {problem ? <ProblemNotice error={problem} /> : null}
      {streamStale ? (
        <Notice tone="warning">
          The event stream is disconnected, so the on-screen status may be
          stale. Commands are disabled until the snapshot reconciles.
        </Notice>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {(!campaign.durable || status === "draft") && <span title={disabledReason("start") ?? undefined}>
          <Button
            variant="primary"
            disabled={disabledReason("start") !== null}
            onClick={() => askOrRun("start")}
          >
            <Play size={15} /> {pending === "start" ? "Starting…" : "Start"}
          </Button>
        </span>}
        <span title={disabledReason("pause") ?? undefined}>
          <Button disabled={disabledReason("pause") !== null} onClick={() => askOrRun("pause")}>
            <Pause size={15} /> {pending === "pause" ? "Pausing…" : "Pause"}
          </Button>
        </span>
        <span title={disabledReason("resume") ?? undefined}>
          <Button disabled={disabledReason("resume") !== null} onClick={() => askOrRun("resume")}>
            <RotateCcw size={15} /> {pending === "resume" ? "Resuming…" : "Resume"}
          </Button>
        </span>
        <span title={disabledReason("cancel") ?? undefined}>
          <Button
            variant="danger"
            disabled={disabledReason("cancel") !== null}
            onClick={() => askOrRun("cancel")}
          >
            <XCircle size={15} /> {pending === "cancel" ? "Cancelling…" : "Cancel"}
          </Button>
        </span>
      </div>
      {status === "pausing" || status === "cancelling" || status === "finalizing" ? (
        <p className="text-xs text-muted">
          The campaign is {status}; commands unlock when it settles.
        </p>
      ) : null}
      {status === "awaiting_approval" ? (
        <p className="text-xs text-muted">
          This campaign is waiting on a budget decision. <Link to="/inbox">Open Inbox</Link>
        </p>
      ) : null}
      <Dialog
        open={confirming !== null && confirm !== null}
        title={confirm?.title ?? ""}
        onClose={() => {
          setConfirming(null);
          clearProblem();
        }}
        footer={
          <>
            <Button onClick={() => setConfirming(null)}>Keep campaign</Button>
            <Button
              variant={confirming === "cancel" ? "danger" : "primary"}
              disabled={!confirming || disabledReason(confirming) !== null}
              onClick={() => confirming && void execute(confirming)}
            >
              {confirming === "cancel" ? "Cancel campaign" : "Start campaign"}
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">{confirm?.body}</p>
        {confirming && disabledReason(confirming) && <p role="status" className="mt-2 text-sm text-muted">
          {disabledReason(confirming)}
        </p>}
      </Dialog>
    </section>
  );
}

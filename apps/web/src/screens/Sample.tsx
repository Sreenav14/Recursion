import { ArrowRight } from "lucide-react";
import { BudgetCommitment } from "../components/BudgetCommitment";
import { TrajectoryChart } from "../components/TrajectoryChart";
import { buttonClass } from "../components/ui/Button";
import { Notice } from "../components/ui/Notice";
import { Chip } from "../components/ui/Status";
import { Link } from "../lib/router";

/**
 * Read-only sample workspace (handoff §5 first-run): static fixture
 * data, labelled as sample everywhere, no API calls and no mutations.
 * It exists so a new user can see what a verified result looks like
 * before setting anything up.
 */
const SAMPLE_POINTS = [
  { label: "Baseline (BM25, b=0.75)", recall: 0.612, eligible: true },
  { label: "Candidate A — length norm off", recall: 0.655, eligible: true },
  { label: "Candidate B — hybrid RRF", recall: 0.701, eligible: false },
  { label: "Candidate C — chunk 256", recall: null, eligible: false },
  { label: "Candidate D — chunk 1024", recall: 0.688, eligible: true },
];

export function Sample() {
  return (
    <div className="grid gap-6">
      <Notice tone="info">
        <strong>Sample workspace.</strong> Everything on this page is
        static demonstration data, clearly labelled as a sample. Nothing
        here comes from — or goes to — the API, and no spend is real.
      </Notice>

      <div>
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="workspace-title max-w-prose">
            Sample: improve help-center retrieval recall at a fixed latency
            budget
          </h1>
          <Chip>Example: completed</Chip>
        </div>
        <p className="mt-2 max-w-prose text-muted">
          Example decision: <strong className="text-positive">candidate selected</strong>.
          Candidate D beat the baseline on the development split and the
          gain was confirmed once on the protected holdout. Candidate B
          scored higher on development data but was rejected for breaking
          the latency constraint — a higher score alone never wins.
        </p>
      </div>

      <section aria-label="Sample comparison">
        <TrajectoryChart
          title="Best eligible Recall@10 (sample data)"
          points={SAMPLE_POINTS}
        />
      </section>

      <section aria-label="Sample budget" className="border-t border-line pt-4">
        <BudgetCommitment
          figures={{
            capMicros: "5000000",
            spentMicros: "1840000",
            reservedMicros: "250000",
            uncertainMicros: "60000",
          }}
        />
        <p className="mt-2 text-xs text-subtle">Sample figures, for layout only.</p>
      </section>

      <section aria-label="Example of a blocked experiment" className="border-t border-line pt-4">
        <h2 className="text-[15px] font-semibold">Example: experiment not started</h2>
        <p className="mt-1 text-sm text-muted">When an evaluation contract is missing, the plan can be saved, but no experiment or score is shown.</p>
      </section>

      <div>
        <Link to="/projects" className={buttonClass("primary")}>Open Projects <ArrowRight size={15} aria-hidden /></Link>
      </div>
    </div>
  );
}

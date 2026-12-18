import { Check, Orbit } from "lucide-react";
import "./research.css";

export function ResearchIntro({ title, stage }: { title: string; stage?: 0 | 1 | 2 }) {
  return <header className="research-intro">
    <div className="relative z-10 grid min-w-0 gap-2">
      <p className="research-eyebrow flex items-center gap-2 text-xs font-semibold uppercase tracking-widest">
        <Orbit size={16} aria-hidden />Research studio
      </p>
      <h1 className="workspace-title">{title}</h1>
      {stage !== undefined && <ol className="research-steps" aria-label="Research setup">
        {["Define objective", "Interpret", "Review plan"].map((label, index) =>
          <li key={label} aria-current={index === stage ? "step" : undefined} data-complete={index < stage}>
            <span aria-hidden>{index < stage ? <Check size={13} /> : index + 1}</span>{label}
          </li>)}
      </ol>}
    </div>
  </header>;
}

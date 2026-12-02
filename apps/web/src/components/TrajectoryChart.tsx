import { Table, Td, THead, Th } from "./ui/Table";

export interface TrajectoryPoint {
  label: string;
  /** Measured Recall@10, or null when the run produced no result. */
  recall: number | null;
  eligible: boolean;
}

interface TrajectoryChartProps {
  title: string;
  points: TrajectoryPoint[];
}

/**
 * Research trajectory (handoff §6): the line is the running best
 * *eligible* score — a step function of measured points, never an
 * interpolation or prediction. Rejected candidates are hollow points
 * with an explicit outcome; missing results are gaps, not zeros. A
 * table counterpart carries the same data for assistive technology.
 */
export function TrajectoryChart({ title, points }: TrajectoryChartProps) {
  const width = 560;
  const height = 200;
  const pad = { left: 36, right: 12, top: 12, bottom: 24 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;
  const x = (i: number) =>
    pad.left + (points.length <= 1 ? innerW / 2 : (i / (points.length - 1)) * innerW);
  const y = (v: number) => pad.top + (1 - v) * innerH;

  // Step path through the running best eligible score.
  let best: number | null = null;
  const steps: string[] = [];
  for (const [i, point] of points.entries()) {
    if (point.recall !== null && point.eligible) {
      best = best === null ? point.recall : Math.max(best, point.recall);
    }
    if (best !== null) {
      const cmd = steps.length === 0 ? "M" : "L";
      steps.push(`${cmd}${x(i)},${y(best)}`);
      if (i + 1 < points.length) steps.push(`L${x(i + 1)},${y(best)}`);
    }
  }

  const measured = points.filter((point) => point.recall !== null).length;
  const bestSummary = best === null ? "No eligible score yet." : `Best eligible score ${best.toFixed(3)}.`;
  const ariaSummary = `${title}. ${measured} of ${points.length} runs measured. ${bestSummary} Individual results are listed in the table.`;

  return (
    <figure className="grid gap-3">
      <figcaption className="text-[15px] font-semibold">{title}</figcaption>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={ariaSummary}
        className="w-full"
      >
        {[0, 0.5, 1].map((v) => (
          <g key={v}>
            <line x1={pad.left} x2={width - pad.right} y1={y(v)} y2={y(v)} stroke="var(--border)" />
            <text x={pad.left - 6} y={y(v) + 4} textAnchor="end" fontSize="10" fill="var(--sub)" fontFamily="var(--mono)">
              {v.toFixed(1)}
            </text>
          </g>
        ))}
        {steps.length > 0 ? (
          <path d={steps.join(" ")} fill="none" stroke="var(--accent)" strokeWidth="2.2" />
        ) : null}
        {points.map((point, i) =>
          point.recall === null ? null : (
            <circle
              key={point.label}
              cx={x(i)}
              cy={y(point.recall)}
              r="4.5"
              fill={point.eligible ? "var(--accent)" : "var(--panel)"}
              stroke={point.eligible ? "var(--accent)" : "var(--bad)"}
              strokeWidth="1.8"
            >
              <title>{`${point.label}: Recall@10 ${point.recall.toFixed(3)} (${point.eligible ? "eligible" : "rejected"})`}</title>
            </circle>
          ),
        )}
      </svg>
      <div className="table-scroll" role="region" aria-label="Trajectory results table" tabIndex={0}>
        <Table>
          <THead>
            <Th>Candidate</Th>
            <Th>Recall@10</Th>
            <Th>Outcome</Th>
          </THead>
          <tbody>
            {points.map((point) => (
              <tr key={point.label}>
                <Td>{point.label}</Td>
                <Td>
                  <span className="tnum font-mono text-[13px]">
                    {point.recall === null ? "— no result" : point.recall.toFixed(3)}
                  </span>
                </Td>
                <Td>
                  {point.recall === null ? (
                    <span className="text-muted">missing</span>
                  ) : point.eligible ? (
                    <span>eligible</span>
                  ) : (
                    <span className="text-failure">rejected</span>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      </div>
    </figure>
  );
}

// Static latitude bands with a varying dot radius, drawn once per page load.
const rings = Array.from({ length: 52 }, (_, band) => {
  const latitude = Math.PI * ((band + 0.5) / 52 - 0.5);
  const radius = Math.cos(latitude);
  const count = Math.ceil(105 * radius);
  const paths = ["", "", ""];
  for (let i = 0; i < count; i++) {
    const angle = (i * Math.PI) / count;
    const x = Math.cos(angle) * radius;
    const y = Math.sin(latitude);
    const depth = Math.sin(angle) * radius;
    const intensity = Math.sin(9 * x + 4 * y) + Math.cos(9 * y - 4 * depth) + Math.sin(8 * depth);
    const bucket = intensity > 1 ? 2 : intensity > -0.5 ? 1 : 0;
    paths[bucket] += `M${(200 * x).toFixed(1)},${(200 * y).toFixed(1)}h.01`;
  }
  return paths;
});

export function ResearchSky() {
  return <svg className="research-sky" aria-hidden="true" viewBox="-600 -220 1200 440" fill="none" stroke="currentColor" strokeLinecap="round">
    {[-490, 0, 490].map(x => <g key={x} transform={`translate(${x} 0) rotate(${x > 0 ? -25 : 25}) scale(${x ? 0.96 : 1.05})`} opacity={x ? 0.86 : 0.6}>
      {[1.35, 2.6, 4.2].map((size, i) => <path key={size} strokeWidth={size} opacity={[0.28, 0.56, 1][i]} d={rings.map(row => row[i]).join("")} />)}
      <ellipse rx="241" ry="74" opacity=".45" strokeDasharray="1 7" />
    </g>)}
  </svg>;
}

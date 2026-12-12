export function AgentFace({ index = 0, size = 48 }: { index?: number; size?: number }) {
  const [shell, visor, eye] = [
    ["#ff813e","#361a26","#ffe6a1"], ["#f4bc50","#482416","#ffe4ab"],
    ["#ec958b","#421e35","#ffd074"], ["#c5c178","#352e1c","#ffe4a5"],
  ][index % 4]!;
  return <svg width={size} height={size} viewBox="0 0 72 72" className="shrink-0" fill="none" aria-hidden="true">
    <circle cx="36" cy="36" r="35" fill={shell} fillOpacity=".19"/>
    <path d="M36 22v-9" stroke={shell} strokeWidth="4"/><circle cx="36" cy="11" r="4.5" fill={eye} stroke={visor} strokeWidth="2"/>
    <rect x="7" y="31" width="58" height="15" rx="6" fill={visor}/>
    <rect x="12" y="18" width="48" height="39" rx="16" fill={shell}/>
    <path d="M21 23q3-2 9-2h12" stroke="#ffe2ab" strokeOpacity=".8" strokeWidth="2.5" strokeLinecap="round"/>
    <rect x="17" y="26" width="38" height="24" rx="11" fill={visor}/>
    {index % 3 === 1 ? <path d="M24 39q4-8 8 0m8 0q4-8 8 0" stroke={eye} strokeWidth="3" strokeLinecap="round"/> :
      <path d="M28 35v5m16-5v5" stroke={eye} strokeWidth="4" strokeLinecap="round"/>}
    <path d="M33 44q3 3 6 0" stroke={eye} strokeWidth="1.6" strokeLinecap="round"/>
    <ellipse cx="36" cy="63" rx="15" ry="2.5" fill={shell} opacity=".45"/>
  </svg>;
}

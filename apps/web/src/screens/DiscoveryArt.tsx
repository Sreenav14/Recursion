import { useId } from "react";

/** Decorative research notebook, with per-instance paint IDs for shared layouts. */
export function DiscoveryArt() {
  const id = useId();
  return <svg className="discovery-art" viewBox="0 0 350 210" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id={id + "cover"} x1="0" x2="1" y1="0" y2="1">
        <stop stopColor="#ff975d" /><stop offset="1" stopColor="#952d27" />
      </linearGradient>
      <linearGradient id={id + "glass"} x1="0" y1="0" x2="1" y2="1">
        <stop stopColor="#f9e8bf" /><stop offset="1" stopColor="#fad69a" />
      </linearGradient>
    </defs>
    <ellipse cx="181" cy="173" rx="118" ry="15" fill="#a43b22" opacity=".1" />
    <path d="M30 139C-12 61 319 3 324 78c3 51-203 136-282 78" stroke="#b27852" strokeWidth="1.6" strokeDasharray="3 6" strokeLinecap="round" />
    <path d="m264 22 4 10 10 4-10 4-4 10-4-10-10-4 10-4Z" fill="#ff8063" />
    <path d="m61 49 3 8 8 3-8 3-3 8-3-8-8-3 8-3Z" fill="#c65732"/>
    <circle cx="35" cy="106" r="6" fill="#eeb54a" />
    <circle cx="307" cy="117" r="5" fill="#f48753" />
    <g transform="rotate(-11 155 112)">
      <rect x="81" y="37" width="145" height="131" rx="12" fill="#752a38" />
      <rect x="81" y="31" width="145" height="131" rx="12" fill={`url(#${id}cover)`} />
      <rect x="92" y="34" width="126" height="122" rx="8" fill="#f5ce9b" />
      <rect x="92" y="28" width="126" height="123" rx="8" fill="white" />
      {[47, 66, 85, 104, 123, 142].map(y => <g key={y}>
        <circle cx="100" cy={y} r="4" fill="#deb684" />
        <path d={`M78 ${y}h22`} stroke="#442233" strokeWidth="4" strokeLinecap="round" />
      </g>)}
      <g strokeLinecap="round" strokeWidth="5">
        <path d="M118 48h30" stroke="#b54026" />
        <path d="M118 62h75m-75 11h53m-53 55h75m-75 10h40" stroke="#ffdcb8" />
      </g>
      <path d="M120 113v-10m12 10V92m12 21V99m12 14V87" stroke="#c7842a" strokeWidth="7" strokeLinecap="round" />
      <path d="M182 28h17v32l-8.5-7-8.5 7Z" fill="#ff826e" />
    </g>
    <g strokeLinecap="round">
      <path d="m250 129 40 40" stroke="#5e2430" strokeWidth="18" />
      <path d="m261 139 29 29" stroke="#ff8063" strokeWidth="19" />
      <path d="m265 139 25 25" stroke="#ffb19d" strokeWidth="4" />
      <circle cx="218" cy="99" r="48" fill="#492439" />
      <circle cx="218" cy="96" r="45" stroke="#e36038" strokeWidth="8" fill={`url(#${id}glass)`} />
      <path d="M188 81q9-17 29-19" stroke="white" strokeWidth="5" />
      <path d="m189 111 18-20 15 11 23-24" stroke="#805918" strokeWidth="4" strokeLinejoin="round" />
      <circle cx="207" cy="91" r="4" fill="white" stroke="#805918" strokeWidth="2" />
      <circle cx="222" cy="102" r="4" fill="white" stroke="#805918" strokeWidth="2" />
      <circle cx="245" cy="78" r="5" fill="#ff8063" stroke="white" strokeWidth="2" />
    </g>
  </svg>;
}

"use client";

export default function BeeNetworkIcon({ size = 24, className = "", contrastColor }: { size?: number; className?: string; contrastColor?: string }) {
  const cc = contrastColor || "rgba(0,0,0,0.35)";
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 48 48"
      width={size}
      height={size}
      fill="currentColor"
      className={className}
    >
      {/* ── Hexagon frame ── */}
      <polygon
        points="24,2 44,13.5 44,34.5 24,46 4,34.5 4,13.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.8"
        strokeLinejoin="round"
      />

      {/* ── Bee body ── */}
      {/* Abdomen (rear, striped) */}
      <ellipse cx="20" cy="26.5" rx="7.5" ry="5.5" />
      {/* Stripe cutouts */}
      <rect x="16" y="22.5" width="1.4" height="8" rx="0.7" fill={cc} />
      <rect x="19" y="21.5" width="1.4" height="10" rx="0.7" fill={cc} />
      <rect x="22" y="22" width="1.4" height="9" rx="0.7" fill={cc} />

      {/* Thorax */}
      <ellipse cx="28.5" cy="25" rx="4" ry="4" />

      {/* Head */}
      <circle cx="34" cy="23.5" r="3" />
      {/* Eye */}
      <circle cx="35.5" cy="22.5" r="1" fill={cc} />

      {/* Stinger */}
      <polygon points="12.5,26.5 9,25.5 9,27.5" />

      {/* ── Wings (translucent) ── */}
      <ellipse cx="28" cy="17" rx="6" ry="3.5" opacity="0.35" transform="rotate(-15 28 17)" />
      <ellipse cx="25" cy="34" rx="5.5" ry="3" opacity="0.3" transform="rotate(12 25 34)" />

      {/* ── Antennae ── */}
      <path d="M36,21 Q38,17 40,15.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M36.5,22 Q39,19.5 41.5,19" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="40" cy="15" r="1.2" />
      <circle cx="42" cy="18.5" r="1.1" />

      {/* ── Legs ── */}
      <path d="M25,31 L23,36" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M28,31.5 L27,37" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M31,30.5 L31.5,36.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />

      {/* ── Network nodes at hex vertices ── */}
      <circle cx="24" cy="2" r="2.2" opacity="0.6" />
      <circle cx="44" cy="13.5" r="2.2" opacity="0.6" />
      <circle cx="44" cy="34.5" r="2.2" opacity="0.6" />
      <circle cx="24" cy="46" r="2.2" opacity="0.6" />
      <circle cx="4" cy="34.5" r="2.2" opacity="0.6" />
      <circle cx="4" cy="13.5" r="2.2" opacity="0.6" />
    </svg>
  );
}

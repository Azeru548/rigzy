export function BrandMark({
  size = 32,
  tone = "dark",
}: {
  size?: number;
  tone?: "dark" | "paper";
}) {
  const ground = tone === "paper" ? "#356B2D" : "#B7F36B";
  const bar = tone === "paper" ? "#F6F3EA" : "#10120F";

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      role="img"
      aria-label="Rigzy"
      focusable="false"
    >
      <rect width="32" height="32" rx="7" fill={ground} />
      <rect x="6" y="17" width="4" height="9" rx="1" fill={bar} />
      <rect x="14" y="11" width="4" height="15" rx="1" fill={bar} />
      <rect x="22" y="5" width="4" height="21" rx="1" fill={bar} />
    </svg>
  );
}

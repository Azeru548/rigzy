export function BrandMark({ size = 32 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      role="img"
      aria-label="Rigzy"
      focusable="false"
    >
      <rect width="32" height="32" rx="7" fill="#B7F36B" />
      <rect x="6" y="17" width="4" height="9" rx="1" fill="#10120F" />
      <rect x="14" y="11" width="4" height="15" rx="1" fill="#10120F" />
      <rect x="22" y="5" width="4" height="21" rx="1" fill="#10120F" />
    </svg>
  );
}

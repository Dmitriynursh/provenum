/** Знак Provenum: буква P и точка-источник. */
export function Mark({ stroke = "var(--ink)", dot = "var(--s1)", cls, extra }: { stroke?: string; dot?: string; cls?: string; extra?: React.ReactNode }) {
  return (
    <svg className={cls} viewBox="10 4 42 57" aria-hidden="true">
      {extra}
      <path d="M18 41V10.5h15.5a13 13 0 0 1 0 26H29" fill="none" stroke={stroke} strokeWidth="9" />
      <circle cx="18" cy="52.5" r="6.5" fill={dot} />
    </svg>
  );
}

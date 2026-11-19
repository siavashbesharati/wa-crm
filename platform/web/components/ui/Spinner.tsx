"use client";

export function Spinner({
  dark = false,
  lg = false
}: {
  dark?: boolean;
  lg?: boolean;
}) {
  return <span className={`spinner ${dark ? "dark" : ""} ${lg ? "lg" : ""}`} aria-hidden />;
}

/** Page-level loading indicator while route data loads. */
export function PageLoading({
  label = "در حال بارگذاری…"
}: {
  label?: string;
  variant?: "page" | "compact" | "list";
}) {
  return (
    <div className="page-loading" aria-busy="true" aria-label={label}>
      <Spinner dark lg />
      <span>{label}</span>
    </div>
  );
}

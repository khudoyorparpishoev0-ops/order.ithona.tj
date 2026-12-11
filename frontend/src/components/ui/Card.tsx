import type { ReactNode } from "react";

export function Card({ title, children, className = "" }: { title?: string; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-border bg-surface p-4 shadow-sm md:p-6 ${className}`}>
      {title ? <h2 className="mb-3 text-lg font-semibold text-text">{title}</h2> : null}
      {children}
    </section>
  );
}

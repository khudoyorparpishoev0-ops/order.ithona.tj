import type { ReactNode } from "react";

export function EmptyState({ title, text, action }: { title: string; text?: string; action?: ReactNode }) {
  return (
    <div data-testid="empty-state" className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border-strong bg-surface p-8 text-center">
      <p className="text-lg font-semibold text-text">{title}</p>
      {text ? <p className="text-sm text-text-secondary">{text}</p> : null}
      {action}
    </div>
  );
}

export function ErrorState({ title, text, requestId, action }: { title: string; text?: string; requestId?: string | null; action?: ReactNode }) {
  return (
    <div role="alert" data-testid="error-state" className="flex flex-col items-center gap-2 rounded-lg border border-danger bg-danger-bg p-8 text-center">
      <p className="text-lg font-semibold text-danger">{title}</p>
      {text ? <p className="text-sm text-text">{text}</p> : null}
      {requestId ? <p className="num text-xs text-text-secondary">{requestId}</p> : null}
      {action}
    </div>
  );
}

export function Skeleton({ lines = 3, label }: { lines?: number; label: string }) {
  return (
    <div role="status" aria-label={label} data-testid="skeleton" className="flex flex-col gap-3">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className="h-6 animate-pulse rounded-md bg-surface-sunken" />
      ))}
    </div>
  );
}

import { useId, type InputHTMLAttributes } from "react";

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  error?: string;
  hint?: string;
  numeric?: boolean;
}

export function Input({ label, error, hint, numeric = false, className = "", id, ...rest }: InputProps) {
  const auto = useId();
  const inputId = id ?? auto;
  const describedBy = error ? `${inputId}-err` : hint ? `${inputId}-hint` : undefined;
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={inputId} className="text-sm font-medium text-text">{label}</label>
      <input
        id={inputId}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        className={`h-control rounded-md border bg-surface px-3 text-base text-text placeholder:text-text-disabled ${error ? "border-danger" : "border-border-strong"} ${numeric ? "num text-right" : ""} ${className}`}
        {...rest}
      />
      {error ? <p id={`${inputId}-err`} role="alert" className="text-sm text-danger">{error}</p> : hint ? <p id={`${inputId}-hint`} className="text-sm text-text-secondary">{hint}</p> : null}
    </div>
  );
}

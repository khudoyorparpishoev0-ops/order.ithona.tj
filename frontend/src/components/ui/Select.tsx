import { useId, type SelectHTMLAttributes } from "react";

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label: string;
  options: readonly { value: string; label: string }[];
  /** Подпись видна только программам чтения с экрана (компактные переключатели в шапке). */
  labelHidden?: boolean;
}

export function Select({ label, options, labelHidden = false, className = "", id, ...rest }: SelectProps) {
  const auto = useId();
  const selectId = id ?? auto;
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={selectId} className={labelHidden ? "sr-only" : "text-sm font-medium text-text"}>{label}</label>
      <select id={selectId} className={`h-control rounded-md border border-border-strong bg-surface px-2 text-sm text-text ${className}`} {...rest}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  );
}

import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

// One choice among a few: native radio buttons, drawn as a segmented control.
export function Segmented<V extends string>({
  name,
  legend,
  value,
  options,
  onChange,
}: {
  name: string;
  legend: ReactNode;
  value: V;
  options: { value: V; label: string; text?: string }[];
  onChange: (v: V) => void;
}) {
  return (
    <fieldset className="flex min-w-0 flex-col gap-2">
      <legend className="mb-2 text-sm font-medium leading-5">{legend}</legend>
      <div className="grid auto-cols-fr grid-flow-col rounded-md border border-input p-0.5 shadow-xs">
        {options.map((o) => (
          <label
            key={o.value}
            className={cn(
              "relative flex h-[30px] cursor-pointer items-center justify-center rounded-[6px] px-3 text-sm has-focus-visible:ring-[3px] has-focus-visible:ring-ring/50 pointer-coarse:h-11",
              value === o.value ? "bg-primary text-primary-foreground" : "hover:bg-accent",
            )}
          >
            <input
              type="radio"
              name={name}
              value={o.value}
              checked={value === o.value}
              onChange={() => onChange(o.value)}
              className="absolute inset-0 cursor-pointer opacity-0"
            />
            {o.label}
          </label>
        ))}
      </div>
      {options.find((o) => o.value === value)?.text && (
        <p className="text-[13px] text-muted-foreground">
          {options.find((o) => o.value === value)?.text}
        </p>
      )}
    </fieldset>
  );
}

// Several choices: native checkboxes, drawn as chips.
export function Chips({
  legend,
  values,
  options,
  onChange,
}: {
  legend: ReactNode;
  values: string[];
  options: { value: string; label: string; off?: boolean; offLabel?: string }[];
  onChange: (v: string[]) => void;
}) {
  return (
    <fieldset className="flex min-w-0 flex-col gap-2">
      <legend className="mb-2 text-sm font-medium leading-5">{legend}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map((o) => {
          const on = values.includes(o.value);
          return (
            <label
              key={o.value}
              className={cn(
                "relative inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-sm has-focus-visible:ring-[3px] has-focus-visible:ring-ring/50 pointer-coarse:h-11",
                on
                  ? "border-primary bg-primary text-primary-foreground"
                  : "border-input hover:bg-accent",
              )}
            >
              <input
                type="checkbox"
                checked={on}
                onChange={() =>
                  onChange(on ? values.filter((v) => v !== o.value) : [...values, o.value])
                }
                className="absolute inset-0 cursor-pointer opacity-0"
              />
              {o.label}
              {o.off && <span className="text-xs opacity-75">({o.offLabel})</span>}
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}

import type { ReactNode } from "react";
import { useI18n } from "@/i18n";
import { FieldLabel } from "./help";
import { Field } from "./layout-parts";
import { Input } from "./ui/input";
import { Switch } from "./ui/switch";

// A limit that may be switched off: « unlimited » is said, never left to an empty field.
export function CapField({
  id,
  label,
  help,
  text,
  onText,
  unlimited,
  onUnlimited,
  offLabel,
  unit,
}: {
  id: string;
  label: string;
  help?: ReactNode;
  text: string;
  onText: (v: string) => void;
  unlimited: boolean;
  onUnlimited: (v: boolean) => void;
  offLabel?: string;
  unit: string;
}) {
  const { t } = useI18n();
  return (
    <Field label={<FieldLabel htmlFor={id} text={label} help={help} />}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="relative w-36">
          <Input
            id={id}
            inputMode="decimal"
            className="pr-14"
            value={unlimited ? "" : text}
            placeholder={unlimited ? "∞" : ""}
            disabled={unlimited}
            required={!unlimited}
            pattern="\s*[0-9]+([.,][0-9]+)?\s*"
            onChange={(e) => onText(e.target.value)}
          />
          {!unlimited && (
            <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm text-muted-foreground">
              {unit}
            </span>
          )}
        </div>
        <label className="flex items-center gap-2 text-sm pointer-coarse:min-h-11">
          <Switch checked={unlimited} onCheckedChange={onUnlimited} />
          {offLabel ?? t("common.unlimited")}
        </label>
      </div>
    </Field>
  );
}

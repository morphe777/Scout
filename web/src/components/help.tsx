import { InfoIcon } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Label } from "@/components/ui/label";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Key } from "@/i18n";
import { useI18n } from "@/i18n";
import { Rich } from "./rich";

// The one tooltip of the app: a title, one idea per line, default value apart at the bottom.
// Not a tab stop (help is never focused); opens on hover, or on tap on a phone.
export function Help({ title, lines, fallback }: { title: Key; lines: Key[]; fallback?: Key }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  return (
    <Tooltip open={open} onOpenChange={setOpen} delayDuration={150}>
      <TooltipTrigger asChild>
        <button
          type="button"
          tabIndex={-1}
          aria-label={t("common.help", { title: t(title) })}
          onClick={() => setOpen((o) => !o)}
          className="touch relative inline-flex size-5 items-center justify-center text-muted-foreground hover:text-foreground"
        >
          <InfoIcon className="size-4" />
        </button>
      </TooltipTrigger>
      <TooltipContent>
        <div className="mb-2 font-semibold ">{t(title)}</div>
        <ul className="flex list-disc flex-col gap-1 pl-4 marker:text-muted-foreground">
          {lines.map((l) => (
            <li key={l}>
              <Rich text={t(l)} />
            </li>
          ))}
        </ul>
        {fallback && <div className="mt-3 text-muted-foreground">{t(fallback)}</div>}
      </TooltipContent>
    </Tooltip>
  );
}

// A field label with its help next to it, outside the <label> (not part of the field's name).
export function FieldLabel({
  htmlFor,
  text,
  help,
}: {
  htmlFor: string;
  text: string;
  help?: ReactNode;
}) {
  return (
    <div className="flex h-5 items-center gap-2">
      <Label htmlFor={htmlFor}>{text}</Label>
      {help}
    </div>
  );
}

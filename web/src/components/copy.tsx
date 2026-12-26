import { CheckIcon, CopyIcon } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/i18n";

// The clipboard only exists on https (or localhost): elsewhere, the old way.
async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.className = "fixed top-0 opacity-0";
    // Inside the open dialog, which keeps the focus.
    (document.querySelector("[role=dialog]") ?? document.body).append(area);
    area.select();
    const done = document.execCommand("copy");
    area.remove();
    return done;
  }
}

export function Copy({ text, label }: { text: string; label: string }) {
  const { t } = useI18n();
  const [done, setDone] = useState<boolean | null>(null);
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      aria-label={label}
      onClick={async (e) => {
        const button = e.currentTarget;
        setDone(await copy(text));
        button.focus();
        setTimeout(() => setDone(null), 2500);
      }}
    >
      {done ? <CheckIcon /> : <CopyIcon />}
      <span aria-live="polite">
        {t(done ? "common.copied" : done === false ? "common.copyFailed" : "common.copy")}
      </span>
    </Button>
  );
}

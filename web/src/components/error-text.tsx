import { ApiError } from "@/api";
import { type Key, useI18n } from "@/i18n";

// Their detail is an identifier that says nothing more to a person.
const QUIET = new Set([
  "llm_not_set",
  "price_needed",
  "unknown_research",
  "unknown_profile",
  "not_confidential",
  "provider_used",
]);

export function useErrorText() {
  const { t } = useI18n();
  return (e: unknown): string => {
    if (e instanceof ApiError) {
      const key = `error.${e.code}` as Key;
      if (e.code === "too_many_attempts") return t(key, { s: e.retryAfter ?? 60 });
      const text = t(key);
      if (text === key)
        return t("error.generic", { code: [e.code, e.info].filter(Boolean).join(" · ") });
      return e.info && !QUIET.has(e.code) ? `${text} (${e.info})` : text;
    }
    return t("error.generic", { code: String(e) });
  };
}

export function ErrorText({ error }: { error: unknown }) {
  const text = useErrorText();
  if (!error) return null;
  return (
    <p role="alert" className="text-sm text-destructive">
      {text(error)}
    </p>
  );
}

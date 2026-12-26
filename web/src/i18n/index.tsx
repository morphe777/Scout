import { createContext, type ReactNode, useContext } from "react";
import en from "./en.json";
import fr from "./fr.json";

export type Language = "fr" | "en";
export type Key = keyof typeof fr;
const DICTS: Record<Language, Record<Key, string>> = { fr, en };

export type T = (key: Key, vars?: Record<string, string | number>) => string;

function translate(lang: Language): T {
  return (key, vars) => {
    let text = DICTS[lang][key] ?? key;
    for (const [k, v] of Object.entries(vars ?? {})) {
      // {n:source|sources}: French counts 0 as singular, English as plural.
      const one = String(v) === "1" || (lang === "fr" && String(v) === "0");
      text = text
        .replace(new RegExp(`\\{${k}:([^|}]*)\\|([^}]*)\\}`, "g"), one ? "$1" : "$2")
        .replaceAll(`{${k}}`, String(v));
    }
    return text;
  };
}

const I18n = createContext<{ lang: Language; t: T }>({ lang: "fr", t: translate("fr") });

export function I18nProvider({ lang, children }: { lang: Language; children: ReactNode }) {
  return <I18n.Provider value={{ lang, t: translate(lang) }}>{children}</I18n.Provider>;
}

export function useI18n() {
  return useContext(I18n);
}

// Days and hours are Paris days and hours, whatever the browser's zone.
import type { Language } from "./i18n";

const PARIS = "Europe/Paris";
const locale = (lang: Language) => (lang === "fr" ? "fr-FR" : "en-GB");
export const NONE = "–";

export function num(lang: Language, n: number | null | undefined, digits = 0): string {
  if (n == null) return NONE;
  return new Intl.NumberFormat(locale(lang), { maximumFractionDigits: digits }).format(n);
}

// Small amounts keep enough digits to be read: 0,004 € and not 0,00 €.
export const euros = (lang: Language, n: number | null | undefined) => amount(lang, n, "EUR");
export const dollars = (lang: Language, n: number | null | undefined) => amount(lang, n, "USD");
function amount(lang: Language, n: number | null | undefined, currency: "EUR" | "USD"): string {
  if (n == null) return NONE;
  const small = n > 0 && n < 0.1;
  return new Intl.NumberFormat(locale(lang), {
    style: "currency",
    currency,
    // « 1,40 $ » and not « 1,40 $US ».
    currencyDisplay: "narrowSymbol",
    minimumFractionDigits: 2,
    maximumFractionDigits: small ? 4 : 2,
  }).format(n);
}

function date(lang: Language, d: Date, options: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat(locale(lang), { timeZone: PARIS, ...options }).format(d);
}

export function dateTime(lang: Language, iso: string | null | undefined): string {
  return iso ? date(lang, new Date(iso), { dateStyle: "short", timeStyle: "short" }) : NONE;
}
export function day(lang: Language, iso: string | null | undefined): string {
  return iso ? date(lang, new Date(iso), { dateStyle: "short" }) : NONE;
}
export const hour = (lang: Language, iso: string) =>
  date(lang, new Date(iso), { hour: "2-digit", minute: "2-digit", second: "2-digit" });

// A calendar day "2026-03-31" or a month "2026-03", read at noon UTC: the same day in Paris.
const calendar = (key: string) => new Date(`${key.length === 7 ? `${key}-15` : key}T12:00:00Z`);
export const dayShort = (lang: Language, key: string) =>
  date(lang, calendar(key), { day: "numeric", month: "short" });
export const monthLong = (lang: Language, key: string) =>
  date(lang, calendar(key), { month: "long", year: "numeric" });
// A moment -> its day in Paris, "2026-12-31".
export const dayKey = (iso: string) =>
  new Intl.DateTimeFormat("sv-SE", { timeZone: PARIS }).format(new Date(iso));
// Today in Paris, "2026-12-31".
export const todayKey = () =>
  new Intl.DateTimeFormat("sv-SE", { timeZone: PARIS }).format(new Date());

export function duration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const min = Math.floor(seconds / 60);
  if (min < 60) return `${min} min ${String(Math.round(seconds % 60)).padStart(2, "0")}`;
  return `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}`;
}

// "12,5" or "12.5" -> 12.5, empty -> null, anything else -> NaN
export function decimal(text: string): number | null {
  const s = text.trim().replace(/\s/g, "").replace(",", ".");
  return s === "" ? null : Number(s);
}
export const field = (lang: Language, n: number | null) =>
  n == null ? "" : String(n).replace(".", lang === "fr" ? "," : ".");

// "https://www.example.com/x, b.fr" -> ["example.com", "b.fr"]
export const domains = (text: string) =>
  text
    .split(/[\s,;]+/)
    .map((x) =>
      x
        .trim()
        .toLowerCase()
        .replace(/^https?:\/\//, "")
        .replace(/^www\./, "")
        .replace(/\/.*$/, ""),
    )
    .filter(Boolean);

// An amount in the currency of the page; a word that is not a currency code stays as it is.
export function money(lang: Language, n: number, currency: string): string {
  if (/^[A-Z]{3}$/.test(currency))
    return new Intl.NumberFormat(locale(lang), { style: "currency", currency }).format(n);
  const figure = new Intl.NumberFormat(locale(lang), {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(n);
  return `${figure} ${currency}`.trim();
}

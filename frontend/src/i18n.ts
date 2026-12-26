import de from "./languages/de";
import es from "./languages/es";
import fr from "./languages/fr";
import it, { type Phrase } from "./languages/it";

export const LANGUAGES = { en: "English", it: "Italiano", fr: "Français", es: "Español", de: "Deutsch" };
export type Language = keyof typeof LANGUAGES;

const COOKIE = "banco_language";
const saved = document.cookie.match(new RegExp(`(?:^|; )${COOKIE}=(\\w+)`))?.[1] ?? "";
/** Read once: the page loads again when it changes, because labels are also constants of the modules. */
export const language: Language = saved in LANGUAGES ? (saved as Language) : "en";
const catalogue: Record<Phrase, string> | null = { en: null, it, fr, es, de }[language];

function remember(value: Language) {
  document.cookie = `${COOKIE}=${value}; path=/; max-age=31536000; samesite=strict`;
}

// Without the cookie the server would answer in the language of the browser.
remember(language);
document.documentElement.lang = language;

export function choose(value: Language) {
  remember(value);
  location.reload();
}

/** The phrase in the language of the user. {0} is the first value, {1} the second. A word after | tells two meanings apart. */
export function t(phrase: Phrase, ...values: unknown[]): string {
  const text = catalogue ? catalogue[phrase] : phrase.split("|")[0];
  return text.replace(/\{(\d)\}/g, (_, index) => {
    const value = values[Number(index)];
    return value === false || value == null ? "" : String(value); // as JSX does
  });
}

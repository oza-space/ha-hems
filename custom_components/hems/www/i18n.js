import en from "./locales/en.js";

const LOCALE_LOADERS = {
  da: () => import("./locales/da.js"),
  de: () => import("./locales/de.js"),
  fr: () => import("./locales/fr.js"),
  es: () => import("./locales/es.js"),
  it: () => import("./locales/it.js"),
  nl: () => import("./locales/nl.js"),
  pt: () => import("./locales/pt.js"),
  pl: () => import("./locales/pl.js"),
  uk: () => import("./locales/uk.js"),
  "zh-Hans": () => import("./locales/zh-Hans.js"),
  ja: () => import("./locales/ja.js"),
  ko: () => import("./locales/ko.js"),
  sv: () => import("./locales/sv.js"),
};

const LANGUAGE_ALIASES = {
  zh: "zh-Hans",
  "zh-cn": "zh-Hans",
  "zh-sg": "zh-Hans",
  "zh-hans": "zh-Hans",
  "zh-hans-cn": "zh-Hans",
  "pt-br": "pt",
  "pt-pt": "pt",
  ru: "uk",
  ua: "uk",
};

const loadedLocales = { en };
const pendingLoads = new Map();

export function resolveLanguage(rawLang) {
  if (!rawLang || typeof rawLang !== "string") {
    return "en";
  }
  const normalized = rawLang.trim();
  const lower = normalized.toLowerCase();
  if (lower === "en" || lower.startsWith("en-")) {
    return "en";
  }
  if (Object.hasOwn(LANGUAGE_ALIASES, lower)) {
    return LANGUAGE_ALIASES[lower];
  }
  if (Object.hasOwn(LOCALE_LOADERS, normalized)) {
    return normalized;
  }
  const base = lower.split("-")[0];
  if (Object.hasOwn(LANGUAGE_ALIASES, base)) {
    return LANGUAGE_ALIASES[base];
  }
  if (Object.hasOwn(LOCALE_LOADERS, base)) {
    return base;
  }
  return "en";
}

export function getLanguage(hass) {
  const raw =
    hass?.locale?.language ||
    hass?.language ||
    (typeof navigator !== "undefined" ? navigator.language : "en");
  return resolveLanguage(raw);
}

export async function ensureLocaleLoaded(hass) {
  const lang = getLanguage(hass);
  if (Object.hasOwn(loadedLocales, lang)) {
    return lang;
  }
  const loader = LOCALE_LOADERS[lang];
  if (!loader) {
    return "en";
  }
  if (pendingLoads.has(lang)) {
    await pendingLoads.get(lang);
    return lang;
  }
  const promise = loader()
    .then((mod) => {
      loadedLocales[lang] = mod.default || mod;
    })
    .catch(() => {
      // Fallback to English if loading fails.
    })
    .finally(() => {
      pendingLoads.delete(lang);
    });
  pendingLoads.set(lang, promise);
  await promise;
  return lang;
}

export function isLocaleLoaded(lang) {
  return Object.hasOwn(loadedLocales, lang);
}

export function translate(hass, key, params = null) {
  const lang = getLanguage(hass);
  const dict = loadedLocales[lang] || loadedLocales.en;
  let template = Object.hasOwn(dict, key)
    ? dict[key]
    : Object.hasOwn(loadedLocales.en, key)
      ? loadedLocales.en[key]
      : key;
  if (params && typeof template === "string") {
    for (const [k, v] of Object.entries(params)) {
      template = template.replaceAll(`{${k}}`, String(v));
    }
  }
  return template;
}

export function createTranslator(hass) {
  return (key, params = null) => translate(hass, key, params);
}

export const SUPPORTED_LOCALES = ["en", ...Object.keys(LOCALE_LOADERS)];

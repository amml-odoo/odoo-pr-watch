const THEME_KEY = "prwatch.theme";
const system = matchMedia("(prefers-color-scheme: dark)");

export function systemTheme() {
  return system.matches ? "dark" : "light";
}

export function effectiveTheme(theme) {
  return theme === "light" || theme === "dark" ? theme : systemTheme();
}

export function applyTheme(theme) {
  const mode = theme === "light" || theme === "dark" ? theme : "auto";
  document.documentElement.dataset.colorMode = mode;
  try {
    localStorage.setItem(THEME_KEY, mode);
  } catch {}
}

export function cachedTheme() {
  try {
    return localStorage.getItem(THEME_KEY);
  } catch {
    return null;
  }
}

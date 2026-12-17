export type ThemeChoice = "light" | "dark" | "system";

const STORAGE_KEY = "undercover-theme";

export function storedTheme(): ThemeChoice {
  const stored = localStorage.getItem(STORAGE_KEY);
  return stored === "light" || stored === "dark" || stored === "system"
    ? stored
    : "system";
}

export function applyTheme(choice: ThemeChoice, persist = true): void {
  const root = document.documentElement;
  if (choice === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", choice);
  if (persist) localStorage.setItem(STORAGE_KEY, choice);
}

export function initTheme(): void {
  applyTheme(storedTheme(), false);
}

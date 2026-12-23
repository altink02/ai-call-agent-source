"use client";

import { useEffect, useState } from "react";

export type ThemeChoice = "light" | "dark" | "system";

const STORAGE_KEY = "aca.theme";

/**
 * Light / Dark / System theme switch (V2 §4).
 *
 * The choice persists in localStorage; "system" follows prefers-color-scheme and
 * reacts to OS changes while the page is open. The no-flash boot script in
 * app/layout.tsx applies the same rule before first paint, so this component
 * only has to keep the live page in sync after user interaction.
 */
export function ThemeSwitcher({ labels }: { labels: Record<ThemeChoice, string> }) {
  const [choice, setChoice] = useState<ThemeChoice>("system");
  const [applied, setApplied] = useState<"light" | "dark">("dark");

  useEffect(() => {
    let stored: string | null = null;
    try {
      stored = localStorage.getItem(STORAGE_KEY);
    } catch {
      stored = null;
    }
    const initial: ThemeChoice =
      stored === "light" || stored === "dark" || stored === "system" ? stored : "system";
    setChoice(initial);
    setApplied(resolve(initial));

    const media = window.matchMedia("(prefers-color-scheme: light)");
    const onChange = () => {
      if ((localStorage.getItem(STORAGE_KEY) || "system") === "system") {
        apply(resolve("system"));
      }
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  function resolve(value: ThemeChoice): "light" | "dark" {
    if (value === "system") {
      return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    return value;
  }

  function apply(theme: "light" | "dark") {
    document.documentElement.setAttribute("data-theme", theme);
    document.documentElement.style.colorScheme = theme;
    setApplied(theme);
  }

  function choose(value: ThemeChoice) {
    setChoice(value);
    try {
      localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // private mode: the in-page theme still applies for this visit
    }
    apply(resolve(value));
  }

  return (
    <div
      role="radiogroup"
      aria-label="Theme"
      className="inline-flex overflow-hidden rounded-md border border-line-strong"
      data-testid="theme-switcher"
    >
      {(["light", "dark", "system"] as ThemeChoice[]).map((value) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={choice === value}
          onClick={() => choose(value)}
          className={`px-3 py-1.5 text-xs font-medium transition-colors ${
            choice === value
              ? "bg-accent text-white"
              : "bg-surface-overlay text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
          }`}
        >
          {labels[value]}
          {choice === value ? (
            <span className="sr-only"> ({applied})</span>
          ) : null}
        </button>
      ))}
    </div>
  );
}

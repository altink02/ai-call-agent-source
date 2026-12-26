/**
 * Locale dictionary integrity (V2 §6/§12).
 *
 * The translator falls back to the raw key when a translation is missing, so a
 * missing key never crashes the UI — it silently shows `studio.compare` to the
 * operator. tsc catches keys used through the typed `t()`, but not keys used
 * through the untyped `tr()` try/catch path, and it never catches a key that
 * exists in English but was never inserted into German or Albanian.
 *
 * These tests pin:
 * 1. all three locales expose EXACTLY the same key set (no drift);
 * 2. every statically referenced key in the source exists in every locale.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { DICTIONARIES, LOCALES } from "@/lib/dictionaries";
import { describe, expect, it } from "vitest";

const ROOT = path.resolve(import.meta.dirname, "..");
const SOURCE_DIRS = ["app", "components", "lib"];

function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (statSync(full).isDirectory()) {
      out.push(...sourceFiles(full));
    } else if (
      /\.(ts|tsx)$/.test(entry) &&
      !entry.endsWith(".test.ts") &&
      !entry.endsWith(".test.tsx")
    ) {
      out.push(full);
    }
  }
  return out;
}

function staticTranslationKeys(): Map<string, string[]> {
  // t("key") / tr("key") with a literal — template literals are dynamic and
  // intentionally skipped (their key is computed at runtime).
  const pattern = /\b(?:t|tr)\(\s*"([^"]+)"/g;
  const found = new Map<string, string[]>();
  for (const dir of SOURCE_DIRS) {
    for (const file of sourceFiles(path.join(ROOT, dir))) {
      const text = readFileSync(file, "utf8");
      for (const match of text.matchAll(pattern)) {
        const key = match[1];
        const files = found.get(key) ?? [];
        files.push(path.relative(ROOT, file));
        found.set(key, files);
      }
    }
  }
  return found;
}

describe("dictionary integrity", () => {
  it("every locale exposes exactly the same keys", () => {
    const reference = Object.keys(DICTIONARIES.en).sort();
    for (const locale of LOCALES) {
      const keys = Object.keys(DICTIONARIES[locale]).sort();
      const missing = reference.filter((key) => !keys.includes(key));
      const extra = keys.filter((key) => !reference.includes(key));
      expect(
        missing,
        `${locale} is missing keys present in en: ${missing.slice(0, 10).join(", ")}`,
      ).toEqual([]);
      expect(
        extra,
        `${locale} has keys en does not: ${extra.slice(0, 10).join(", ")}`,
      ).toEqual([]);
    }
  });

  it("every statically referenced translation key exists in all locales", () => {
    const missing: string[] = [];
    for (const [key, files] of staticTranslationKeys()) {
      for (const locale of LOCALES) {
        if (!(key in DICTIONARIES[locale])) {
          missing.push(`${locale}: ${key} (used in ${files[0] ?? "?"})`);
        }
      }
    }
    expect(missing).toEqual([]);
  });
});

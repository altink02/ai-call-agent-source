"use client";

import { useEffect } from "react";

import { Card, CardBody, ErrorPanel } from "@/components/ui";
import { type Locale, translator } from "@/lib/dictionaries";

/**
 * Shared body for the Next error boundaries (`error.tsx` / `global-error.tsx`).
 *
 * Phase 1 (HTTP 500 / React #441): the dashboard had *no* error boundaries, so any
 * Server Components exception surfaced as a raw digest with no repair instruction.
 * This shows what happened, keeps the digest (safe to share), offers a retry, and
 * gives exactly one repair action — never a stack trace or secret-bearing message.
 */
export function ErrorBoundaryBody({
  locale,
  digest,
  reset,
  isGlobal = false,
}: {
  locale: Locale;
  digest?: string;
  reset?: () => void;
  isGlobal?: boolean;
}) {
  const t = translator(locale);

  useEffect(() => {
    // Console only: the digest is the correlation key into `scripts/docker/diagnose.sh`.
    // eslint-disable-next-line no-console
    console.error("[dashboard] render error", digest);
  }, [digest]);

  const panel = (
    <ErrorPanel
      title={t("error.boundaryTitle")}
      message={`${t("error.boundaryBody")} ${t("error.repair")}`}
      code={digest ? `digest ${digest}` : undefined}
      action={
        reset ? (
          <button
            type="button"
            onClick={reset}
            className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
          >
            {t("error.retry")}
          </button>
        ) : null
      }
    />
  );

  if (isGlobal) return panel;
  return (
    <Card>
      <CardBody>{panel}</CardBody>
    </Card>
  );
}

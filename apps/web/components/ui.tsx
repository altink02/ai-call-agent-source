/**
 * Presentational component kit.
 *
 * Everything here is a Server Component: no hooks, no state, no browser APIs. That keeps the
 * dashboard's JavaScript payload close to zero — the only client components in the app are the
 * login form and the language switcher, both of which genuinely need interactivity.
 *
 * A note on the honesty components (`Pill`, `ErrorPanel`, `HonestyBanner`): they exist so that
 * "unknown", "degraded" and "simulated" have a consistent, visible representation. The API is
 * careful to distinguish "no data" from "zero"; if the UI flattened that back into a dash, the
 * care would have been wasted.
 */

import Link from "next/link";
import type { ReactNode } from "react";

import { EMPTY } from "@/lib/format";

// ---------------------------------------------------------------------------------------------
// Layout primitives
// ---------------------------------------------------------------------------------------------

export function Card({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-xl border border-line-subtle bg-surface-raised shadow-sm ${className}`}
    >
      {children}
    </section>
  );
}

export function CardHeader({
  title,
  subtitle,
  action,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line-subtle px-5 py-4">
      <div className="min-w-0">
        <h2 className="text-sm font-semibold tracking-wide text-ink-primary">{title}</h2>
        {subtitle ? (
          <p className="mt-1 max-w-3xl text-xs leading-relaxed text-ink-muted">{subtitle}</p>
        ) : null}
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </header>
  );
}

export function CardBody({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return <div className={`px-5 py-4 ${className}`}>{children}</div>;
}

export function PageHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-ink-primary">{title}</h1>
        {subtitle ? <p className="mt-1 max-w-3xl text-sm text-ink-secondary">{subtitle}</p> : null}
      </div>
      {action ? <div>{action}</div> : null}
    </div>
  );
}

export function Grid({
  children,
  columns = 4,
}: {
  children: ReactNode;
  columns?: 2 | 3 | 4;
}) {
  const map = {
    2: "sm:grid-cols-2",
    3: "sm:grid-cols-2 lg:grid-cols-3",
    4: "sm:grid-cols-2 lg:grid-cols-4",
  } as const;
  return <div className={`grid grid-cols-1 gap-4 ${map[columns]}`}>{children}</div>;
}

// ---------------------------------------------------------------------------------------------
// Data display
// ---------------------------------------------------------------------------------------------

type Tone = "neutral" | "ok" | "warn" | "danger" | "info" | "accent";

const TONE_CLASS: Record<Tone, string> = {
  neutral: "border-line-strong bg-surface-overlay text-ink-secondary",
  ok: "border-ok/30 bg-ok-soft text-ok",
  warn: "border-warn/30 bg-warn-soft text-warn",
  danger: "border-danger/30 bg-danger-soft text-danger",
  info: "border-info/30 bg-info-soft text-info",
  accent: "border-accent/30 bg-accent-soft text-accent",
};

export function Pill({
  children,
  tone = "neutral",
  title,
}: {
  children: ReactNode;
  tone?: Tone;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap ${TONE_CLASS[tone]}`}
    >
      {children}
    </span>
  );
}

/** A boolean rendered as a labelled yes/no pill, so a table cell never shows a bare `true`. */
export function BoolPill({
  value,
  trueLabel,
  falseLabel,
  invert = false,
  trueTone = "ok",
  falseTone = "neutral",
}: {
  value: boolean;
  trueLabel: string;
  falseLabel: string;
  invert?: boolean;
  trueTone?: Tone;
  falseTone?: Tone;
}) {
  const shown = invert ? !value : value;
  return (
    <Pill tone={shown ? trueTone : falseTone}>{shown ? trueLabel : falseLabel}</Pill>
  );
}

export function StatCard({
  label,
  value,
  hint,
  tone = "neutral",
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: Tone;
}) {
  return (
    <div className="rounded-xl border border-line-subtle bg-surface-raised px-4 py-3.5">
      <div className="text-[11px] font-medium tracking-wide text-ink-muted uppercase">{label}</div>
      <div
        className={`tabular mt-1.5 text-2xl leading-none font-semibold ${
          tone === "warn"
            ? "text-warn"
            : tone === "danger"
              ? "text-danger"
              : tone === "ok"
                ? "text-ok"
                : "text-ink-primary"
        }`}
      >
        {value}
      </div>
      {hint ? <div className="mt-1.5 text-xs text-ink-muted">{hint}</div> : null}
    </div>
  );
}

export interface Column<T> {
  key: string;
  header: ReactNode;
  /** Cell renderer. Returning `null` renders the shared empty placeholder. */
  cell: (row: T) => ReactNode;
  align?: "left" | "right";
  /** Applied to both header and cell; use `tabular` for numeric columns. */
  className?: string;
}

/**
 * A table with no client-side state.
 *
 * Sorting and filtering are done by the API (every list endpoint supports `limit`/`offset`, and
 * several support `search`), so doing them again in the browser would produce two sources of truth
 * for the same question.
 */
export function DataTable<T>({
  columns,
  rows,
  empty,
  getKey,
}: {
  columns: Column<T>[];
  rows: T[];
  empty: ReactNode;
  getKey: (row: T) => string;
}) {
  if (rows.length === 0) return <>{empty}</>;

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-line-subtle">
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={`px-4 py-2.5 text-[11px] font-semibold tracking-wide text-ink-muted uppercase ${
                  column.align === "right" ? "text-right" : "text-left"
                } ${column.className ?? ""}`}
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={getKey(row)}
              className="border-b border-line-subtle/60 last:border-0 hover:bg-surface-hover/60"
            >
              {columns.map((column) => (
                <td
                  key={column.key}
                  className={`px-4 py-2.5 align-top text-ink-secondary ${
                    column.align === "right" ? "text-right" : "text-left"
                  } ${column.className ?? ""}`}
                >
                  {column.cell(row) ?? <span className="text-ink-muted">{EMPTY}</span>}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function KeyValue({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-line-subtle/60 py-1.5 last:border-0">
      <dt className="text-xs text-ink-muted">{label}</dt>
      <dd className="text-right text-sm text-ink-primary">{children}</dd>
    </div>
  );
}

export function DefinitionList({ children }: { children: ReactNode }) {
  return <dl className="text-sm">{children}</dl>;
}

/** A proportional bar used for distributions (languages, outcomes). */
export function DistributionBar({
  entries,
  locale = "en",
  emptyLabel,
}: {
  entries: [string, number][];
  locale?: "en" | "de" | "sq";
  emptyLabel: string;
}) {
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  if (total === 0) return <p className="text-sm text-ink-muted">{emptyLabel}</p>;

  const palette = [
    "var(--color-accent)",
    "var(--color-ok)",
    "var(--color-info)",
    "var(--color-warn)",
    "var(--color-danger)",
  ];

  return (
    <div>
      <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-surface-overlay">
        {entries.map(([label, count], index) => (
          <div
            key={label}
            style={{
              width: `${(count / total) * 100}%`,
              backgroundColor: palette[index % palette.length],
            }}
            title={`${label}: ${count}`}
          />
        ))}
      </div>
      <ul className="mt-3 space-y-1.5">
        {entries.map(([label, count], index) => (
          <li key={label} className="flex items-center gap-2 text-xs">
            <span
              aria-hidden
              className="size-2.5 shrink-0 rounded-full"
              style={{ backgroundColor: palette[index % palette.length] }}
            />
            <span className="text-ink-secondary">{label}</span>
            <span className="tabular ml-auto text-ink-primary">
              {new Intl.NumberFormat(locale).format(count)}
            </span>
            <span className="tabular w-12 text-right text-ink-muted">
              {((count / total) * 100).toFixed(1)}%
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------------------------
// States: empty, error, honesty
// ---------------------------------------------------------------------------------------------

export function EmptyState({
  title,
  hint,
  action,
}: {
  title: string;
  hint?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-5 py-12 text-center">
      <p className="text-sm font-medium text-ink-secondary">{title}</p>
      {hint ? <p className="max-w-md text-xs text-ink-muted">{hint}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </div>
  );
}

/**
 * The error panel every page renders instead of crashing.
 *
 * The API's own `message` is shown verbatim — it is written to be read by an operator, and
 * paraphrasing it would lose the specific detail (for example, that `X-Tenant-Id` must be a UUID).
 */
export function ErrorPanel({
  title,
  message,
  status,
  code,
  action,
}: {
  title: string;
  message: string;
  status?: number;
  code?: string;
  action?: ReactNode;
}) {
  return (
    <div className="rounded-xl border border-danger/30 bg-danger-soft px-5 py-4">
      <div className="flex items-start gap-3">
        <span aria-hidden className="mt-0.5 text-danger">
          ⚠
        </span>
        <div className="min-w-0">
          <p className="text-sm font-medium text-ink-primary">{title}</p>
          <p className="mt-1 text-sm break-words text-ink-secondary">{message}</p>
          {status ? (
            <p className="mt-2 font-mono text-[11px] text-ink-muted">
              {code ? `${code} · ` : ""}HTTP {status}
            </p>
          ) : null}
          {action ? <div className="mt-3">{action}</div> : null}
        </div>
      </div>
    </div>
  );
}

/**
 * Surfaces the platform's own caveats.
 *
 * Every reason string is produced by the API (`degraded_reasons`, `warnings`, `notes`), never
 * composed here. If the dashboard invented its own wording it would eventually disagree with the
 * API about why something is unavailable.
 */
export function HonestyBanner({
  title,
  reasons,
  tone = "warn",
}: {
  title: string;
  reasons: string[];
  tone?: "warn" | "info" | "danger";
}) {
  if (reasons.length === 0) return null;

  const classes =
    tone === "danger"
      ? "border-danger/30 bg-danger-soft"
      : tone === "info"
        ? "border-info/30 bg-info-soft"
        : "border-warn/30 bg-warn-soft";
  const accent = tone === "danger" ? "text-danger" : tone === "info" ? "text-info" : "text-warn";

  return (
    <div className={`rounded-xl border px-5 py-4 ${classes}`}>
      <p className={`text-sm font-medium ${accent}`}>{title}</p>
      <ul className="mt-2 space-y-1">
        {reasons.map((reason) => (
          <li key={reason} className="flex gap-2 text-xs leading-relaxed text-ink-secondary">
            <span aria-hidden className={accent}>
              •
            </span>
            <span className="break-words">{reason}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** A link styled as a secondary button. Used for "view all" style affordances. */
export function LinkButton({
  href,
  children,
}: {
  href: string;
  children: ReactNode;
}) {
  return (
    <Link
      href={href}
      className="inline-flex items-center rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink-primary"
    >
      {children}
    </Link>
  );
}

export function Mono({ children }: { children: ReactNode }) {
  return <span className="font-mono text-xs text-ink-muted">{children}</span>;
}

/** Render a UUID compactly: first segment plus an ellipsis, with the full value on hover. */
export function ShortId({ value }: { value: string | null }) {
  if (!value) return <span className="text-ink-muted">{EMPTY}</span>;
  return (
    <span className="font-mono text-xs text-ink-muted" title={value}>
      {value.slice(0, 8)}
    </span>
  );
}

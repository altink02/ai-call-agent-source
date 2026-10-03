"use client";

import { useFormStatus } from "react-dom";
import type { ReactNode } from "react";

/**
 * Shared form primitives.
 *
 * A separate module from `components/ui.tsx` because these need client-side state
 * (`useFormStatus`) while the UI kit is deliberately all Server Components.
 */

export const inputClass =
  "w-full rounded-lg border border-line-strong bg-surface-overlay px-3 py-2 text-sm text-ink-primary placeholder:text-ink-muted focus:border-accent focus:outline-none disabled:opacity-60";

export const labelClass = "mb-1.5 block text-xs font-medium text-ink-secondary";

export function Field({
  label,
  htmlFor,
  hint,
  error,
  children,
}: {
  label: string;
  htmlFor?: string;
  hint?: ReactNode;
  /** An already-translated message. Rendered in the error style and announced to screen readers. */
  error?: string | null;
  children: ReactNode;
}) {
  return (
    <div>
      <label className={labelClass} htmlFor={htmlFor}>
        {label}
      </label>
      {children}
      {hint && !error ? <p className="mt-1 text-[11px] text-ink-muted">{hint}</p> : null}
      {error ? (
        <p role="alert" className="mt-1 text-[11px] text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export function Checkbox({
  name,
  label,
  defaultChecked,
  hint,
}: {
  name: string;
  label: string;
  defaultChecked?: boolean;
  hint?: string;
}) {
  return (
    <label className="flex items-start gap-2 text-sm text-ink-secondary">
      <input
        type="checkbox"
        name={name}
        defaultChecked={defaultChecked}
        className="mt-0.5 size-4 shrink-0 rounded border-line-strong bg-surface-overlay"
      />
      <span>
        {label}
        {hint ? <span className="mt-0.5 block text-[11px] text-ink-muted">{hint}</span> : null}
      </span>
    </label>
  );
}

/**
 * Submit button that reflects the enclosing form's pending state.
 *
 * `useFormStatus` reads the status of the nearest parent `<form>`, so this must be rendered inside
 * one. It gives the operator a disabled button and a changed label while the Server Action runs,
 * which is the only feedback they get on a slow request.
 */
export function SubmitButton({
  children,
  pendingLabel,
  variant = "primary",
}: {
  children: ReactNode;
  pendingLabel: string;
  variant?: "primary" | "secondary" | "danger";
}) {
  const { pending } = useFormStatus();

  const styles = {
    primary: "bg-accent text-surface-base hover:opacity-90",
    secondary:
      "border border-line-strong bg-surface-overlay text-ink-secondary hover:bg-surface-hover hover:text-ink-primary",
    danger: "border border-danger/40 bg-danger-soft text-danger hover:bg-danger/20",
  }[variant];

  return (
    <button
      type="submit"
      disabled={pending}
      className={`rounded-lg px-4 py-2 text-sm font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${styles}`}
    >
      {pending ? pendingLabel : children}
    </button>
  );
}

/**
 * The error banner used by every write form.
 *
 * `error` is either a translation key (for the form's own messages) or the API's verbatim message.
 * Distinguishing them matters: the API's messages are written to be read by an operator and
 * carry detail that a generic string would lose.
 */
export function FormError({
  error,
  translate,
}: {
  error: string | null;
  /** Maps a translation key to text; unknown strings are returned unchanged. */
  translate: (key: string) => string;
}) {
  if (!error) return null;
  const message = translate(error);
  return (
    <p
      role="alert"
      className="rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-xs leading-relaxed text-ink-secondary"
    >
      {message}
    </p>
  );
}

/** A successful-write banner. Used after a publish, which has no other visible effect. */
export function FormSuccess({ message }: { message: string }) {
  return (
    <p
      role="status"
      className="rounded-lg border border-ok/30 bg-ok-soft px-3 py-2 text-xs text-ink-secondary"
    >
      {message}
    </p>
  );
}

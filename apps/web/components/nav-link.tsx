"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

/**
 * Navigation link with an active state.
 *
 * This is one of only two client components in the dashboard. It is a client component because the
 * active route is only knowable in the browser — `usePathname` has no server equivalent that stays
 * correct across client-side navigation.
 */
export function NavLink({
  href,
  label,
  badge,
}: {
  href: string;
  label: string;
  badge?: string | number;
}) {
  const pathname = usePathname();
  const active = href === "/" ? pathname === "/" : pathname.startsWith(href);

  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={`flex items-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors ${
        active
          ? "bg-accent-soft font-medium text-accent"
          : "text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
      }`}
    >
      <span className="truncate">{label}</span>
      {badge !== undefined && badge !== "" ? (
        <span className="tabular ml-auto rounded bg-surface-overlay px-1.5 py-0.5 text-[10px] text-ink-muted">
          {badge}
        </span>
      ) : null}
    </Link>
  );
}

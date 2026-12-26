/** Loading state for authenticated routes — an honest skeleton, never fake data. */
export default function AppLoading() {
  return (
    <div className="animate-pulse space-y-4" role="status" aria-live="polite">
      <span className="sr-only">Loading…</span>
      <div className="h-8 w-56 rounded-md bg-surface-overlay" />
      <div className="h-4 w-80 max-w-full rounded bg-surface-overlay" />
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <div className="h-28 rounded-xl bg-surface-overlay" />
        <div className="h-28 rounded-xl bg-surface-overlay" />
        <div className="h-28 rounded-xl bg-surface-overlay" />
      </div>
      <div className="h-64 rounded-xl bg-surface-overlay" />
    </div>
  );
}

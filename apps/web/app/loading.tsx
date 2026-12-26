/** Loading state for the public group (login). */
export default function PublicLoading() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-base">
      <div className="h-8 w-40 animate-pulse rounded-md bg-surface-overlay" role="status" aria-live="polite" />
    </div>
  );
}

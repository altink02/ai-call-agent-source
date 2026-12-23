import { ThemeSwitcher, type ThemeChoice } from "@/components/theme-switcher";
import { Card } from "@/components/ui";
import { requireSession } from "@/lib/context";

export const dynamic = "force-dynamic";

export default async function AppearancePage() {
  const { t } = await requireSession();
  const labels: Record<ThemeChoice, string> = {
    light: t("settings.appearance.light"),
    dark: t("settings.appearance.dark"),
    system: t("settings.appearance.system"),
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-xl font-semibold text-ink-primary">
          {t("settings.appearance.title")}
        </h1>
        <p className="text-sm text-ink-muted">
          The console is bilingual-capable by design — every label exists in English, German
          and Albanian. Language follows the browser on first visit and can be pinned in the
          header; this page controls the visual theme.
        </p>
      </header>

      <Card className="space-y-4">
        <div>
          <h2 className="text-base font-semibold text-ink-primary">
            {t("settings.appearance.title")}
          </h2>
          <p className="text-sm text-ink-muted">
            Light and dark are both built on the same semantic colour tokens and verified for
            WCAG AA contrast. &quot;System&quot; follows your operating system preference,
            live.
          </p>
        </div>
        <ThemeSwitcher labels={labels} />
        <p className="text-xs text-ink-muted">
          The choice is remembered on this device (localStorage key <code>aca.theme</code>) and
          applied before the first frame paints, so switching pages never flashes the wrong
          theme.
        </p>
      </Card>

      <Card className="space-y-2">
        <h2 className="text-base font-semibold text-ink-primary">Language</h2>
        <p className="text-sm text-ink-muted">
          Use the language switcher in the top bar (English (US) · German · Albanian). It
          applies to navigation, actions and status messages; agents keep their own configured
          spoken/written language independent of the console language.
        </p>
      </Card>
    </div>
  );
}

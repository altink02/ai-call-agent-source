"use client";

/**
 * Business facts editor (Phase 3.1 §3) — structured prices, opening hours and
 * dated exceptions the owner maintains without touching source.
 *
 * Values are stored exactly as typed (strings, never parsed numbers) and the
 * prompt quotes them verbatim; this card is the accuracy foundation, not the
 * Phase-4 booking platform. Any business fits — nothing here is hard-coded to
 * a benchmark salon.
 */

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";

import { Card, CardBody, CardHeader } from "@/components/ui";
import { Field, inputClass } from "@/components/form-controls";
import { patchAgentAction } from "@/app/actions/agents";
import { translator, type Locale } from "@/lib/dictionaries";
import type { AgentDetail, BusinessFacts } from "@/lib/types";

type Service = {
  name: string;
  price: string;
  currency: string;
  price_qualifier: "exact" | "from" | "estimate";
  unit: string;
  notes: string;
  aliases: string;
  duration_minutes: string;
  active: boolean;
  bookable: boolean;
};
type Exception = { date: string; label: string; closed: boolean; hours: string };
type Discount = {
  description: string;
  conditions: string;
  description_en: string;
  conditions_en: string;
  description_sq: string;
  conditions_sq: string;
};

const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"] as const;

function toState(facts: BusinessFacts | null | undefined): {
  services: Service[];
  hours: Record<string, string>;
  exceptions: Exception[];
  discounts: Discount[];
} {
  return {
    services: (facts?.services ?? []).map((s) => ({
      name: s.name ?? "",
      price: s.price ?? "",
      currency: s.currency ?? "EUR",
      price_qualifier:
        s.price_qualifier === "from" || s.price_qualifier === "estimate"
          ? s.price_qualifier
          : "exact",
      unit: s.unit ?? "",
      notes: s.notes ?? "",
      aliases: (s.aliases ?? []).join(", "),
      duration_minutes: s.duration_minutes == null ? "" : String(s.duration_minutes),
      active: s.active ?? true,
      bookable: s.bookable ?? true,
    })),
    hours: { ...(facts?.opening_hours ?? {}) },
    exceptions: (facts?.exceptions ?? []).map((e) => ({
      date: e.date ?? "",
      label: e.label ?? "",
      closed: e.closed ?? true,
      hours: e.hours ?? "",
    })),
    discounts: (facts?.discounts ?? []).map((d) => ({
      description: d.description ?? "",
      conditions: d.conditions ?? "",
      description_en: d.description_en ?? "",
      conditions_en: d.conditions_en ?? "",
      description_sq: d.description_sq ?? "",
      conditions_sq: d.conditions_sq ?? "",
    })),
  };
}

export function BusinessFactsCard({ agent, locale }: { agent: AgentDetail; locale: Locale }) {
  const t = translator(locale);
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const initial = toState(agent.business_facts);
  const [services, setServices] = useState<Service[]>(initial.services);
  const [serviceQuery, setServiceQuery] = useState("");
  const [hours, setHours] = useState<Record<string, string>>(initial.hours);
  const [exceptions, setExceptions] = useState<Exception[]>(initial.exceptions);
  const [discounts, setDiscounts] = useState<Discount[]>(initial.discounts);

  const save = () => {
    setNote(null);
    startTransition(async () => {
      const business_facts: BusinessFacts = {
        services: services
          .filter((s) => s.name.trim())
          .map((s) => ({
            name: s.name.trim(),
            price: s.price.trim() || null,
            currency: s.currency.trim() || "EUR",
            price_qualifier:
              s.price_qualifier === "from" || s.price_qualifier === "estimate"
                ? s.price_qualifier
                : "exact",
            unit: s.unit.trim(),
            notes: s.notes.trim(),
            aliases: s.aliases
              .split(",")
              .map((a) => a.trim())
              .filter(Boolean),
            duration_minutes: s.duration_minutes.trim()
              ? Number.parseInt(s.duration_minutes.trim(), 10)
              : null,
            active: s.active,
            bookable: s.bookable,
          })),
        discounts: discounts
          .filter((d) => d.description.trim())
          .map((d) => ({
            description: d.description.trim(),
            conditions: d.conditions.trim(),
            // V2.2 A3: per-language renderings persist through the API the
            // same way as the base strings — no key is silently dropped.
            description_en: d.description_en.trim(),
            conditions_en: d.conditions_en.trim(),
            description_sq: d.description_sq.trim(),
            conditions_sq: d.conditions_sq.trim(),
          })),
        opening_hours: Object.fromEntries(
          Object.entries(hours).filter(([, v]) => String(v).trim()),
        ),
        exceptions: exceptions
          .filter((e) => e.date.trim())
          .map((e) => ({
            date: e.date.trim(),
            label: e.label.trim(),
            closed: e.closed,
            hours: e.hours.trim(),
          })),
      };
      const result = await patchAgentAction(agent.id, { business_facts });
      if (!result.ok) {
        setNote({ ok: false, text: result.error ?? "Error" });
        return;
      }
      setNote({ ok: true, text: t("studio.saved") });
      router.refresh();
    });
  };

  const row = "rounded-md border border-line-subtle bg-surface px-2 py-1.5 text-xs";

  return (
    <Card className="lg:col-span-2">
      <CardHeader
        title={t("studio.bfTitle")}
        subtitle={t("studio.bfSubtitle")}
      />
      <CardBody className="space-y-5">
        {/* Services + exact prices */}
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-medium text-ink-secondary">{t("studio.bfServices")}</div>
            <input
              className={`${inputClass} max-w-56`}
              placeholder={t("studio.bfSearch")}
              aria-label={t("studio.bfSearch")}
              value={serviceQuery}
              onChange={(e) => setServiceQuery(e.target.value)}
            />
          </div>
          {services.length === 0 ? (
            <p className="text-xs text-ink-muted">{t("studio.bfNoServices")}</p>
          ) : null}
          {services
            .map((service, idx) => ({ service, idx }))
            .filter(
              ({ service }) =>
                !serviceQuery.trim() ||
                `${service.name} ${service.aliases}`
                  .toLowerCase()
                  .includes(serviceQuery.trim().toLowerCase()),
            )
            .map(({ service, idx }) => (
            <div key={idx} className="space-y-1">
            <div className="grid grid-cols-1 gap-2 md:grid-cols-[2fr_1fr_0.8fr_0.7fr_1fr_1.6fr_auto]">
              <input
                className={inputClass}
                placeholder={t("studio.bfName")}
                value={service.name}
                onChange={(e) =>
                  setServices((list) =>
                    list.map((s, i) => (i === idx ? { ...s, name: e.target.value } : s)),
                  )
                }
              />
              <input
                className={inputClass}
                placeholder={t("studio.bfPrice")}
                value={service.price}
                onChange={(e) =>
                  setServices((list) =>
                    list.map((s, i) => (i === idx ? { ...s, price: e.target.value } : s)),
                  )
                }
              />
              <select
                className={inputClass}
                value={service.price_qualifier}
                aria-label={t("studio.bfQualifier")}
                onChange={(e) =>
                  setServices((list) =>
                    list.map((s, i) =>
                      i === idx
                        ? {
                            ...s,
                            price_qualifier:
                              e.target.value === "from" || e.target.value === "estimate"
                                ? (e.target.value as Service["price_qualifier"])
                                : "exact",
                          }
                        : s,
                    ),
                  )
                }
              >
                <option value="exact">{t("studio.bfExact")}</option>
                <option value="from">{t("studio.bfFrom")}</option>
                <option value="estimate">{t("studio.bfEstimate")}</option>
              </select>
              <input
                className={inputClass}
                placeholder={t("studio.bfCurrency")}
                value={service.currency}
                onChange={(e) =>
                  setServices((list) =>
                    list.map((s, i) => (i === idx ? { ...s, currency: e.target.value } : s)),
                  )
                }
              />
              <input
                className={inputClass}
                placeholder={t("studio.bfUnit")}
                value={service.unit}
                onChange={(e) =>
                  setServices((list) =>
                    list.map((s, i) => (i === idx ? { ...s, unit: e.target.value } : s)),
                  )
                }
              />
              <input
                className={inputClass}
                placeholder={t("studio.bfNotes")}
                value={service.notes}
                onChange={(e) =>
                  setServices((list) =>
                    list.map((s, i) => (i === idx ? { ...s, notes: e.target.value } : s)),
                  )
                }
              />
              <button
                type="button"
                className={row}
                onClick={() => setServices((list) => list.filter((_, i) => i !== idx))}
              >
                ✕
              </button>
            </div>
            <input
              className={inputClass}
              placeholder={t("studio.bfAliases")}
              aria-label={t("studio.bfAliases")}
              value={service.aliases}
              onChange={(e) =>
                setServices((list) =>
                  list.map((s, i) => (i === idx ? { ...s, aliases: e.target.value } : s)),
                )
              }
            />
              <p className="text-xs text-ink-muted">
                {t("studio.bfAliasHint")}
              </p>
            <div className="flex flex-wrap items-center gap-4">
              <label className="flex items-center gap-1.5 text-xs text-ink-secondary">
                {t("studio.bfDuration")}
                <input
                  type="number"
                  min={5}
                  max={600}
                  className={`${inputClass} w-20`}
                  value={service.duration_minutes}
                  onChange={(e) =>
                    setServices((list) =>
                      list.map((s, i) =>
                        i === idx ? { ...s, duration_minutes: e.target.value } : s,
                      ),
                    )
                  }
                />
              </label>
              <label className="flex items-center gap-1.5 text-xs text-ink-secondary">
                <input
                  type="checkbox"
                  checked={service.active}
                  onChange={(e) =>
                    setServices((list) =>
                      list.map((s, i) =>
                        i === idx ? { ...s, active: e.target.checked } : s,
                      ),
                    )
                  }
                />
                {t("studio.bfActive")}
              </label>
              <label className="flex items-center gap-1.5 text-xs text-ink-secondary">
                <input
                  type="checkbox"
                  checked={service.bookable}
                  disabled={!service.active}
                  onChange={(e) =>
                    setServices((list) =>
                      list.map((s, i) =>
                        i === idx ? { ...s, bookable: e.target.checked } : s,
                      ),
                    )
                  }
                />
                {t("studio.bfBookable")}
              </label>
            </div>
            </div>
          ))}
          <button
            type="button"
            className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
            onClick={() =>
              setServices((list) => [
                ...list,
                { name: "", price: "", currency: "EUR", price_qualifier: "exact", unit: "", notes: "", aliases: "", duration_minutes: "", active: true, bookable: true },
              ])
            }
          >
            {t("studio.bfAddService")}
          </button>
        </div>

        {/* Weekly opening hours */}
        <div className="space-y-2">
          <div className="text-xs font-medium text-ink-secondary">{t("studio.bfHours")}</div>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4 lg:grid-cols-7">
            {DAYS.map((day) => (
              <Field key={day} label={t(`studio.bfDay_${day}` as Parameters<typeof t>[0])}>
                <input
                  className={inputClass}
                  placeholder="09:00-18:00"
                  value={hours[day] ?? ""}
                  onChange={(e) => setHours((h) => ({ ...h, [day]: e.target.value }))}
                />
              </Field>
            ))}
          </div>
        </div>

        {/* Dated exceptions */}
        <div className="space-y-2">
          <div className="text-xs font-medium text-ink-secondary">{t("studio.bfExceptions")}</div>
          {exceptions.length === 0 ? (
            <p className="text-xs text-ink-muted">{t("studio.bfNoExceptions")}</p>
          ) : null}
          {exceptions.map((exc, idx) => (
            <div key={idx} className="grid grid-cols-1 gap-2 md:grid-cols-[1fr_2fr_1fr_2fr_auto]">
              <input
                className={inputClass}
                placeholder="2026-12-25"
                value={exc.date}
                onChange={(e) =>
                  setExceptions((list) =>
                    list.map((x, i) => (i === idx ? { ...x, date: e.target.value } : x)),
                  )
                }
              />
              <input
                className={inputClass}
                placeholder={t("studio.bfLabel")}
                value={exc.label}
                onChange={(e) =>
                  setExceptions((list) =>
                    list.map((x, i) => (i === idx ? { ...x, label: e.target.value } : x)),
                  )
                }
              />
              <label className="flex items-center gap-1 text-xs text-ink-secondary">
                <input
                  type="checkbox"
                  checked={exc.closed}
                  onChange={(e) =>
                    setExceptions((list) =>
                      list.map((x, i) => (i === idx ? { ...x, closed: e.target.checked } : x)),
                    )
                  }
                />
                {t("studio.bfClosed")}
              </label>
              <input
                className={inputClass}
                placeholder={t("studio.bfSpecialHours")}
                value={exc.hours}
                disabled={exc.closed}
                onChange={(e) =>
                  setExceptions((list) =>
                    list.map((x, i) => (i === idx ? { ...x, hours: e.target.value } : x)),
                  )
                }
              />
              <button
                type="button"
                className={row}
                onClick={() => setExceptions((list) => list.filter((_, i) => i !== idx))}
              >
                ✕
              </button>
            </div>
          ))}
          <button
            type="button"
            className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
            onClick={() =>
              setExceptions((list) => [...list, { date: "", label: "", closed: true, hours: "" }])
            }
          >
            {t("studio.bfAddException")}
          </button>
        </div>

        {/* Approved discounts — structured so the guard can bind claims */}
        <div className="space-y-2">
          <div className="text-xs font-medium text-ink-secondary">{t("studio.bfDiscounts")}</div>
          {discounts.length === 0 ? (
            <p className="text-xs text-ink-muted">{t("studio.bfNoDiscounts")}</p>
          ) : null}
          {discounts.map((disc, idx) => (
            <div key={idx} className="space-y-2">
              <div className="grid grid-cols-1 gap-2 md:grid-cols-[2fr_2fr_auto]">
                <input
                  className={inputClass}
                  placeholder={t("studio.bfDiscountDesc")}
                  value={disc.description}
                  onChange={(e) =>
                    setDiscounts((list) =>
                      list.map((d, i) => (i === idx ? { ...d, description: e.target.value } : d)),
                    )
                  }
                />
                <input
                  className={inputClass}
                  placeholder={t("studio.bfDiscountConditions")}
                  value={disc.conditions}
                  onChange={(e) =>
                    setDiscounts((list) =>
                      list.map((d, i) => (i === idx ? { ...d, conditions: e.target.value } : d)),
                    )
                  }
                />
                <button
                  type="button"
                  className={row}
                  onClick={() => setDiscounts((list) => list.filter((_, i) => i !== idx))}
                >
                  ✕
                </button>
              </div>
              {/* V2.2 A3: optional owner-authored translations — saved and
                  rendered verbatim, one per supported language. */}
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                <input
                  className={inputClass}
                  aria-label={t("studio.bfDiscountEn")}
                  placeholder={t("studio.bfDiscountEn")}
                  value={disc.description_en}
                  onChange={(e) =>
                    setDiscounts((list) =>
                      list.map((d, i) =>
                        i === idx ? { ...d, description_en: e.target.value } : d,
                      ),
                    )
                  }
                />
                <input
                  className={inputClass}
                  aria-label={t("studio.bfDiscountEnConditions")}
                  placeholder={t("studio.bfDiscountEnConditions")}
                  value={disc.conditions_en}
                  onChange={(e) =>
                    setDiscounts((list) =>
                      list.map((d, i) =>
                        i === idx ? { ...d, conditions_en: e.target.value } : d,
                      ),
                    )
                  }
                />
                <input
                  className={inputClass}
                  aria-label={t("studio.bfDiscountSq")}
                  placeholder={t("studio.bfDiscountSq")}
                  value={disc.description_sq}
                  onChange={(e) =>
                    setDiscounts((list) =>
                      list.map((d, i) =>
                        i === idx ? { ...d, description_sq: e.target.value } : d,
                      ),
                    )
                  }
                />
                <input
                  className={inputClass}
                  aria-label={t("studio.bfDiscountSqConditions")}
                  placeholder={t("studio.bfDiscountSqConditions")}
                  value={disc.conditions_sq}
                  onChange={(e) =>
                    setDiscounts((list) =>
                      list.map((d, i) =>
                        i === idx ? { ...d, conditions_sq: e.target.value } : d,
                      ),
                    )
                  }
                />
              </div>
            </div>
          ))}
          <button
            type="button"
            className="rounded-md border border-line-strong bg-surface-overlay px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
            onClick={() =>
                setDiscounts((list) => [
                  ...list,
                  {
                    description: "",
                    conditions: "",
                    description_en: "",
                    conditions_en: "",
                    description_sq: "",
                    conditions_sq: "",
                  },
                ])
              }
          >
            {t("studio.bfAddDiscount")}
          </button>
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            disabled={pending}
            onClick={save}
            className="rounded-md border border-line-strong bg-surface-overlay px-4 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
          >
            {t("studio.save")}
          </button>
          {note ? (
            <p className={`text-xs ${note.ok ? "text-ok" : "text-danger"}`} role="status">
              {note.text}
            </p>
          ) : null}
        </div>
        <p className="text-[11px] text-ink-muted">{t("studio.bfHint")}</p>
      </CardBody>
    </Card>
  );
}

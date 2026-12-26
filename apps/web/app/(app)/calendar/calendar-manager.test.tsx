/**
 * Owner calendar deep workflow (V2 §10 + V2.1 O9 browser coverage):
 * book-without-time validation → manual booking → slot booking → cancel →
 * reschedule, every step through the shared server actions with their real
 * success and failure rendering. This is the scheduling surface the agent's
 * booking tool must agree with — a regression here is an owner-facing break.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  CalendarManager,
} from "./calendar-manager";
import {
  bookAppointmentAction,
  cancelAppointmentAction,
  rescheduleAppointmentAction,
} from "@/app/actions/calendar";

vi.mock("@/app/actions/calendar", () => ({
  bookAppointmentAction: vi.fn(async () => ({ ok: true, error: null })),
  cancelAppointmentAction: vi.fn(async () => ({ ok: true, error: null })),
  rescheduleAppointmentAction: vi.fn(async () => ({ ok: true, error: null })),
}));

const APPOINTMENT = {
  id: "appt-1",
  start_at: "2026-12-30T14:00:00+01:00",
  duration_minutes: 45,
  service: "Damenhaarschnitt",
  status: "scheduled",
  contact_id: "contact-1",
} as never;

function renderManager(overrides: Partial<Parameters<typeof CalendarManager>[0]> = {}) {
  return render(
    <CalendarManager
      appointments={[APPOINTMENT]}
      slots={["2026-12-31T10:00:00+01:00", "2026-12-31T11:00:00+01:00"]}
      slotsConfigured={true}
      slotsDetail=""
      timezone="Europe/Berlin"
      contacts={[]}
      locale="en"
      contactNames={new Map([["contact-1", "Ada Lovelace"]])}
      {...overrides}
    />,
  );
}

beforeEach(() => {
  vi.mocked(bookAppointmentAction).mockClear().mockResolvedValue({ ok: true, error: null });
  vi.mocked(cancelAppointmentAction).mockClear().mockResolvedValue({ ok: true, error: null });
  vi.mocked(rescheduleAppointmentAction).mockClear().mockResolvedValue({ ok: true, error: null });
});

describe("Calendar deep workflow", () => {
  it("refuses to book without a time and never calls the server", async () => {
    renderManager();
    fireEvent.click(screen.getByRole("button", { name: "Book" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Choose an available slot or enter a date and time.");
    expect(bookAppointmentAction).not.toHaveBeenCalled();
  });

  it("books from a manual date-time with an explicit offset", async () => {
    renderManager();
    fireEvent.change(screen.getByLabelText(/Or enter date & time/i), {
      target: { value: "2026-12-31T15:30" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Book" }));
    await waitFor(() => expect(bookAppointmentAction).toHaveBeenCalledTimes(1));
    const payload = vi.mocked(bookAppointmentAction).mock.calls[0][0];
    expect(payload.start_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/);
    // never naive — the server refuses an instant without an offset
    expect(payload.start_at).toMatch(/(Z|[+-]\d{2}:\d{2})$/);
    expect(payload.duration_minutes).toBe(30);
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Appointment booked.");
    // form resets for the next booking
    expect(screen.getByLabelText(/Or enter date & time/i)).toHaveValue("");
  });

  it("books from a configured availability slot verbatim", async () => {
    renderManager();
    fireEvent.change(screen.getByLabelText(/Available slot/i), {
      target: { value: "2026-12-31T11:00:00+01:00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Book" }));
    await waitFor(() => expect(bookAppointmentAction).toHaveBeenCalledTimes(1));
    expect(vi.mocked(bookAppointmentAction).mock.calls[0][0].start_at).toBe(
      "2026-12-31T11:00:00+01:00",
    );
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Appointment booked.");
  });

  it("surfaces a server booking failure in place", async () => {
    vi.mocked(bookAppointmentAction).mockResolvedValue({
      ok: false,
      error: "That time is already booked.",
    });
    renderManager();
    fireEvent.change(screen.getByLabelText(/Or enter date & time/i), {
      target: { value: "2026-12-31T15:30" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Book" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("That time is already booked.");
    expect(status.className).toContain("text-danger");
  });

  it("cancels an appointment from the list row", async () => {
    renderManager();
    expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(cancelAppointmentAction).toHaveBeenCalledWith("appt-1"));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Appointment cancelled.");
  });

  it("reschedules through the inline row editor", async () => {
    renderManager();
    const save = screen.queryByRole("button", { name: "Save" });
    expect(save).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reschedule" }));
    const editor = await screen.findByRole("button", { name: "Save" });
    const when = editor.parentElement?.querySelector("input");
    expect(when).not.toBeNull();
    fireEvent.change(when as HTMLInputElement, {
      target: { value: "2027-01-05T09:15" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(rescheduleAppointmentAction).toHaveBeenCalledTimes(1),
    );
    const [id, start] = vi.mocked(rescheduleAppointmentAction).mock.calls[0];
    expect(id).toBe("appt-1");
    // timezone-independent: the input is local wall-clock time, the action receives the same instant
    expect(new Date(start).getTime()).toBe(new Date("2027-01-05T09:15").getTime());
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Appointment rescheduled.");
    // inline editor closes after success
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });

  it("shows the not-configured warning instead of slots when hours are missing", () => {
    renderManager({
      slots: [],
      slotsConfigured: false,
      slotsDetail: "Business hours are not configured yet.",
    });
    expect(
      screen.getByText("Business hours are not configured yet."),
    ).toBeInTheDocument();
    // the booking form is still present (manual time remains available)
    expect(screen.getByRole("button", { name: "Book" })).toBeInTheDocument();
  });
});

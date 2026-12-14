import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { clearApiCache } from "@/api/cache";
import AddToCalendar from "@/components/AddToCalendar";
import { DraftDetail } from "@/pages/EmailDraftsPage";
import type { EmailDraft } from "@/api";

afterEach(() => { cleanup(); clearApiCache(); vi.unstubAllGlobals(); });

it("cancels a ready Calendar preview after reads with no write request", async () => {
  const calls: [string, string][] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const path = new URL(input, "http://localhost").pathname;
    const method = init?.method ?? "GET";
    calls.push([method, path]);
    if (method !== "GET") throw Error("Unexpected write on cancel");
    const data = path.endsWith("/integrations")
      ? [{ id: "connection", account_email: "test@example.test", service: "GOOGLE_CALENDAR", status: "CONNECTED" }]
      : [{ calendar_id: "primary", summary: "Test calendar", primary: true }];
    return new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } });
  }));
  const changed = vi.fn();
  const user = userEvent.setup();
  render(<AddToCalendar actionId="test-action" link={null} onChange={changed} />);
  await user.click(screen.getByRole("button", { name: /Add to Google Calendar/ }));
  await screen.findByRole("option", { name: /Test calendar/ });
  await user.click(screen.getByLabelText(/All-day event/));
  fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2030-03-01" } });
  expect(screen.getByRole("button", { name: "Preview event" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("button", { name: "Preview event" })).not.toBeInTheDocument();
  expect(calls).toEqual([["GET", "/api/integrations"], ["GET", "/api/calendar/connection/calendars"]]);
  expect(changed).not.toHaveBeenCalled();
});

it("cancels the final Gmail confirmation without invoking a provider callback or making a request", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const handlers = { onCreateGmailDraft: vi.fn(), onSend: vi.fn(), onEdit: vi.fn(), onSaveRecipients: vi.fn(),
    onApprove: vi.fn(), onReject: vi.fn(), onDelete: vi.fn() };
  const draft: EmailDraft = { id: "draft", organization_id: "org", user_id: "owner", integration_connection_id: "connection",
    source_item_id: null, business_entity_id: null, gmail_thread_id: null, to_recipients: ["test@example.test"],
    subject: "Test", body_text: "Synthetic message", tone: "professional", purpose: "review", referenced_facts: [],
    warnings: [], status: "GMAIL_DRAFT_CREATED", gmail_draft_id: "fake", gmail_sent_message_id: null,
    created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" };
  const user = userEvent.setup();
  render(<DraftDetail draft={draft} {...handlers} busy={false} actionError={null} recipientError={null} />);
  await user.click(screen.getByRole("button", { name: "Send…" }));
  expect(screen.getByRole("button", { name: "Confirm & send" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("button", { name: "Confirm & send" })).not.toBeInTheDocument();
  for (const handler of Object.values(handlers)) expect(handler).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
});

it("binds confirmation to the exact reviewed Calendar payload and recovers from a newer fact", async () => {
  const previewBodies: object[] = [];
  const writes: Record<string, unknown>[] = [];
  const user = userEvent.setup();
  const changed = vi.fn();
  const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), {
    status, headers: { "Content-Type": "application/json" },
  });
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const path = new URL(input, "http://localhost").pathname;
    if (path.endsWith("/integrations")) return response([{ id: "con", service: "GOOGLE_CALENDAR", status: "CONNECTED", account_email: "fixture@example.test" }]);
    if (path.endsWith("/calendars")) return response([{ calendar_id: "fixture", summary: "Fixture Calendar", primary: true }]);
    const body = JSON.parse(String(init?.body));
    if (path.endsWith("/calendar-preview")) {
      previewBodies.push(body);
      return response({ review_token: "revision-" + previewBodies.length, event: {
        summary: body.summary, description: "Current evidence", all_day: true, all_day_date: body.all_day_date,
        start: null, end: null, reminder_minutes: [], recurrence: null,
      } });
    }
    if (path.endsWith("/add-to-calendar")) {
      writes.push(body);
      return writes.length === 1 ? response({ detail: "Review the changed evidence." }, 409) : response({ id: "link" });
    }
    throw Error("Unexpected request: " + path);
  }));
  render(<AddToCalendar actionId="a" link={null} onChange={changed} />);
  await user.click(screen.getByRole("button", { name: /Add to Google Calendar/ }));
  await screen.findByRole("option", { name: /Fixture Calendar/ });
  await user.type(screen.getByLabelText("Title"), "Review milestone");
  await user.click(screen.getByLabelText(/All-day event/));
  fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2030-03-01" } });
  await user.click(screen.getByRole("button", { name: "Preview event" }));
  expect(await screen.findByText("Current evidence")).toBeVisible();
  expect(screen.getByText("2030-03-01 (all day)")).toBeVisible();
  expect(writes).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Confirm & add event" }));
  expect(await screen.findByText("Review the changed evidence.")).toBeVisible();
  expect(screen.getByLabelText("Title")).toHaveValue("Review milestone");
  await user.click(screen.getByRole("button", { name: "Preview event" }));
  await user.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(writes).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: /Add to Google Calendar/ }));
  await user.click(await screen.findByRole("button", { name: "Preview event" }));
  await user.click(await screen.findByRole("button", { name: "Confirm & add event" }));
  expect(writes).toEqual([{ ...previewBodies[0], expected_review_token: "revision-1" }, { ...previewBodies[2], expected_review_token: "revision-3" }]);
  expect(changed).toHaveBeenCalledExactlyOnceWith({ id: "link" });
});

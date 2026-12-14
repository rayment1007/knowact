import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Citation, CopilotResponse } from "@/api";
import { clearApiCache } from "@/api/cache";
import CopilotPage, { CitationList } from "@/pages/CopilotPage";

const currentId = "11111111-1111-4111-8111-111111111111";
const oldId = "22222222-2222-4222-8222-222222222222";
const proposalId = "33333333-3333-4333-8333-333333333333";
const artifactId = "44444444-4444-4444-8444-444444444444";
const currentLink = `/workspace/knowledge?memory=current&fact=version:${currentId}`;
const oldLink = `/workspace/knowledge?memory=history&fact=version:${oldId}`;
const reviewLink = `/workspace/knowledge?memory=needs_review&fact=proposal:${proposalId}`;
const question = "What is the current UAT date?";

const current: Citation = { source_type: "FACT_VERSION", source_id: currentId,
  title: "Project A: UAT review", evidence_excerpt: "UAT = 18 September 2026.",
  timestamp: "2026-09-02T00:00:00Z", deep_link: currentLink, memory_state: "CURRENT",
  fact_version_id: currentId, evidence_id: "evidence-current", source_snapshot_id: "snapshot-current", source_fingerprint: "a".repeat(64) };
const historical: Citation = { ...current, source_id: oldId, title: "Earlier UAT review",
  evidence_excerpt: "UAT = 17 September 2026.", deep_link: oldLink, memory_state: "SUPERSEDED", fact_version_id: oldId };

let answer: CopilotResponse;
let confirmStatus: number;
let requests: { path: string; method: string; body: Record<string, unknown> }[];
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json" },
});

beforeEach(() => {
  clearApiCache(); confirmStatus = 200; requests = [];
  answer = { intent: "ASK", answer: "The current date is 18 September [1]. Previously it was 17 September [2].",
    citations: [current, historical], insufficient_evidence: false, suggested_artifact: null,
    answer_id: "answer-id", memory_mode: "history", memory_warnings: [] };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const path = String(input), method = options?.method ?? "GET";
    requests.push({ path, method, body: JSON.parse(String(options?.body ?? "{}")) });
    if (path.endsWith("/suggested-questions")) return json({ questions: [question], fixed: [question], dynamic: [] });
    if (path.endsWith("/ask")) return json(answer);
    if (path.endsWith("/confirm")) return json(confirmStatus === 200
      ? { applied: true, kind: "ACTION_ITEM", created_id: "created-action", message: "Action created from the reviewed suggestion." }
      : { detail: "The accepted fact changed." }, confirmStatus);
    throw new Error(`Unexpected request ${method} ${path}`);
  }));
});
afterEach(() => { cleanup(); clearApiCache(); vi.unstubAllGlobals(); });

function suggestAction() {
  answer = { ...answer, intent: "ACT", answer: null, citations: [current], suggested_artifact: {
    kind: "ACTION_ITEM", status: "SUGGESTED", tier: "ACT", artifact_id: artifactId, revision: 7,
    title: "Prepare the UAT checklist", body: "Prepare it for 18 September 2026.",
    details: { client_visible_text: "This text must never be trusted as the confirmation payload." },
  } };
}

async function ask() {
  const user = userEvent.setup();
  render(<MemoryRouter><CopilotPage embedded /></MemoryRouter>);
  await user.click(await screen.findByRole("button", { name: question }));
  return user;
}

describe("Copilot versioned memory and stored artifacts", () => {
  it("distinguishes current and historical citations and opens their exact versions", async () => {
    await ask();
    expect(await screen.findByText("Current confirmed fact")).toBeInTheDocument();
    expect(screen.getByText("Historical fact · superseded")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Source 1: Project A: UAT review" })).toHaveAttribute("href", currentLink);
    expect(screen.getByRole("link", { name: "Source 2: Earlier UAT review" })).toHaveAttribute("href", oldLink);
    expect(screen.getAllByRole("link", { name: "View source →" }).map(link => link.getAttribute("href"))).toEqual([currentLink, oldLink]);
    expect(requests.some(request => request.path.endsWith("/confirm"))).toBe(false);
  });

  it("keeps deterministic unresolved warnings visible when evidence is insufficient", async () => {
    answer = { ...answer, answer: "There is not enough evidence to confirm a date.", insufficient_evidence: true,
      citations: [], memory_warnings: [{ message: "UAT has an unresolved conflict; the current value has not changed.",
        identity_id: "identity-id", proposal_id: proposalId, deep_link: reviewLink }] };
    await ask();
    expect(await screen.findByText("There is not enough evidence to confirm a date.")).toBeInTheDocument();
    expect(screen.getByText(/UAT has an unresolved conflict/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review fact →" })).toHaveAttribute("href", reviewLink);
    expect(screen.queryByRole("button", { name: "Confirm & apply" })).not.toBeInTheDocument();
  });

  it("confirms only the server artifact id and reviewed revision after an explicit click", async () => {
    suggestAction();
    const user = await ask();
    const confirm = await screen.findByRole("button", { name: "Confirm & apply" });
    expect(screen.getByText("Prepare the UAT checklist")).toBeInTheDocument();
    expect(requests.some(request => request.path.endsWith("/confirm"))).toBe(false);
    await user.click(confirm);
    expect(await screen.findByText("Action created from the reviewed suggestion.")).toBeInTheDocument();
    const confirmed = requests.filter(request => request.path.endsWith("/confirm"));
    expect(confirmed).toHaveLength(1);
    expect(confirmed[0].method).toBe("POST");
    expect(confirmed[0].body).toEqual({ artifact_id: artifactId, expected_revision: 7 });
  });

  it("asks for a fresh suggestion after a stale-evidence refusal and does not report success", async () => {
    suggestAction(); confirmStatus = 409;
    const user = await ask();
    await user.click(await screen.findByRole("button", { name: "Confirm & apply" }));
    expect(await screen.findByText("The evidence for this suggestion changed. Ask again and review a fresh suggestion.")).toBeInTheDocument();
    expect(screen.queryByText("Action created from the reviewed suggestion.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm & apply" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Ask Copilot"), "Prepare a fresh suggestion");
    expect(screen.getByRole("button", { name: "Ask" })).toBeEnabled();
    await waitFor(() => expect(requests.filter(request => request.path.endsWith("/confirm"))).toHaveLength(1));
  });

  it("labels general context, raw statements and unconfirmed claims separately", () => {
    render(<MemoryRouter><CitationList citations={[
      { ...current, source_id: "general", memory_state: "GENERAL_CONTEXT" },
      { ...current, source_id: "raw", memory_state: "RAW_SOURCE" },
      { ...current, source_id: "pending", memory_state: "UNCONFIRMED" },
    ]} /></MemoryRouter>);
    expect(screen.getByText("General knowledge context")).toBeInTheDocument();
    expect(screen.getByText("Original source statement")).toBeInTheDocument();
    expect(screen.getByText("Unconfirmed source claim")).toBeInTheDocument();
  });
});

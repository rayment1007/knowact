import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import FactReview, { FactEvidenceCard, FactHistory, FactVersionPanel } from "@/components/workspace/FactReview";
import FactWorkspace from "@/components/workspace/FactWorkspace";
import { clearApiCache, invalidateApiCache } from "@/api/cache";
import { FACT_PATH, type FactIdentitySuggestion, type FactProposalDetail, type FactVersion, type ProjectStatusValue } from "@/api/factMemory";

const candidateId = "11111111-1111-4111-8111-111111111111";
const resolvedId = "22222222-2222-4222-8222-222222222222";
const identityId = "33333333-3333-4333-8333-333333333333";
const projectId = "44444444-4444-4444-8444-444444444444";
const headId = "55555555-5555-4555-8555-555555555555";
const stamp = "2026-11-04T01:00:00Z";
const fingerprint = "a".repeat(64);
let candidate: FactProposalDetail;
let resolved: FactProposalDetail;
let calls: { path: string; method: string; body: Record<string, unknown> }[];
let staleEdit: boolean;
let failReads: boolean;
let suggestions: FactIdentitySuggestion[];
let adviceStatus: number;
let listExpiry: string | null;
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "content-type": "application/json" } });
function version(id = headId, number = 1): FactVersion {
  return { id, identity_id: identityId, version_number: number, value_json: { date: "2026-09-17", precision: "DATE" },
    status: number === 1 ? "SUPERSEDED" : "CURRENT", predecessor_id: number === 1 ? null : headId,
    approved_by: "reviewer-id", approved_by_name: "Ray", approved_at: stamp, redacted_at: null, normalization_version: "M1_DATE_V1" };
}
function detail(): FactProposalDetail {
  return { proposal: { id: resolvedId, identity_id: identityId, evidence_id: "evidence-id", revision: 2,
    value_json: { date: "2026-09-18", precision: "DATE" }, relationship: "REVISION", comparison_ready: true,
    expected_head_id: headId, status: "PENDING", result_version_id: null, redacted_at: null, created_at: stamp, updated_at: stamp,
    extraction_context: { subject: "UAT review", identity_unverified: false },
    comparison_json: { reasons: ["The newer source explicitly reschedules this meeting."], can_approve: true, needs_resolution_reason: false } },
    identity: { id: identityId, project_id: projectId, fact_type: "MEETING_TIME", canonical_key: "uat review", occurrence_key: "release 1" },
    project_name: "Project A", current: { ...version(), status: "CURRENT" },
    evidence: { id: "evidence-id", excerpt: "UAT review moved from 17 September 2026 to 18 September 2026.", locator_json: {}, redacted_at: null,
      source: { id: "snapshot", source_kind: "email", source_id: candidateId, source_fingerprint: fingerprint, source_title: "Updated UAT email", source_time: stamp, captured_at: stamp, available: true, purged_at: null } },
    current_evidence: [], current_evidence_total: 0,
    lineage: { candidate_id: candidateId, candidate_revision: 1, resolved_proposal_id: resolvedId, active: true, candidate_current_revision: 1, candidate_status: "PENDING" },
    active_resolution_id: null, pending_peers: [], pending_peers_total: 0, can_approve: true, needs_resolution_reason: false };
}
beforeEach(() => {
  clearApiCache(); calls = []; staleEdit = false; failReads = false; resolved = detail();
  suggestions = []; adviceStatus = 200; listExpiry = null;
  candidate = structuredClone(resolved);
  candidate.proposal = { ...candidate.proposal, id: candidateId, revision: 1, relationship: "UNCLEAR", comparison_ready: false,
    expected_head_id: null, extraction_context: { subject: "UAT review", identity_unverified: true }, comparison_json: {} };
  candidate.identity = { ...candidate.identity, canonical_key: "candidate:unverified" }; candidate.current = null;
  candidate.lineage = null; candidate.can_approve = false;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
    const url = new URL(String(input), "http://localhost"), path = url.pathname.replace(/^\/api/, ""), method = options?.method ?? "GET";
    const body = JSON.parse(String(options?.body ?? "{}"));
    calls.push({ path: path + url.search, method, body });
    if (path === "/business-entities") return json([{ id: projectId, name: "Project A", entity_type: "PROJECT" }]);
    if (path === FACT_PATH + "/identities") return json({ items: [{ ...resolved.identity, project_name: "Project A", current: resolved.current }], total: 1, limit: 10, offset: 0 });
    if (path === `${FACT_PATH}/proposals/${candidateId}/identity-suggestions`) return json({ items: suggestions, restricted: false });
    if (path === `${FACT_PATH}/proposals/${resolvedId}/advice`) {
      if (adviceStatus !== 200) return json({ detail: "Comparison advice is unavailable." }, adviceStatus);
      return json({ provider: "mock", relationship: "SAME", rule_relationship: resolved.proposal.relationship,
        agrees_with_rules: false, reason: "Both sources mention the same date.",
        citations: [{ evidence_id: resolved.evidence.id, quote: "17 September 2026" }],
        proposal_revision: body.expected_revision, head_id: body.expected_head_id, source_fingerprint: body.expected_source_fingerprint });
    }
    if (path === FACT_PATH + "/counts") {
      const expired = listExpiry && Date.parse(listExpiry) <= Date.now();
      return json({ needs_review: 21, unresolved: 1, current: expired ? 0 : 1, history: 2, next_expiry: expired ? null : listExpiry });
    }
    if (path === FACT_PATH + "/memory" && listExpiry && url.searchParams.get("view") === "current") {
      const items = Date.parse(listExpiry) <= Date.now() ? [] : [{
        id: headId, record_type: "version", identity: resolved.identity, project_name: "Project A",
        version: { ...resolved.current, value_json: { date: "2026-09-17", effective_until: listExpiry } },
        title: "Expiring meeting", relationship: null, status: "CURRENT", created_at: stamp,
      }];
      return json({ items, total: items.length, limit: 20, offset: 0 });
    }
    if (path === FACT_PATH + "/memory") return json({ items: [{ id: resolvedId, record_type: "proposal", identity: resolved.identity,
      project_name: "Project A", proposal: resolved.proposal, version: null, title: url.searchParams.get("offset") === "20" ? "Next page UAT" : "First page UAT", value_date: "2026-09-18", relationship: "REVISION", status: "PENDING", created_at: stamp }], total: 21, limit: 20, offset: Number(url.searchParams.get("offset")) });
    if (path === `${FACT_PATH}/proposals/${candidateId}/resolve`) {
      candidate.active_resolution_id = resolvedId;
      return json(resolved);
    }
    if (path === `${FACT_PATH}/proposals/${resolvedId}/compare`) {
      resolved.proposal.expected_head_id = resolved.current?.id ?? null; resolved.proposal.revision++;
      resolved.proposal.comparison_ready = true; resolved.proposal.extraction_context.requires_revalidation = false;
      resolved.can_approve = true;
      return json(resolved);
    }
    if (path === `${FACT_PATH}/proposals/${resolvedId}/review`) {
      resolved.proposal.status = body.decision === "APPROVE" ? "APPROVED" : body.decision === "REJECT" ? "REJECTED" : "UNRESOLVED";
      resolved.can_approve = false;
      return json({ id: "review-id", decision: body.decision });
    }
    if (path === `${FACT_PATH}/proposals/${resolvedId}` && method === "PATCH") {
      if (staleEdit) return json({ detail: "This proposal was edited. Reload before reviewing." }, 409);
      resolved.proposal.revision++;
      resolved.proposal.value_json = Array.isArray(body.value_people) ? { people: body.value_people } : body.value_choice ? { choice: String(body.value_choice) } : body.value_status
        ? { status: body.value_status as ProjectStatusValue }
        : body.value_datetime ? { datetime: String(body.value_datetime), precision: "DATETIME" }
        : { date: String(body.value_date), precision: "DATE" };
      resolved.evidence.excerpt = String(body.excerpt);
      resolved.proposal.comparison_ready = false; resolved.can_approve = false;
      return json({ id: "edit-id", decision: "EDIT" });
    }
    if (path === `${FACT_PATH}/proposals/${resolvedId}` || path === `${FACT_PATH}/proposals/${candidateId}`) {
      return failReads ? json({ detail: "Unavailable" }, 503) : json(path.endsWith(candidateId) ? candidate : resolved);
    }
    if (path === `${FACT_PATH}/identities/${identityId}/history`) {
      const offset = Number(url.searchParams.get("offset"));
      const entry = version(headId, offset ? 1 : 6);
      if (resolved.identity.fact_type === "PROJECT_STATUS") entry.value_json = { status: offset ? "BLOCKED" : "COMPLETED" };
      if (resolved.identity.fact_type === "DECISION") entry.value_json = { choice: "use SQLite" };
      if (resolved.identity.fact_type === "RESPONSIBLE_PERSON") entry.value_json = { people: ["Bob Tan"] };
      if (resolved.current?.value_json?.datetime) entry.value_json = resolved.current.value_json;
      return json({ items: [entry], total: 6, limit: 5, offset });
    }
    if (path === `${FACT_PATH}/versions/${headId}`) return json({ version: version(), identity: resolved.identity, project_name: "Project A", evidence: [resolved.evidence], evidence_total: 6, reviews: [], reviews_total: 6 });
    if (path === `${FACT_PATH}/versions/${headId}/evidence`) {
      const offset = Number(url.searchParams.get("offset"));
      return json({ items: [{ ...resolved.evidence, excerpt: offset ? "Earlier retained evidence" : "First retained evidence" }], total: 6, limit: 5, offset });
    }
    if (path === `${FACT_PATH}/versions/${headId}/reviews`) {
      const offset = Number(url.searchParams.get("offset"));
      return json({ items: [{ id: "review", decision: "APPROVE", reviewer_name: "Ray", created_at: stamp, detail: { resolution_reason: offset ? "Earlier review decision" : "First review decision" }, redacted_at: null }], total: 6, limit: 5, offset });
    }
    throw new Error(`Unexpected request: ${method} ${path}`);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); clearApiCache(); });
function show(id = resolvedId) { return render(<MemoryRouter><FactReview id={id} /></MemoryRouter>); }

describe("independent fact identity and review", () => {
  it("ranks matches without selecting one and clears alias consent when the selection changes", async () => {
    candidate.proposal.extraction_context.subject = "User acceptance test review";
    suggestions = [{ ...resolved.identity, reason: "RELATED_WORDS", score: 0.8 }];
    const user = userEvent.setup(); show(candidateId);
    const option = await screen.findByRole("option", { name: "uat review · release 1 · Related wording" });
    const select = screen.getByLabelText("Meeting identity");
    const confirm = screen.getByRole("button", { name: "Confirm identity & compare" });
    expect(select).toHaveValue("");
    expect(confirm).toBeDisabled();
    expect(calls.some(row => row.path.endsWith(`identity-suggestions?project_id=${projectId}`))).toBe(true);
    await user.selectOptions(select, option);
    const checkbox = screen.getByRole("checkbox", { name: /Confirm .* as an alias/ });
    expect(checkbox).not.toBeChecked();
    await user.click(checkbox);
    await user.selectOptions(select, "new");
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    await user.selectOptions(select, option);
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    await user.click(screen.getByRole("checkbox"));
    await user.click(confirm);
    await screen.findByRole("button", { name: "Approve replacement" });
    expect(calls.find(row => row.path.endsWith("/resolve"))?.body).toMatchObject({ identity_id: identityId, confirm_alias: true });
    expect(calls.some(row => row.path.endsWith("/review"))).toBe(false);
  });

  it("shows the source of a reviewed alias and still requires choosing the identity", async () => {
    candidate.proposal.extraction_context.subject = "User acceptance test review";
    suggestions = [{ ...resolved.identity, reason: "REVIEWED_ALIAS", score: 0.99 }];
    const user = userEvent.setup(); show(candidateId);
    const option = await screen.findByRole("option", { name: /Previously approved alias/ });
    const select = screen.getByLabelText("Meeting identity");
    expect(select).toHaveValue("");
    await user.selectOptions(select, option);
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm identity & compare" }));
    await screen.findByRole("button", { name: "Approve replacement" });
    expect(calls.find(row => row.path.endsWith("/resolve"))?.body).not.toHaveProperty("confirm_alias");
  });

  it("requests advice for the displayed version on demand and keeps the rule-based decision", async () => {
    resolved.proposal.relationship = "CONFLICT"; resolved.needs_resolution_reason = true;
    const user = userEvent.setup(); show();
    const request = await screen.findByRole("button", { name: "Get comparison advice" });
    expect(calls.some(row => row.path.endsWith("/advice"))).toBe(false);
    const readsBefore = calls.filter(row => row.method === "GET").length;
    await user.click(request);
    const advice = screen.getByRole("region", { name: "Comparison advice" });
    expect(await within(advice).findByRole("heading", { name: "Simulated advice · Same value" })).toBeInTheDocument();
    expect(within(advice).getByText(/review rules classify this as conflict/)).toBeInTheDocument();
    expect(within(advice).getByText("17 September 2026")).toBeInTheDocument();
    expect(calls.find(row => row.path.endsWith("/advice"))?.body).toEqual({
      expected_revision: 2, expected_head_id: headId, expected_source_fingerprint: fingerprint,
    });
    expect(calls.filter(row => row.method === "GET")).toHaveLength(readsBefore);
    expect(calls.some(row => row.path.endsWith("/review"))).toBe(false);
    expect(screen.getByRole("button", { name: "Approve chosen replacement" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Edit date / evidence" }));
    expect(screen.queryByText("Simulated advice · Same value")).not.toBeInTheDocument();
  });

  it("keeps approval available after an advice failure and identifies an expired accepted version", async () => {
    resolved.current!.status = "EXPIRED";
    resolved.current!.value_json!.effective_until = "2026-10-01T00:00:00Z";
    resolved.proposal.value_json!.effective_from = "2026-11-01T00:00:00Z";
    adviceStatus = 503;
    const user = userEvent.setup(); show();
    expect(await screen.findByRole("heading", { name: "Expired accepted date" })).toBeInTheDocument();
    expect(screen.getByText("2026-10-01 00:00:00 UTC")).toBeInTheDocument();
    expect(screen.getByText("2026-11-01 00:00:00 UTC")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Get comparison advice" }));
    expect(await screen.findByText("Comparison advice is unavailable.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve replacement" })).toBeEnabled();
  });

  it("matches an assignment by scope and compares a group of named people", async () => {
    candidate.identity = { ...candidate.identity, fact_type: "RESPONSIBLE_PERSON", occurrence_key: "" };
    candidate.proposal.extraction_context.subject = "Release testing";
    candidate.proposal.value_json = { people: ["Alice Chen", "Carol Leong"] };
    candidate.evidence.excerpt = "Release testing is assigned to Alice Chen and Carol Leong.";
    resolved.identity = { ...resolved.identity, fact_type: "RESPONSIBLE_PERSON", canonical_key: "release testing", occurrence_key: "" };
    resolved.proposal.value_json = candidate.proposal.value_json;
    resolved.proposal.relationship = "CONFLICT";
    resolved.evidence.excerpt = candidate.evidence.excerpt;
    resolved.current = { ...version(), status: "CURRENT", value_json: { people: ["Bob Tan"] } };
    resolved.needs_resolution_reason = true;
    const user = userEvent.setup();
    show(candidateId);
    const identity = await screen.findByLabelText("Assignment identity");
    expect(calls.some(row => row.path.includes("/identities?") && row.path.includes("fact_type=RESPONSIBLE_PERSON"))).toBe(true);
    await user.selectOptions(identity, "new");
    expect(screen.queryByLabelText("Occurrence / release")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Assignment scope"), "Release testing");
    await user.click(screen.getByRole("button", { name: "Confirm identity & compare" }));
    expect(await screen.findByRole("heading", { name: "Current accepted assignees" })).toBeInTheDocument();
    expect(screen.getByText("Bob Tan")).toBeInTheDocument();
    expect(screen.getByText("Alice Chen, Carol Leong")).toBeInTheDocument();
    expect(calls.find(row => row.path.endsWith("/resolve"))?.body).toMatchObject({
      canonical_key: "Release testing", identity_id: null, occurrence_key: "",
    });
    expect(screen.getByRole("button", { name: "Approve chosen replacement" })).toBeDisabled();
    expect(screen.getByLabelText("Reason for choosing the proposed assignees")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View version history" }));
    expect(await screen.findByRole("button", { name: /Version 6 · Bob Tan/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Edit assignees / evidence" }));
    const people = screen.getByRole("textbox", { name: "Reviewed candidate assignees" });
    expect(people).toHaveValue("Alice Chen\nCarol Leong");
    fireEvent.change(people, { target: { value: "Alice Chen\nDave Lim" } });
    const evidence = "Release testing is assigned to Alice Chen and Dave Lim.";
    fireEvent.change(screen.getByLabelText("Reviewed evidence passage"), { target: { value: evidence } });
    await user.click(screen.getByRole("button", { name: "Save fact edit" }));
    expect(await screen.findByRole("button", { name: "Compare updated evidence" })).toBeInTheDocument();
    expect(calls.find(row => row.method === "PATCH")?.body).toEqual({
      expected_revision: 2, value_people: ["Alice Chen", "Dave Lim"], excerpt: evidence, request_key: expect.any(String),
    });
  });

  it("matches a decision topic and compares the choice before replacement", async () => {
    candidate.identity = { ...candidate.identity, fact_type: "DECISION", occurrence_key: "" };
    candidate.proposal.extraction_context.subject = "Database selection";
    candidate.proposal.value_json = { choice: "use PostgreSQL" };
    candidate.evidence.excerpt = "For database selection, we decided to use PostgreSQL.";
    resolved.identity = { ...resolved.identity, fact_type: "DECISION", canonical_key: "database selection", occurrence_key: "" };
    resolved.proposal.value_json = candidate.proposal.value_json;
    resolved.proposal.relationship = "CONFLICT";
    resolved.evidence.excerpt = candidate.evidence.excerpt;
    resolved.current = { ...version(), status: "CURRENT", value_json: { choice: "use SQLite" } };
    resolved.needs_resolution_reason = true;
    const user = userEvent.setup();
    show(candidateId);
    const identity = await screen.findByLabelText("Decision identity");
    expect(calls.some(row => row.path.includes("/identities?") && row.path.includes("fact_type=DECISION"))).toBe(true);
    await user.selectOptions(identity, "new");
    expect(screen.queryByLabelText("Occurrence / release")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Decision topic"), "Database selection");
    await user.click(screen.getByRole("button", { name: "Confirm identity & compare" }));
    expect(await screen.findByRole("heading", { name: "Current accepted choice" })).toBeInTheDocument();
    expect(screen.getByText("use SQLite")).toBeInTheDocument();
    expect(screen.getByText("use PostgreSQL")).toBeInTheDocument();
    expect(calls.find(row => row.path.endsWith("/resolve"))?.body).toMatchObject({
      canonical_key: "Database selection", identity_id: null, occurrence_key: "",
    });
    expect(screen.getByRole("button", { name: "Approve chosen replacement" })).toBeDisabled();
    expect(screen.getByLabelText("Reason for choosing the proposed choice")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View version history" }));
    expect(await screen.findByRole("button", { name: /Version 6 · use SQLite/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Edit choice / evidence" }));
    const choice = screen.getByRole("textbox", { name: "Reviewed candidate choice" });
    expect(choice.tagName).toBe("TEXTAREA");
    fireEvent.change(choice, { target: { value: "use PostgreSQL 18" } });
    const evidence = "For database selection, we decided to use PostgreSQL 18.";
    fireEvent.change(screen.getByLabelText("Reviewed evidence passage"), { target: { value: evidence } });
    await user.click(screen.getByRole("button", { name: "Save fact edit" }));
    expect(await screen.findByRole("button", { name: "Compare updated evidence" })).toBeInTheDocument();
    expect(calls.find(row => row.method === "PATCH")?.body).toEqual({
      expected_revision: 2, value_choice: "use PostgreSQL 18", excerpt: evidence, request_key: expect.any(String),
    });
  });

  it("matches a status by its own scope and displays the reviewed status and history", async () => {
    candidate.identity = { ...candidate.identity, fact_type: "PROJECT_STATUS", occurrence_key: "" };
    candidate.proposal.extraction_context.subject = "API integration";
    candidate.proposal.value_json = { status: "COMPLETED" };
    candidate.evidence.excerpt = "API integration is complete.";
    resolved.identity = { ...resolved.identity, fact_type: "PROJECT_STATUS", canonical_key: "api integration", occurrence_key: "" };
    resolved.evidence.excerpt = candidate.evidence.excerpt;
    resolved.proposal.value_json = candidate.proposal.value_json;
    resolved.proposal.relationship = "CONFLICT";
    resolved.current = { ...version(), status: "CURRENT", value_json: { status: "BLOCKED" } };
    const user = userEvent.setup(); show(candidateId);
    const choose = await screen.findByLabelText("Status identity");
    expect(calls.some(row => row.path.includes("/identities?") && row.path.includes("fact_type=PROJECT_STATUS"))).toBe(true);
    await user.selectOptions(choose, "new");
    expect(screen.queryByLabelText("Occurrence / release")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Status scope"), "API integration");
    await user.click(screen.getByRole("button", { name: "Confirm identity & compare" }));
    expect(await screen.findByRole("heading", { name: "Current accepted status" })).toBeInTheDocument();
    expect(screen.getByText("Blocked")).toBeInTheDocument();
    expect(screen.getByText("Completed")).toBeInTheDocument();
    expect(calls.find(row => row.path.endsWith("/resolve"))?.body).toMatchObject({
      canonical_key: "API integration", identity_id: null, occurrence_key: "",
    });
    await user.click(screen.getByRole("button", { name: "View version history" }));
    expect(await screen.findByRole("button", { name: /Version 6 · Completed/ })).toBeInTheDocument();
  });

  it("requires an explicit meeting choice and binds resolution to the original revision and source", async () => {
    const user = userEvent.setup(); show(candidateId);
    const choose = await screen.findByLabelText("Meeting identity");
    expect(screen.getByRole("button", { name: "Confirm identity & compare" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
    await user.selectOptions(choose, identityId);
    await user.click(screen.getByRole("button", { name: "Confirm identity & compare" }));
    await screen.findByRole("button", { name: "Approve replacement" });
    expect(calls.some(row => row.path.includes("/identities?") && row.path.includes("fact_type=MEETING_TIME"))).toBe(true);
    const request = calls.find(row => row.method === "POST")!;
    expect(request.path).toBe(`${FACT_PATH}/proposals/${candidateId}/resolve`);
    expect(request.body).toMatchObject({ expected_revision: 1, expected_source_fingerprint: fingerprint, project_id: projectId, identity_id: identityId, canonical_key: null });
    expect(calls.filter(row => row.path.endsWith("/review"))).toHaveLength(0);
  });

  it("compares a deadline within its own fact type without asking for a meeting occurrence", async () => {
    candidate.identity = { ...candidate.identity, fact_type: "DEADLINE", occurrence_key: "" };
    candidate.proposal.extraction_context.subject = "API handoff";
    candidate.evidence.excerpt = "The deadline for API handoff is 18 September 2026.";
    resolved.identity = { ...resolved.identity, fact_type: "DEADLINE", canonical_key: "api handoff", occurrence_key: "" };
    resolved.evidence.excerpt = candidate.evidence.excerpt;
    resolved.proposal.relationship = "NEW"; resolved.current = null; resolved.proposal.expected_head_id = null;
    const user = userEvent.setup(); show(candidateId);
    const choose = await screen.findByLabelText("Deadline identity");
    expect(calls.some(row => row.path.includes("/identities?") && row.path.includes("fact_type=DEADLINE"))).toBe(true);
    await user.selectOptions(choose, "new");
    expect(screen.queryByLabelText("Occurrence / release")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm identity & compare" })).toBeDisabled();
    await user.type(screen.getByLabelText("Deadline subject"), "API handoff");
    await user.click(screen.getByRole("button", { name: "Confirm identity & compare" }));
    expect(await screen.findByRole("button", { name: "Approve new fact" })).toBeEnabled();
    expect(screen.getByRole("heading", { name: "Proposed deadline" })).toBeInTheDocument();
    expect(calls.find(row => row.path.endsWith("/resolve"))?.body).toMatchObject({
      canonical_key: "API handoff", identity_id: null, occurrence_key: "",
    });
    expect(calls.some(row => row.path.endsWith("/review"))).toBe(false);
  });

  it("compares and edits a scheduled time and preserves the exact timestamp in history", async () => {
    resolved.proposal.value_json = { datetime: "2026-09-18T06:30:00Z", precision: "DATETIME" };
    resolved.current!.value_json = { datetime: "2026-09-17T06:30:00Z", precision: "DATETIME" };
    const user = userEvent.setup(); show();
    expect(await screen.findByRole("heading", { name: "Current accepted time" })).toBeInTheDocument();
    expect(screen.getByText("2026-09-17 06:30:00 UTC")).toBeInTheDocument();
    expect(screen.getByText("2026-09-18 06:30:00 UTC")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View version history" }));
    expect(await screen.findByRole("button", { name: /Version 6 · 2026-09-17 06:30:00 UTC/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Edit time / evidence" }));
    const timestamp = screen.getByRole("textbox", { name: "Reviewed candidate time" });
    const save = screen.getByRole("button", { name: "Save fact edit" });
    fireEvent.change(timestamp, { target: { value: "2026-09-18T07:30:00-00:00" } });
    expect(save).toBeDisabled();
    fireEvent.change(timestamp, { target: { value: "2026-09-18T07:30:00Z" } });
    const excerpt = "UAT review was rescheduled to 2026-09-18T07:30:00Z.";
    fireEvent.change(screen.getByLabelText("Reviewed evidence passage"), { target: { value: excerpt } });
    await user.click(save);
    expect(await screen.findByRole("button", { name: "Compare updated evidence" })).toBeEnabled();
    expect(calls.find(row => row.method === "PATCH")?.body).toEqual({
      expected_revision: 2, value_datetime: "2026-09-18T07:30:00Z", excerpt, request_key: expect.any(String),
    });
  });

  it("requires a reason before accepting a conflicting date and records the displayed head", async () => {
    resolved.proposal.relationship = "CONFLICT"; resolved.needs_resolution_reason = true;
    const user = userEvent.setup(); show();
    const approve = await screen.findByRole("button", { name: "Approve chosen replacement" });
    expect(approve).toBeDisabled();
    await user.type(screen.getByLabelText("Reason for choosing the proposed date"), "Confirmed with the meeting owner.");
    await user.click(approve);
    await screen.findByText("Fact approved. Version history is preserved.");
    expect(calls.find(row => row.path.endsWith("/review"))?.body).toMatchObject({ decision: "APPROVE", expected_revision: 2, expected_head_id: headId, expected_source_fingerprint: fingerprint, resolution_reason: "Confirmed with the meeting owner." });
    expect(calls.some(row => /calendar|gmail|approve$/.test(row.path))).toBe(false);
  });

  it("preserves edited date and evidence after stale refusal and reload, then requires comparison", async () => {
    const user = userEvent.setup(); staleEdit = true; show();
    await user.click(await screen.findByRole("button", { name: "Edit date / evidence" }));
    fireEvent.change(screen.getByLabelText("Reviewed candidate date"), { target: { value: "2026-09-20" } });
    fireEvent.change(screen.getByLabelText("Reviewed evidence passage"), { target: { value: "UAT review is on 20 September 2026." } });
    await user.click(screen.getByRole("button", { name: "Save fact edit" }));
    await screen.findByText("This proposal was edited. Reload before reviewing.");
    resolved.proposal.revision = 3;
    await user.click(screen.getByRole("button", { name: "Reload latest review" }));
    await screen.findByText(/Your unsaved edits and reason were kept/);
    expect(screen.getByLabelText("Reviewed candidate date")).toHaveValue("2026-09-20");
    expect(screen.getByLabelText("Reviewed evidence passage")).toHaveValue("UAT review is on 20 September 2026.");
    expect(screen.getByRole("button", { name: "Change meeting / project" })).toBeDisabled();
    staleEdit = false;
    await user.click(screen.getByRole("button", { name: "Save fact edit" }));
    expect(await screen.findByRole("button", { name: "Compare updated evidence" })).toBeEnabled();
    expect(calls.filter(row => row.method === "PATCH").at(-1)?.body.expected_revision).toBe(3);
    expect(screen.queryByRole("button", { name: "Approve replacement" })).not.toBeInTheDocument();
  });

  it("offers a new comparison when the accepted head changed or peers changed", async () => {
    const user = userEvent.setup();
    resolved.current = version("66666666-6666-4666-8666-666666666666", 2); resolved.can_approve = false;
    show();
    await user.click(await screen.findByRole("button", { name: "Compare updated evidence" }));
    expect(await screen.findByRole("button", { name: "Approve replacement" })).toBeEnabled();
    expect(calls.find(row => row.path.endsWith("/compare"))?.body.expected_head_id).toBe(resolved.current.id);
    expect(screen.getByRole("button", { name: "Compare again" })).toBeEnabled();
  });

  it("does not discard open edits when an automatic read fails", async () => {
    const user = userEvent.setup(); show();
    await user.click(await screen.findByRole("button", { name: "Edit date / evidence" }));
    fireEvent.change(screen.getByLabelText("Reviewed evidence passage"), { target: { value: "Preserve this unsaved evidence." } });
    failReads = true;
    await act(async () => { invalidateApiCache([FACT_PATH]); });
    await screen.findByText(/Your open edits are preserved/);
    expect(screen.getByLabelText("Reviewed evidence passage")).toHaveValue("Preserve this unsaved evidence.");
  });

  it("shows a route back to the original when an identity match was invalidated", async () => {
    resolved.lineage!.active = false;
    const user = userEvent.setup(); show();
    expect(await screen.findByRole("button", { name: "Open original candidate" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open original candidate" }));
    await screen.findByLabelText("Meeting identity");
  });
});

describe("version history and saved fact browsing", () => {
  it("refreshes the visible Current page and count when a version expires", async () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-09-01T00:00:00Z"));
      listExpiry = "2026-09-01T00:00:05Z";
      await act(async () => { render(<MemoryRouter initialEntries={["/workspace/knowledge?memory=current"]}><FactWorkspace /></MemoryRouter>); });
      expect(screen.getByText("Expiring meeting")).toBeInTheDocument();
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(screen.queryByText("Expiring meeting")).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Current\s*0/ })).toBeInTheDocument();
      expect(calls.filter(row => row.path.includes("/memory?"))).toHaveLength(2);
      expect(calls.every(row => row.method === "GET")).toBe(true);
    } finally { vi.useRealTimers(); }
  });

  it("refreshes expired review evidence on resume and preserves the unsaved passage", async () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-09-01T00:00:00Z"));
      resolved.current!.value_json!.effective_until = "2026-09-01T00:00:05Z";
      await act(async () => { show(); });
      fireEvent.click(screen.getByRole("button", { name: "Edit date / evidence" }));
      fireEvent.change(screen.getByLabelText("Reviewed evidence passage"), { target: { value: "My unsaved edit" } });
      // Advancing wall time without running timers models a sleeping tab.
      vi.setSystemTime(new Date("2026-09-01T00:10:00Z"));
      resolved.current!.status = "EXPIRED";
      await act(async () => { window.dispatchEvent(new Event("pageshow")); });
      expect(screen.getByRole("heading", { name: "Expired accepted date" })).toBeInTheDocument();
      expect(screen.getByLabelText("Reviewed evidence passage")).toHaveValue("My unsaved edit");
      expect(calls.filter(row => row.path === `${FACT_PATH}/proposals/${resolvedId}`)).toHaveLength(2);
      expect(calls.every(row => row.method === "GET")).toBe(true);
    } finally { vi.useRealTimers(); }
  });

  it("requires a fresh comparison when a pending proposal reaches its effective start", async () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-09-01T00:00:00Z"));
      resolved.proposal.value_json!.effective_from = "2026-09-01T00:00:05Z";
      resolved.proposal.comparison_json.reason_codes = ["NOT_YET_EFFECTIVE"];
      resolved.can_approve = false;
      await act(async () => { show(); });
      expect(screen.getByRole("button", { name: "Compare again" })).toBeEnabled();
      resolved.proposal.comparison_ready = false;
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(screen.getByRole("button", { name: "Compare updated evidence" })).toBeEnabled();
      expect(screen.queryByRole("button", { name: "Approve replacement" })).not.toBeInTheDocument();
      expect(calls.every(row => row.method === "GET")).toBe(true);
    } finally { vi.useRealTimers(); }
  });

  it("keeps the reviewed head and typed reason when the expiry read finds a competing approval", async () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-09-01T00:00:00Z"));
      resolved.proposal.relationship = "CONFLICT";
      resolved.needs_resolution_reason = true;
      resolved.current!.value_json!.effective_until = "2026-09-01T00:00:05Z";
      await act(async () => { show(); });
      const reason = screen.getByLabelText("Reason for choosing the proposed date");
      fireEvent.change(reason, { target: { value: "Confirmed by the meeting owner." } });
      resolved.current = version("66666666-6666-4666-8666-666666666666", 2);
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(screen.getByText(/Version 1 ·/)).toBeInTheDocument();
      expect(reason).toHaveValue("Confirmed by the meeting owner.");
      expect(screen.getByRole("button", { name: "Approve chosen replacement" })).toBeDisabled();
      expect(screen.queryByRole("button", { name: "Get comparison advice" })).not.toBeInTheDocument();
      await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Reload latest review" })); });
      expect(screen.getByText(/Version 2 ·/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Compare updated evidence" })).toBeEnabled();
      await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Compare updated evidence" })); });
      expect(screen.getByLabelText("Reason for choosing the proposed date")).toHaveValue("Confirmed by the meeting owner.");
      expect(calls.filter(row => row.method !== "GET").map(row => row.path)).toEqual([`${FACT_PATH}/proposals/${resolvedId}/compare`]);
    } finally { vi.useRealTimers(); }
  });

  it("loads version history one page at a time", async () => {
    const user = userEvent.setup(); render(<MemoryRouter><FactHistory identityId={identityId} /></MemoryRouter>);
    expect(calls).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "View version history" }));
    await screen.findByText("Version 6 · 2026-09-17");
    expect(calls.some(row => row.path.includes("offset=5"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Version 1 · 2026-09-17")).toBeInTheDocument();
    expect(calls.some(row => row.path.includes("offset=5"))).toBe(true);
  });

  it("shows only the PDF pages intersecting the stored evidence passage", () => {
    const chunks = [
      { page_number: 2, start: 0, end: 12 },
      { page_number: 3, start: 12, end: 17 },
      { page_number: 3, start: 19, end: 22 },
      { page_number: 4, start: 22, end: 34 },
      { page_number: 5, start: 38, end: 48 },
      { page_number: null, start: 12, end: 26 },
    ];
    const evidence = { ...resolved.evidence, source: { ...resolved.evidence.source, source_kind: "file" as const } };
    const card = (locator: Record<string, unknown>) =>
      <MemoryRouter><FactEvidenceCard evidence={{ ...evidence, locator_json: locator }} /></MemoryRouter>;
    const { rerender } = render(card({ start: 12, end: 22, chunks }));
    expect(screen.getByText(/^PDF pages?/)).toHaveTextContent(/^PDF page 3$/);
    rerender(card({ start: 12, end: 25, chunks }));
    expect(screen.getByText(/^PDF pages?/)).toHaveTextContent(/^PDF pages 3, 4$/);
    rerender(card({ start: 12, end: 25, chunks: [{ start: 0, end: 48 }] }));
    expect(screen.queryByText(/^PDF pages?/)).not.toBeInTheDocument();
  });

  it("paginates evidence and reviewer decisions independently", async () => {
    const user = userEvent.setup(); render(<MemoryRouter><FactVersionPanel id={headId} compact /></MemoryRouter>);
    await screen.findByText("First retained evidence"); await screen.findByText("First review decision");
    expect(screen.getAllByText(/Ray/).length).toBeGreaterThan(0);
    const evidence = screen.getByRole("region", { name: "Version evidence" });
    const reviews = screen.getByRole("region", { name: "Version reviews" });
    await user.click(within(evidence).getByRole("button", { name: "Next" }));
    await screen.findByText("Earlier retained evidence");
    expect(screen.getByText("First review decision")).toBeInTheDocument();
    await user.click(within(reviews).getByRole("button", { name: "Next" }));
    await screen.findByText("Earlier review decision");
  });

  it("keeps list reads on demand and preserves an unchanged cached first page", async () => {
    const user = userEvent.setup(); render(<MemoryRouter initialEntries={["/workspace/knowledge?memory=needs_review"]}><FactWorkspace /></MemoryRouter>);
    await screen.findByText("First page UAT");
    expect(calls.some(row => row.path.includes("offset=20"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Next page UAT");
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByText("First page UAT");
    expect(calls.filter(row => row.path.includes("/memory?") && row.path.includes("offset=0"))).toHaveLength(1);
    expect(calls.every(row => row.method === "GET")).toBe(true);
  });
});

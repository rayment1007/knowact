import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import WorkspaceActivityPage from "@/pages/WorkspaceActivityPage";
import { clearApiCache } from "@/api/cache";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); clearApiCache(); });

it("opens the reviewed operation on demand and links its accepted fact", async () => {
  const calls: string[] = [];
  const receiptPath = "/workspace/activity/operations/op-one";
  const factPath = "/workspace/knowledge?memory=history&fact=version:version-one";
  const stamp = "2026-11-30T00:00:00Z";
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input); calls.push(path);
    const body = path.endsWith(receiptPath)
      ? { status: "SUCCEEDED", actor: "Workspace owner", approved_at: stamp, completed_at: stamp,
          request_key: "request", provider_ref: "external", removed: false, fields: { Recipients: ["example@test.invalid"], Body: "Exact body" },
          links: [{ label: "Accepted fact version", path: factPath }] }
      : { has_more: false, items: [{ id: "result:op-one", label: "Gmail send", title: "Succeeded", path: null,
          operation_id: "op-one", created_at: stamp, links: [] }] };
    return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
  }));
  render(<MemoryRouter><WorkspaceActivityPage /></MemoryRouter>);
  const button = await screen.findByRole("button", { name: "Inspect operation" });
  expect(calls.some(path => path.endsWith(receiptPath))).toBe(false);
  await userEvent.click(button);
  expect(await screen.findByText("Exact body")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Accepted fact version" })).toHaveAttribute("href", factPath);
  await userEvent.click(screen.getByRole("button", { name: "Hide operation record" }));
  expect(screen.queryByText("Exact body")).not.toBeInTheDocument();
});

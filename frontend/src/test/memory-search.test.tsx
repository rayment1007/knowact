import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearApiCache } from "@/api/cache";
import type { WorkspaceSearch as SearchResponse } from "@/api/workspace";
import WorkspaceSearch from "@/components/WorkspaceSearch";
import SearchPage from "@/pages/SearchPage";

let response: SearchResponse;
const oldPath = "/workspace/knowledge?memory=history&fact=version:11111111-1111-4111-8111-111111111111";
const currentPath = "/workspace/knowledge?memory=current&fact=version:22222222-2222-4222-8222-222222222222";
beforeEach(() => {
  clearApiCache();
  response = { total: 3, has_more: false, fact_memory_enabled: true, items: [
    { id: "11111111-1111-4111-8111-111111111111", kind: "fact", title: "UAT review", status: "SUPERSEDED",
      project_name: "Project A", excerpt: "2026-09-17 · UAT review is on 17 September 2026.",
      updated_at: "2026-09-01T00:00:00Z", source_available: false, path: oldPath },
    { id: "22222222-2222-4222-8222-222222222222", kind: "fact", title: "Current UAT review", status: "CURRENT",
      project_name: "Project A", excerpt: "2026-09-18 · UAT review is now on 18 September 2026.",
      updated_at: "2026-09-02T00:00:00Z", source_available: true, path: currentPath },
    { id: "raw", kind: "email", title: "New UAT email", status: "Original email", excerpt: "UAT was moved.", updated_at: "2026-09-02T00:00:00Z", path: "/emails/raw" },
  ] };
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(response), {
    status: 200, headers: { "Content-Type": "application/json" },
  })));
});
afterEach(() => { cleanup(); clearApiCache(); vi.unstubAllGlobals(); });

describe("state-aware project fact search", () => {
  it("labels history and retained evidence while preserving raw-source links", async () => {
    render(<MemoryRouter initialEntries={["/search?q=UAT"]}><SearchPage /></MemoryRouter>);
    expect(await screen.findByText("SUPERSEDED")).toBeInTheDocument();
    expect(screen.getByText("CURRENT")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Project facts" })).toBeInTheDocument();
    expect(screen.getAllByText("· Project A")).toHaveLength(2);
    expect(screen.getByText("Original source unavailable · retained evidence")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /SUPERSEDED/ })).toHaveAttribute("href", oldPath);
    expect(screen.getByRole("link", { name: /CURRENT/ })).toHaveAttribute("href", currentPath);
    expect(screen.getByRole("link", { name: /New UAT email/ })).toHaveAttribute("href", "/emails/raw");
  });

  it("labels the same superseded status in autocomplete before a user opens it", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><WorkspaceSearch /></MemoryRouter>);
    await user.type(screen.getByRole("searchbox"), "UAT");
    expect(await screen.findByText("Project fact · SUPERSEDED")).toBeInTheDocument();
    expect(screen.getByText("Project fact · CURRENT")).toBeInTheDocument();
    expect(screen.getAllByText("Project A")).toHaveLength(2);
    expect(screen.getByRole("link", { name: /SUPERSEDED/ })).toHaveAttribute("href", oldPath);
    expect(screen.getByRole("link", { name: /CURRENT/ })).toHaveAttribute("href", currentPath);
  });

  it("hides the development-only fact category when the feature is disabled", async () => {
    response = { total: 1, has_more: false, fact_memory_enabled: false, items: response.items.filter(item => item.kind === "email") };
    render(<MemoryRouter initialEntries={["/search?q=UAT"]}><SearchPage /></MemoryRouter>);
    await screen.findByText("New UAT email");
    expect(screen.queryByRole("button", { name: "Project facts" })).not.toBeInTheDocument();
  });
});

it("only requests related results explicitly and refreshes one batch per click", async () => {
  const user = userEvent.setup();
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    calls.push(input);
    const result = input.includes("/search/related") ? [response.items[2]] :
      input.includes("/search-index/refresh") ? { indexed: 32, has_more: true } : response;
    return new Response(JSON.stringify(result), { headers: { "Content-Type": "application/json" } });
  }));
  render(<MemoryRouter initialEntries={["/search?q=UAT"]}><SearchPage /></MemoryRouter>);
  await user.click(await screen.findByText("Search by meaning"));
  expect(calls.some(path => path.includes("/search/related"))).toBe(false);
  await user.click(screen.getByRole("button", { name: "Find related results" }));
  expect(await screen.findByRole("list", { name: "Related results" })).toBeInTheDocument();
  expect(calls.filter(path => path.includes("/search-index/refresh"))).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Refresh search index" }));
  await screen.findByText(/Indexed 32 passages/);
  expect(calls.filter(path => path.includes("/search-index/refresh"))).toHaveLength(1);
});

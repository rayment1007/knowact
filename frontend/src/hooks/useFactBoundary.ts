import { useEffect, useRef } from "react";
import type { FactProposal, FactVersion } from "@/api/factMemory";

export function boundaryTime(stamp?: string | null) {
  const time = stamp ? Date.parse(stamp) : NaN;
  return Number.isFinite(time) ? time : Infinity;
}

export function versionExpiry(version?: FactVersion | null) {
  return version?.status === "CURRENT" ? boundaryTime(version.value_json?.effective_until) : Infinity;
}

export function proposalBoundary(proposal?: FactProposal) {
  if (!proposal?.comparison_ready || !["PENDING", "UNRESOLVED"].includes(proposal.status)) return Infinity;
  const reasons = proposal.comparison_json?.reason_codes ?? [];
  if (reasons.includes("EFFECTIVE_PERIOD_EXPIRED")) return Infinity;
  return boundaryTime(reasons.includes("NOT_YET_EFFECTIVE") ? proposal.value_json?.effective_from : proposal.value_json?.effective_until);
}

/** The browser clock triggers a read. The server decides which facts still apply. */
export function useFactBoundary(boundary: number, refresh: () => void) {
  const callback = useRef(refresh);
  callback.current = refresh;
  useEffect(() => {
    if (!Number.isFinite(boundary)) return;
    let timer: ReturnType<typeof setTimeout>;
    let lastRead = -Infinity;
    function check() {
      clearTimeout(timer);
      const now = Date.now();
      if (now >= boundary && now - lastRead >= 1000) {
        lastRead = now;
        callback.current();
      }
      // A suspended tab may miss the timer. A clock ahead of the server may
      // need a second read. Do not poll ordinary facts or exceed browser timer limits.
      const wait = now < boundary ? boundary - now : 60_000;
      timer = setTimeout(check, Math.min(wait, 2_147_483_647));
    }
    function resume() { if (document.visibilityState !== "hidden") check(); }
    check();
    document.addEventListener("visibilitychange", resume);
    window.addEventListener("focus", resume);
    window.addEventListener("pageshow", resume);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
      window.removeEventListener("focus", resume);
      window.removeEventListener("pageshow", resume);
    };
  }, [boundary]);
}

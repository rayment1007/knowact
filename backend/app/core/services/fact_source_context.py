"""Local plain-text quotation boundaries, shared by extraction and review.

This is a conservative structural check, not authorship or semantic inference.
Explicit quote prefixes apply only to their lines. Unprefixed reply/forward
headers have no reliable end marker in this adapter, so their remaining block
stays non-direct. Model-declared uncertainty must be preserved by callers.
"""
from __future__ import annotations

from bisect import bisect_right
import re


_NONSPACE = re.compile(r"\S")
_REPLY_HEADER = re.compile(r"^on .+\bwrote:$")


def _header_context(body: str) -> str | None:
    # Normalize whitespace once rather than using overlapping optional regex
    # runs, which can backtrack excessively on a long malformed header.
    heading = " ".join(body.split()).casefold()
    if _REPLY_HEADER.fullmatch(heading):
        return "QUOTED"
    if heading.startswith("--"):
        heading = heading.lstrip("-").lstrip()
    if heading.endswith("--"):
        heading = heading.rstrip("-").rstrip()
    heading = heading.removesuffix(":").rstrip()
    if heading in {"forwarded message", "original message", "begin forwarded message"}:
        return "FORWARDED"
    return None


def evidence_source_context(text: str, excerpt: str) -> str:
    """Return DIRECT, QUOTED, FORWARDED or UNCLEAR for exact evidence.

    Check every exact location: the provider supplies text, not an authoritative
    source offset. Repeated evidence with differing contexts, or evidence that
    spans direct and quoted lines, is ambiguous and cannot be promoted.
    """
    first = text.find(excerpt) if excerpt and excerpt.strip() else -1
    if first < 0:
        return "UNCLEAR"

    starts, regions = [], []
    offset, block = 0, "DIRECT"
    for line in text.splitlines(keepends=True):
        # splitlines also recognizes Unicode line separators; strip their
        # terminators while preserving all original offsets in the regions.
        body = line.rstrip()
        quoted = body.lstrip().startswith(">")
        # A header inside a prefixed quote belongs to that line, not to the
        # surrounding new message. A bare header conservatively starts a block.
        if not quoted:
            header_context = _header_context(body)
            if header_context == "FORWARDED":
                block = "FORWARDED"
            elif header_context == "QUOTED" and block == "DIRECT":
                block = "QUOTED"
        context = block if block != "DIRECT" else "QUOTED" if quoted else "DIRECT"
        starts.append(offset)
        regions.append((offset, offset + len(line), context))
        offset += len(line)

    contexts = set()
    position = first
    while position >= 0:
        end = position + len(excerpt)
        index = max(0, bisect_right(starts, position) - 1)
        while index < len(regions) and regions[index][0] < end:
            left, right, context = regions[index]
            if _NONSPACE.search(text, max(left, position), min(right, end)):
                contexts.add(context)
                if len(contexts) > 1:
                    return "UNCLEAR"
            index += 1
        position = text.find(excerpt, position + 1)
    return next(iter(contexts)) if contexts else "UNCLEAR"

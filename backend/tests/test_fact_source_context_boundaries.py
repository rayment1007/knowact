"""Structural source provenance checks; no model/API calls or author inference."""
import pytest

from app.core.services.fact_source_context import evidence_source_context


ASSERTION = "The UAT review is on 18 September 2026."


@pytest.mark.parametrize("source,excerpt,expected", [
    (ASSERTION, ASSERTION, "DIRECT"),
    ("> " + ASSERTION, ASSERTION, "QUOTED"),
    ("\t >> " + ASSERTION, "18 September 2026", "QUOTED"),
    ("\u00a0> " + ASSERTION, ASSERTION, "QUOTED"),
    ("\u2003>> " + ASSERTION, ASSERTION, "QUOTED"),
    ("> Previous note.\n" + ASSERTION, ASSERTION, "DIRECT"),
    (ASSERTION + "\n> Previous note.", ASSERTION, "DIRECT"),
    ("> Previous note.\r\n\r\n" + ASSERTION, ASSERTION, "DIRECT"),
    ("> On Monday, Coordinator wrote:\n" + ASSERTION, ASSERTION, "DIRECT"),
    ("The original message is archived.\n" + ASSERTION, ASSERTION, "DIRECT"),
    ("Please check the forwarded message.\n" + ASSERTION, ASSERTION, "DIRECT"),
    ("On Monday, Coordinator wrote:\n" + ASSERTION, ASSERTION, "QUOTED"),
    ("on Monday, Coordinator WROTE:\r\n" + ASSERTION, ASSERTION, "QUOTED"),
    ("\u00a0On\u00a0Monday, Coordinator wrote:\n" + ASSERTION, ASSERTION, "QUOTED"),
    ("Begin forwarded message:\u2028" + ASSERTION, ASSERTION, "FORWARDED"),
    ("Original message:\x85" + ASSERTION, ASSERTION, "FORWARDED"),
    ("> Previous note.\u2028" + ASSERTION, ASSERTION, "DIRECT"),
    ("On " + "long sender name " * 40 + "wrote:\n" + ASSERTION, ASSERTION, "QUOTED"),
    ("> Old note.\n" + ASSERTION, "> Old note.\n" + ASSERTION, "UNCLEAR"),
    (ASSERTION + "\n> " + ASSERTION, ASSERTION, "UNCLEAR"),
    ("> " + ASSERTION + "\n" + ASSERTION, ASSERTION, "UNCLEAR"),
    (ASSERTION + "\n" + ASSERTION, ASSERTION, "DIRECT"),
    ("> " + ASSERTION + "\n> " + ASSERTION, ASSERTION, "QUOTED"),
    (ASSERTION, "Missing passage", "UNCLEAR"),
    (ASSERTION, "", "UNCLEAR"),
    ("   \n", " ", "UNCLEAR"),
])
def test_exact_evidence_retains_its_source_context(source, excerpt, expected):
    assert evidence_source_context(source, excerpt) == expected


@pytest.mark.parametrize("header", [
    "---------- Forwarded message ---------",
    "-----Original Message-----",
    "Begin forwarded message:",
    "FORWARDED MESSAGE:",
    "\tOriginal message",
    "\u00a0Forwarded\u00a0message:",
])
def test_forwarded_header_protects_remainder_even_when_quote_is_trimmed(header):
    source = header + "\nFrom: coordinator@example.test\n\n" + ASSERTION
    assert evidence_source_context(source, "18 September 2026") == "FORWARDED"


def test_multiline_quote_and_blank_lines_remain_quoted():
    source = "> The UAT review\n> is on 18 September 2026.\n\n> Confirmed."
    assert evidence_source_context(source, source) == "QUOTED"


def test_long_near_header_does_not_need_regex_backtracking():
    source = "Forwarded message" + " " * 20000 + "x\n" + ASSERTION
    assert evidence_source_context(source, ASSERTION) == "DIRECT"

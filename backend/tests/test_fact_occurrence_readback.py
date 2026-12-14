"""Previously saved AI occurrence text remains historical, not a new identity default."""
from uuid import UUID

from app.core.fact_extraction_models import FactExtractionRun
from app.core.fact_models import FactProposal
from tests.test_fact_extraction_workflow import workflow


def test_old_occurrence_hints_are_hidden_without_rewriting_the_saved_run(workflow):
    w = workflow
    source = w.source("The release 2 UAT review is on 18 September 2026.")
    draft = w.request("source", source.id).json()
    candidate = draft["fact_extraction"]["candidates"][0]
    assert candidate["occurrence"].casefold() == "release 2"
    run = w.db.get(FactExtractionRun, UUID(draft["fact_extraction"]["id"]))
    proposal = w.db.get(FactProposal, UUID(candidate["proposal_id"]))

    def read_views():
        summary_view = w.client.get(f"/api/workspace/proposals/{draft['id']}").json()
        detail = w.client.get(f"/api/dev/fact-memory/proposals/{proposal.id}").json()
        return (summary_view["fact_extraction"]["candidates"][0]["occurrence"],
                detail["proposal"]["extraction_context"]["occurrence"])

    assert read_views() == (candidate["occurrence"], candidate["occurrence"])
    legacy_item = {**run.output_json["candidates"][0], "occurrence": "rescheduled"}
    legacy_item.pop("occurrence_grounded", None)
    run.output_json = {**run.output_json, "candidates": [legacy_item]}
    legacy_context = {**proposal.extraction_context, "occurrence": "rescheduled"}
    legacy_context.pop("occurrence_grounded", None)
    proposal.extraction_context = legacy_context
    w.db.flush()
    assert read_views() == (None, None)
    w.db.refresh(run)
    w.db.refresh(proposal)
    assert run.output_json["candidates"][0]["occurrence"] == "rescheduled"
    assert proposal.extraction_context["occurrence"] == "rescheduled"


def test_editing_evidence_removes_the_previous_occurrence_prefill(workflow):
    w = workflow
    source = w.source("The release 2 UAT review is on 18 September 2026.")
    draft = w.request("source", source.id).json()
    candidate = draft["fact_extraction"]["candidates"][0]
    assert candidate["occurrence"].casefold() == "release 2"
    response = w.client.patch(f"/api/dev/fact-memory/proposals/{candidate['proposal_id']}", json={
        "expected_revision": candidate["proposal_revision"], "value_date": "2026-09-18",
        "excerpt": "UAT review is on 18 September 2026.", "request_key": "edit-source-passage",
    })
    assert response.status_code == 200, response.text
    current = w.client.get(f"/api/workspace/proposals/{draft['id']}").json()
    detail = w.client.get(f"/api/dev/fact-memory/proposals/{candidate['proposal_id']}").json()
    assert current["fact_extraction"]["candidates"][0]["occurrence"] is None
    assert detail["proposal"]["extraction_context"]["occurrence"] is None

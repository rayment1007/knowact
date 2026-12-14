"""Controlled, read-only Phase 7 identity suggestions against a synthetic directory."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from run_rules_v1 import digest, runtime

HERE = Path(__file__).resolve().parent


def write_json(path, data):
    path.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())


def register(db, obj):
    db.add(obj)
    db.flush()
    return obj


def build_directory(db, user, rows):
    from app.core.fact_models import FactEvidence, FactIdentity, FactProposal, FactSourceSnapshot
    from app.core.models import BusinessEntity

    scope = dict(organization_id=user.organization_id, workspace_owner_id=user.id)
    snapshot = register(db, FactSourceSnapshot(**scope, source_kind="source", source_id=uuid4(),
                        origin_key="a"*64, source_fingerprint="b"*64))
    evidence = register(db, FactEvidence(**scope, snapshot_id=snapshot.id, excerpt="Fixture directory entry",
                                         excerpt_hash=hashlib.sha256(b"Fixture directory entry").hexdigest()))
    projects, identities = {}, {}

    def project(name):
        if name not in projects:
            projects[name] = register(db, BusinessEntity(**scope, name=name, entity_type="PROJECT"))
        return projects[name]

    def entry(key):
        if key not in identities:
            project_name, fact_type, name, occurrence = key
            identity = register(db, FactIdentity(**scope, project_id=project(project_name).id,
                                fact_type=fact_type, canonical_key=name, occurrence_key=occurrence))
            identities[key] = identity
            register(db, FactProposal(**scope, identity_id=identity.id, evidence_id=evidence.id,
                                      value_json={}, status="PENDING"))
        return identities[key]

    catalog = {(r["reference_project"], r["fact_type"], r["reference_identity"].casefold(),
                (r.get("reference_occurrence") or "").casefold()) for r in rows}
    for pname, kind, name, occ in sorted(catalog):
        entry((pname, kind, name, occ))
        entry((pname, kind, name + " checklist", occ))
        entry((pname, kind, "archived " + name.split()[-1], occ))
        entry((pname, "DEADLINE" if kind != "DEADLINE" else "DECISION", name, occ))
        entry((pname + " extension", kind, name, occ))
        if kind == "MEETING_TIME":
            entry((pname, kind, name, "archived cycle"))
    return projects, identities, evidence, scope


def assess(backend, rows):
    fixtures = runtime(backend)
    from app.core.fact_models import FactIdentity, FactProposal
    from app.core.services.fact_identity_matching import identity_suggestions
    from sqlalchemy import event

    observations = []
    with contextmanager(fixtures.engine.__wrapped__)() as engine, contextmanager(fixtures.db_session.__wrapped__)(engine) as db:
        user = fixtures.seeded_user.__wrapped__(db)["user"]
        projects, directory, evidence, scope = build_directory(db, user, rows)
        keys = {identity.id: key for key, identity in directory.items()}
        def only_reads(conn, cursor, statement, parameters, context, executemany):
            if not statement.lstrip().upper().startswith("SELECT"):
                raise RuntimeError("Unexpected write during identity suggestions")
        for index, row in enumerate(rows):
            pname, kind = row["reference_project"], row["fact_type"]
            identity = register(db, FactIdentity(**scope, project_id=projects[pname].id, fact_type=kind,
                                                 canonical_key=f"candidate:{index}"))
            candidate = register(db, FactProposal(**scope, identity_id=identity.id, evidence_id=evidence.id,
                                 status="PENDING", value_json={}, extraction_context={
                                     "identity_unverified": True, "subject": row["candidate_subject"],
                                     "occurrence": row.get("candidate_occurrence")}))
            event.listen(engine, "before_cursor_execute", only_reads)
            try:
                suggestions = identity_suggestions(db, user, candidate.id, projects[pname].id)
            finally:
                event.remove(engine, "before_cursor_execute", only_reads)
            ranked = [keys[item["id"]] for item in suggestions["items"]]
            observations.append({"id": row["id"], "ranked": ranked,
                                 "reasons": [item["reason"] for item in suggestions["items"]],
                                 "restricted": suggestions["restricted"]})
    # Score only after the service has returned all rankings.
    for row, obs in zip(rows, observations, strict=True):
        key = ((row["candidate_project"], row["fact_type"], row["candidate_identity"].casefold(),
                (row.get("candidate_occurrence") or "").casefold()) if row["candidate_identity_verified"] else None)
        obs["expected"] = key
        obs["rank"] = (obs["ranked"].index(key) + 1) if key in obs["ranked"] else None
    resolved = [o for o in observations if o["expected"] is not None]
    uncertain = [o for o in observations if o["expected"] is None]
    return {"catalog_size":len(directory), "queries":len(rows), "known_identity":len(resolved),
            "top1_correct":sum(o["rank"] == 1 for o in resolved),
            "top6_correct":sum(o["rank"] is not None for o in resolved),
            "unverified":len(uncertain), "unverified_empty":sum(not o["ranked"] for o in uncertain),
            "out_of_scope_suggestions":sum(key[:2] != (r["reference_project"],r["fact_type"])
                for r,o in zip(rows,observations,strict=True) for key in o["ranked"]),
            "cases": observations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", type=Path, default=HERE.parents[1])
    parser.add_argument("--corpus", type=Path, default=HERE/"holdout-v1.jsonl")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    backend = args.backend.resolve()
    inputs = [Path(__file__), HERE/"run_rules_v1.py", backend/"app/core/services/fact_identity_matching.py",
              backend/"app/core/fact_models.py",backend/"tests/conftest.py",args.corpus]
    lock = {p.name:digest(p) for p in inputs}
    lockfile = HERE/"identity-lock-v1.json"
    if args.freeze:
        if lockfile.exists():
            parser.error("Freeze already exists")
        write_json(lockfile, lock)
        return
    if not args.output or lock != json.loads(lockfile.read_text(encoding="utf-8")):
        parser.error("Provide an output path and match the input and code lock")
    rows = [json.loads(line) for line in args.corpus.read_text(encoding="utf-8").splitlines() if line.strip()]
    results = assess(backend, [row for row in rows if row["case_kind"] == "comparison"])
    write_json(args.output, {"lock":lock, "provider_requests":0, "cost_usd":0, **results})
    print(json.dumps({k:v for k,v in results.items() if k!="cases"}))


if __name__ == "__main__":
    main()

"""Two jurisdictions loaded at once: a real one (tr) and a synthetic one (xa)."""

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.deadlines import service as deadline_service
from core.deadlines.models import Deadline
from core.deadlines.schemas import DeadlineCompute
from core.inbound.models import LinkMethod
from core.inbound.pipeline import PipelineContext, process_item
from core.packs.loader import LoadedPack, load_pack
from core.storage import FileStorage
from tests.pipeline_helpers import add_matter, receive
from tests.test_packs import VALID_MANIFEST, _write_pack

# A pack that claims every item as one of its official notices.
XA_PACK = """
from datetime import date, timedelta
from core.packs.interface import (
    ClassificationHints, DeadlineComputation, DeadlineExample, DeadlineRule, DurationUnit,
    ServiceDateEstimate,
)

RULE = DeadlineRule(
    id="x.appeal", title="Appeal", legal_basis="XA s. 1", trigger="service", length=1,
    unit=DurationUnit.MONTHS, verified_by="Test Lawyer", verified_on=date(2026, 1, 1),
    examples=[DeadlineExample(trigger=date(2026, 1, 31), due=date(2026, 2, 28))],
)

class Pack:
    id = "xa"
    def sources(self): return []
    def deadline_rules(self): return [RULE]
    def holidays(self, year, region=None): return []
    def knowledge_servers(self): return []
    def redaction_patterns(self): return []
    def classify_hints(self, item):
        return ClassificationHints(
            is_official_notice=True, suggested_rule_ids=["x.appeal"],
            file_numbers={"az": "2 O 123/26"},
        )
    def estimate_service_date(self, item):
        return ServiceDateEstimate(date=item.received_at.date(), explanation="xa estimate")
    def compute_deadline(self, rule_id, trigger_date, context):
        if rule_id != "x.appeal":
            raise KeyError(rule_id)
        from core.deadlines.calc import add_period
        return DeadlineComputation(
            pack_id="xa", rule_id=rule_id, rule_title="Appeal", legal_basis="XA s. 1",
            trigger_date=trigger_date, due_date=add_period(trigger_date, 1, DurationUnit.MONTHS),
            steps=[f"region={context.region} exempt={context.court_recess_exempt}"],
        )
    def normalize_file_number(self, value):
        return "".join(value.split()).upper()
"""


@pytest.fixture
def two_packs(tmp_path: Path, packs: dict[str, LoadedPack]) -> dict[str, LoadedPack]:
    manifest = VALID_MANIFEST.format(id="xa", entrypoint="pack:Pack")
    _write_pack(tmp_path, "xa", manifest=manifest, code=XA_PACK)
    return {"tr": packs["tr"], "xa": load_pack(tmp_path / "xa")}


def _deadlines(db: Session, item_id: object) -> list[Deadline]:
    return list(db.scalars(select(Deadline).where(Deadline.inbound_item_id == item_id)))


def test_two_claims_without_a_matter_leave_the_choice_to_the_lawyer(
    db: Session, storage: FileStorage, two_packs: dict[str, LoadedPack]
) -> None:
    item = receive(db, storage, "tebligat.eml")
    add_matter(db, file_numbers={"esas": "2026/999"})  # no match: item stays unlinked
    process_item(db, item, PipelineContext(packs=two_packs))
    assert item.matter_id is None
    assert _deadlines(db, item.id) == []
    assert item.extracted["jurisdiction_conflict"] == ["tr", "xa"]


def test_the_linked_matters_jurisdiction_decides(
    db: Session, storage: FileStorage, two_packs: dict[str, LoadedPack]
) -> None:
    matter = add_matter(db, file_numbers={"esas": "2026/123"})
    matter.pack_id = "tr"
    db.flush()
    item = receive(db, storage, "tebligat.eml")
    process_item(db, item, PipelineContext(packs=two_packs))
    assert item.matter_id == matter.id
    assert [(d.pack_id, d.rule_id) for d in _deadlines(db, item.id)] == [("tr", "hmk.istinaf")]
    assert "jurisdiction_conflict" not in item.extracted


def test_file_numbers_are_compared_per_jurisdiction(
    db: Session, storage: FileStorage, two_packs: dict[str, LoadedPack]
) -> None:
    xa_matter = add_matter(db, file_numbers={"az": "2 o 123 / 26"})
    xa_matter.pack_id = "xa"
    # The same text in a Turkish matter must not match the xa pack's number.
    tr_matter = add_matter(db, file_numbers={"esas": "2 O 123/26"})
    tr_matter.pack_id = "tr"
    xa_matter.region = "BY"
    db.flush()
    item = receive(db, storage, "new_client.eml")
    process_item(db, item, PipelineContext(packs=two_packs))
    assert (item.matter_id, item.link_method) == (xa_matter.id, LinkMethod.FILE_NUMBER)
    [deadline] = _deadlines(db, item.id)
    assert deadline.pack_id == "xa"
    assert deadline.computation["steps"] == ["region=BY exempt=False"]
    assert deadline.computation["rule_verified"] is True


def test_compute_passes_region_and_verification(
    db: Session, two_packs: dict[str, LoadedPack]
) -> None:
    matter = add_matter(db)
    matter.region = "HH"
    db.flush()
    data = DeadlineCompute(
        pack_id="xa", rule_id="x.appeal", trigger_date=date(2026, 1, 31), matter_id=matter.id
    )
    result = deadline_service.compute(db, two_packs, data)
    assert result.due_date == date(2026, 2, 28)
    assert result.steps == ["region=HH exempt=False"]
    assert result.rule_verified is True
    override = deadline_service.compute(db, two_packs, data.model_copy(update={"region": "BE"}))
    assert override.steps == ["region=BE exempt=False"]


def test_turkish_rules_are_not_yet_verified(api: TestClient, as_lawyer: dict[str, str]) -> None:
    body = {"pack_id": "tr", "rule_id": "hmk.istinaf", "trigger_date": "2026-12-07"}
    assert (
        api.post("/deadlines/compute", json=body, headers=as_lawyer).json()["rule_verified"]
        is False
    )
    rule = next(
        r for r in api.get("/packs/tr/rules", headers=as_lawyer).json() if r["id"] == "hmk.istinaf"
    )
    assert rule["source_url"].startswith("https://www.mevzuat.gov.tr/")
    assert rule["examples"] and rule["verified_by"] is None


def test_matter_court_and_region_via_api(api: TestClient, as_lawyer: dict[str, str]) -> None:
    from tests.factories import make_matter

    matter = make_matter(api, as_lawyer, court="LG München I", region="BY")
    assert (matter["court"], matter["region"]) == ("LG München I", "BY")

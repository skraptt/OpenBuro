"""Shared helpers for pipeline, worker and API tests. Synthetic data only."""

from collections.abc import Callable

from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.ai.classify import ClassificationOutput, DeadlineMention, SuggestedAction
from core.ai.fake import FakeProvider
from core.audit.service import Actor
from core.inbound.ingest import ingest_email
from core.inbound.models import Channel, Classification, InboundItem
from core.matters.models import Client, ClientKind, Matter
from core.matters.schemas import ClientCreate, MatterCreate
from core.matters.service import create_client, create_matter
from core.storage import FileStorage
from tests.conftest import load_eml


def add_client(db: Session, name: str = "Deneme Müvekkil", email: str | None = None) -> Client:
    return create_client(
        db, ClientCreate(kind=ClientKind.PERSON, name=name, email=email), Actor.system()
    )


def add_matter(
    db: Session,
    client: Client | None = None,
    *,
    file_numbers: dict[str, str] | None = None,
    title: str = "Örnek dava",
) -> Matter:
    client = client or add_client(db)
    return create_matter(
        db,
        MatterCreate(client_id=client.id, title=title, file_numbers=file_numbers or {}),
        Actor.system(),
    )


def receive(db: Session, storage: FileStorage, name: str) -> InboundItem:
    item = ingest_email(
        db,
        load_eml(name),
        channel=Channel.EMAIL,
        source="office-mailbox",
        storage=storage,
        actor=Actor.system(),
    )
    assert item is not None
    return item


def ai_output(
    category: Classification = Classification.OTHER,
    *,
    summary: str = "Özet.",
    file_numbers: list[str] | None = None,
    actions: list[str] | None = None,
    deadlines: list[DeadlineMention] | None = None,
) -> ClassificationOutput:
    return ClassificationOutput(
        category=category,
        confidence=0.9,
        summary=summary,
        file_numbers=file_numbers or [],
        deadline_mentions=deadlines or [],
        suggested_actions=[SuggestedAction(title=a, description=f"{a}.") for a in actions or []],
    )


def fake_provider(output: ClassificationOutput | Callable[[str], BaseModel]) -> FakeProvider:
    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        return output(user) if callable(output) else output

    return FakeProvider(respond=respond)

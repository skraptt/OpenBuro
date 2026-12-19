import uuid

from fastapi import APIRouter, status

from core.api.deps import (
    ActorDep,
    AIProviderDep,
    CurrentUser,
    PacksDep,
    PageDep,
    SessionDep,
    SettingsDep,
)
from core.assistant import questions
from core.assistant import service as assistant
from core.assistant.models import MatterQuestion, MatterSummary
from core.assistant.schemas import MatterQuestionCreate, MatterQuestionRead
from core.errors import NotFoundError
from core.matters import service
from core.matters.models import Client, Matter, MatterStatus
from core.matters.schemas import (
    ClientCreate,
    ClientRead,
    ClientUpdate,
    MatterCreate,
    MatterRead,
    MatterSummaryRead,
    MatterUpdate,
)

clients = APIRouter(prefix="/clients", tags=["clients"])
matters = APIRouter(prefix="/matters", tags=["matters"])


@clients.get("", response_model=list[ClientRead])
def list_clients(session: SessionDep, page: PageDep, q: str | None = None) -> list[Client]:
    return service.list_clients(session, q=q, limit=page.limit, offset=page.offset)


@clients.post("", response_model=ClientRead, status_code=status.HTTP_201_CREATED)
def create_client(data: ClientCreate, session: SessionDep, actor: ActorDep) -> Client:
    return service.create_client(session, data, actor)


@clients.get("/{client_id}", response_model=ClientRead)
def get_client(client_id: uuid.UUID, session: SessionDep) -> Client:
    return service.get_client(session, client_id)


@clients.patch("/{client_id}", response_model=ClientRead)
def update_client(
    client_id: uuid.UUID, data: ClientUpdate, session: SessionDep, actor: ActorDep
) -> Client:
    return service.update_client(session, client_id, data, actor)


@matters.get("", response_model=list[MatterRead])
def list_matters(
    session: SessionDep,
    page: PageDep,
    client_id: uuid.UUID | None = None,
    status: MatterStatus | None = None,
) -> list[Matter]:
    return service.list_matters(
        session, client_id=client_id, status=status, limit=page.limit, offset=page.offset
    )


@matters.post("", response_model=MatterRead, status_code=status.HTTP_201_CREATED)
def create_matter(data: MatterCreate, session: SessionDep, actor: ActorDep) -> Matter:
    return service.create_matter(session, data, actor)


@matters.get("/{matter_id}", response_model=MatterRead)
def get_matter(matter_id: uuid.UUID, session: SessionDep) -> Matter:
    return service.get_matter(session, matter_id)


@matters.patch("/{matter_id}", response_model=MatterRead)
def update_matter(
    matter_id: uuid.UUID, data: MatterUpdate, session: SessionDep, actor: ActorDep
) -> Matter:
    return service.update_matter(session, matter_id, data, actor)


@matters.get("/{matter_id}/summary", response_model=MatterSummaryRead)
def get_summary(matter_id: uuid.UUID, session: SessionDep) -> MatterSummary:
    """The latest AI summary of the matter."""
    service.get_matter(session, matter_id)
    summary = assistant.latest_summary(session, matter_id)
    if summary is None:
        raise NotFoundError("summary of matter", matter_id)
    return summary


@matters.post("/{matter_id}/summary", response_model=MatterSummaryRead, status_code=201)
def create_summary(
    matter_id: uuid.UUID,
    session: SessionDep,
    actor: ActorDep,
    user: CurrentUser,
    provider: AIProviderDep,
    packs: PacksDep,
    settings: SettingsDep,
) -> MatterSummary:
    """Ask the AI assistant for a new summary, in the user's language. 503 if AI is off."""
    return assistant.generate_summary(
        session,
        provider,
        packs,
        matter_id,
        actor,
        language=user.language or settings.default_language,
        redact=settings.ai_redact,
    )


@matters.get("/{matter_id}/questions", response_model=list[MatterQuestionRead])
def list_questions(matter_id: uuid.UUID, session: SessionDep) -> list[MatterQuestion]:
    service.get_matter(session, matter_id)
    return questions.recent_questions(session, matter_id, limit=50)


@matters.post("/{matter_id}/questions", response_model=MatterQuestionRead, status_code=201)
def ask_question(
    matter_id: uuid.UUID,
    data: MatterQuestionCreate,
    session: SessionDep,
    actor: ActorDep,
    user: CurrentUser,
    provider: AIProviderDep,
    packs: PacksDep,
    settings: SettingsDep,
) -> MatterQuestion:
    """Ask the assistant about the matter; it may look up legislation on the packs'
    knowledge servers. 503 if AI is off or a server cannot be reached."""
    return questions.ask(
        session,
        provider,
        packs,
        matter_id,
        data.question,
        actor,
        language=user.language or settings.default_language,
        redact=settings.ai_redact,
    )

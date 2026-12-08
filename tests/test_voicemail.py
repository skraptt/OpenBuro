"""Voicemails: recordings are recognised, transcribed before classification, uploaded."""

import importlib.util
import io
import os
import wave
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.audit.models import AuditEvent
from core.audit.service import Actor
from core.channels.phone.transcribe import (
    FasterWhisperTranscriber,
    TranscriberUnavailable,
    Transcript,
    TranscriptionError,
    build_transcriber,
)
from core.config import Settings
from core.inbound.extract import audio_type
from core.inbound.ingest import ingest_email
from core.inbound.models import Channel, InboundItem, LinkMethod
from core.inbound.pipeline import PipelineContext, process_item
from core.inbound.service import upload
from core.packs.loader import LoadedPack
from core.storage import FileStorage
from tests.pipeline_helpers import add_matter


def wav(seconds: float = 0.5) -> bytes:
    """A synthetic recording: silence."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\0\0" * int(16000 * seconds))
    return buffer.getvalue()


class FakeTranscriber:
    name = "fake-whisper"

    def __init__(self, text: str = "", error: Exception | None = None) -> None:
        self.text, self.error, self.calls = text, error, 0

    def transcribe(self, data: bytes, *, language: str | None = None) -> Transcript:
        self.calls += 1
        if self.error:
            raise self.error
        return Transcript(self.text, language or "tr", 12.4, self.name)


def test_audio_is_recognised_by_content() -> None:
    assert audio_type(wav()) == "audio/wav"
    assert audio_type(b"OggS\0\2" + b"\0" * 20) == "audio/ogg"
    assert audio_type(b"ID3\4\0" + b"\0" * 20) == "audio/mpeg"
    assert audio_type(b"\0\0\0\x20ftypM4A " + b"\0" * 8) == "audio/mp4"
    assert audio_type(b"%PDF-1.7") is None and audio_type(b"hello") is None


def _voicemail_mail() -> bytes:
    message = EmailMessage()
    message["From"] = "santral@example.test"
    message["To"] = "buro@example.test"
    message["Subject"] = "Yeni sesli mesaj"
    message["Message-ID"] = "<vm-1@example.test>"
    message.set_content("Ekte sesli mesaj var.")
    message.add_attachment(wav(), maintype="audio", subtype="wav", filename="mesaj.wav")
    return message.as_bytes()


def test_voicemail_by_mail_is_transcribed_and_linked(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    matter = add_matter(db, file_numbers={"esas": "2026/123"})
    item = ingest_email(
        db,
        _voicemail_mail(),
        channel=Channel.EMAIL,
        source="office-mailbox",
        storage=storage,
        actor=Actor.system(),
    )
    assert item is not None
    [audio] = [a for a in item.attachments if not a.get("original")]
    assert audio["text_status"] == "audio"

    spoken = "Merhaba, esas 2026/123 sayılı dosya için arıyorum, lütfen geri dönün."
    transcriber = FakeTranscriber(spoken)
    ctx = PipelineContext(packs=packs, transcriber=transcriber, storage=storage)
    process_item(db, item, ctx)
    [audio] = [a for a in item.attachments if not a.get("original")]
    assert audio["text_status"] == "transcribed"
    assert f"[Transcript of the recording: mesaj.wav]\n{spoken}" in (item.attachment_text or "")
    # The spoken file number links the voicemail like a written one.
    assert item.matter_id == matter.id and item.link_method is LinkMethod.FILE_NUMBER
    [meta] = item.extracted["transcript"]
    assert meta == {
        "index": 1,
        "language": "tr",
        "seconds": 12,
        "chars": len(spoken),
        "model": "fake-whisper",
    }
    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "inbound.transcribe")).one()
    assert event.detail == {"recordings": 1, "errors": 0, "model": "fake-whisper"}
    assert "esas" not in str(event.detail)

    # Reprocessing does not transcribe again and keeps the metadata.
    process_item(db, item, ctx)
    assert transcriber.calls == 1 and item.extracted["transcript"] == [meta]


def test_bad_recording_does_not_block_the_item(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    item = upload(
        db,
        wav(),
        filename="vm.wav",
        content_type="audio/x-unknown",
        storage=storage,
        actor=Actor.system(),
    )
    assert item.attachments[0]["content_type"] == "audio/wav"  # from the content
    ctx = PipelineContext(
        packs=packs,
        transcriber=FakeTranscriber(error=TranscriptionError("too long")),
        storage=storage,
    )
    process_item(db, item, ctx)
    assert item.attachments[0]["text_status"] == "error"
    assert item.extracted["transcript"] == [{"index": 0, "error": "TranscriptionError"}]
    assert item.processed_at is not None


def test_unavailable_model_is_retried_later(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    item = upload(
        db, wav(), filename="vm.wav", content_type=None, storage=storage, actor=Actor.system()
    )
    ctx = PipelineContext(
        packs=packs,
        transcriber=FakeTranscriber(error=TranscriberUnavailable("no model")),
        storage=storage,
    )
    with pytest.raises(TranscriberUnavailable):  # the worker backs off and retries
        process_item(db, item, ctx)
    assert item.attachments[0]["text_status"] == "audio"


def test_without_transcriber_the_recording_waits(
    db: Session, storage: FileStorage, packs: dict[str, LoadedPack]
) -> None:
    item = upload(
        db, wav(), filename="vm.wav", content_type=None, storage=storage, actor=Actor.system()
    )
    process_item(db, item, PipelineContext(packs=packs))
    assert item.attachments[0]["text_status"] == "audio"
    assert "transcript" not in item.extracted


def test_build_transcriber(tmp_path: Path) -> None:
    assert build_transcriber(Settings(transcribe_enabled=False)) is None
    on = build_transcriber(
        Settings(
            transcribe_enabled=True,
            whisper_model="tiny",
            whisper_model_dir=tmp_path,
            transcribe_max_minutes=2,
        )
    )
    if importlib.util.find_spec("faster_whisper") is None:
        assert on is None  # switched on, but the "voice" extra is not installed: logged
        return
    assert isinstance(on, FasterWhisperTranscriber)
    assert on.name == "faster-whisper:tiny" and on.max_seconds == 120


@pytest.mark.skipif(
    not os.environ.get("OPENBURO_WHISPER_TEST_MODEL"),
    reason="set OPENBURO_WHISPER_TEST_MODEL to a local faster-whisper model directory",
)
def test_real_model_on_silence() -> None:
    model = os.environ["OPENBURO_WHISPER_TEST_MODEL"]
    transcriber = FasterWhisperTranscriber(model, model, max_seconds=60)
    result = transcriber.transcribe(wav(2.0))
    assert result.duration == pytest.approx(2.0, abs=0.1)
    with pytest.raises(TranscriptionError):
        FasterWhisperTranscriber(model, model, max_seconds=1).transcribe(wav(2.0))


def test_web_upload(api: TestClient, db: Session, as_staff: dict[str, str]) -> None:
    form = {"csrf_token": as_staff["X-CSRF-Token"]}
    resp = api.post(
        "/inbox/upload",
        data=form,
        files={"file": ("vm.wav", wav(), "audio/wav")},
        headers=as_staff,
        follow_redirects=False,
    )
    item = db.scalars(select(InboundItem)).one()
    assert resp.headers["location"] == f"/inbox/{item.id}?done=uploaded"
    page = api.get(resp.headers["location"], headers=as_staff).text
    assert "ses kaydı (döküm kapalı)" in page  # transcription is off in tests
    resp = api.post(
        "/inbox/upload",
        data=form,
        files={"file": ("vm.wav", wav(), "audio/wav")},
        headers=as_staff,
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/inbox?upload_error=duplicate"
    resp = api.post(
        "/inbox/upload",
        data=form,
        files={"file": ("x.exe", b"MZ\0\0", "audio/wav")},
        headers=as_staff,
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/inbox?upload_error=type"
    assert (
        "Bu dosya türü desteklenmiyor" in api.get(resp.headers["location"], headers=as_staff).text
    )

# Phone

OpenBüro takes in phone calls two ways today. A live voice agent that answers calls
comes later (see the end).

## Call notes

*Inbox → Call note* (or `POST /inbound/phone-notes`): whoever took the call writes
down the caller, the number, the time, the subject and what was said. They can also:
- pick a matter;
- tick **Callback requested**, which creates a callback task right away;
- tick **Urgent**, which marks the note in the inbox.

The note becomes an inbound item and is processed like an e-mail: triage, a link to the
matter (e.g. by a file number mentioned in the note), and proposed tasks and deadlines.

## Voicemails

A recording becomes an inbound item and is transcribed **on the firm's own server**
before it is triaged; the audio never leaves the server. The transcript then goes
through the same pipeline as written text: a file number spoken in the message links
it to the matter, and the AI (if on) summarises it and proposes tasks.

How recordings get in:
- **By e-mail:** most phone systems can send each voicemail to an e-mail address as
  an audio attachment. This holds for cloud systems such as Netgsm, Verimor, sipgate
  and Placetel, for Asterisk/FreePBX/3CX, and for a Fritz!Box ("Anrufbeantworter →
  Nachrichten per E-Mail senden"). Point that address at the mailbox OpenBüro reads,
  or forward from it.
- **By hand:** *Inbox → Upload* takes an audio file (WAV, MP3, OGG, FLAC, M4A, WebM;
  up to 25 MB). The type is judged from the file's content, not its name.

### Switching transcription on

Transcription uses [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT)
and is an optional part of the image, because it makes it about 1 GB larger:

```bash
# .env
OPENBURO_BUILD_EXTRAS=voice
OPENBURO_TRANSCRIBE_ENABLED=true
OPENBURO_WHISPER_MODEL=small        # small | medium | large-v3, or a local directory
OPENBURO_WHISPER_LANGUAGE=          # empty = detect; or tr, de, en
OPENBURO_TRANSCRIBE_MAX_MINUTES=15

docker compose up -d --build
```

| Model | Size | On an ordinary office server (CPU) |
|---|---|---|
| `small` | ~0.5 GB | about real time; good for clear voicemails |
| `medium` | ~1.5 GB | a few times slower; better with accents and noise |
| `large-v3` | ~3 GB | best, slow on CPU; worth it with a GPU or few recordings |

**Model download:** the model is downloaded once from Hugging Face into the `models`
volume. That download is the only internet access transcription needs, and it sends
no client data. For a server without internet access, copy a converted model
directory there and set `OPENBURO_WHISPER_MODEL` to its path.

**What it shows:**
- **Item page:** each recording is marked *to be transcribed*, *transcribed* or
  *transcription off*. The transcript is under *Text found in attachments*, labelled
  with the file name.
- **Audit log:** `inbound.transcribe` with the number of recordings, the errors and the
  model; never the text.

**When something goes wrong:**
- A recording that cannot be read, or is longer than the limit, is marked unreadable;
  the rest of the item is processed.
- If the model cannot be loaded (e.g. not downloaded yet), the worker retries the item
  later.

## Later: a live voice agent

A voice agent that answers out-of-hours or overflow calls, introduces itself as an AI,
asks intake questions and leaves a summary in the inbox needs decisions first:
- **The phone system:** SIP trunk, cloud API or own PBX.
- **The law:** what callers must be told and asked to agree to under KVKK/GDPR, how
  long recordings may be kept, and what the agent may and may not say (no legal
  advice).

Speech recognition is already in place for it (faster-whisper); it will also need
speech output (e.g. Piper) and the call handling itself.

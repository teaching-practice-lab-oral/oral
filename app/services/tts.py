import asyncio
import base64
import re
from dataclasses import dataclass
from enum import Enum

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_random_exponential

from app.config import settings

TTS_ENDPOINT = "https://texttospeech.googleapis.com/v1/text:synthesize"
# Google counts UTF-8 bytes, so curly quotes and dashes cost three each.
MAX_TTS_INPUT_BYTES = 5000
# Google rejects very long sentences (seen from about 800 characters), which
# students produce when they leave out punctuation.
MAX_SENTENCE_CHARS = 400
_SENTENCE_RE = re.compile(r".+?(?:[.!?][\"'\u201d\u2019)]*(?=\s)|\Z)", re.DOTALL)

_client: httpx.AsyncClient | None = None
_tts_semaphore = asyncio.Semaphore(settings.TTS_MAX_CONCURRENCY)


class SpeechProfile(str, Enum):
    ROLEPLAY = "roleplay"
    SHADOWING = "shadowing"


@dataclass(frozen=True)
class SpeechProfileConfig:
    voice: str
    speed: float


SPEECH_PROFILES = {
    SpeechProfile.ROLEPLAY: SpeechProfileConfig(voice="en-US-Chirp3-HD-Orus", speed=0.9),
    SpeechProfile.SHADOWING: SpeechProfileConfig(voice="en-US-Chirp3-HD-Callirrhoe", speed=0.9),
}


class TTSError(RuntimeError):
    """Google TTS rejected the request or returned no audio."""


class RetryableTTSError(TTSError):
    """Rate limit or temporary Google-side failure."""


def validate_speech_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("TTS text must not be empty")
    if len(text.encode("utf-8")) > MAX_TTS_INPUT_BYTES:
        raise ValueError(f"TTS text must not exceed {MAX_TTS_INPUT_BYTES} bytes")
    return text


def split_long_sentences(text: str) -> str:
    """End overlong sentences early with a period; the words stay unchanged."""

    def split(match: re.Match) -> str:
        rest = match.group(0)
        parts = []
        while len(rest) > MAX_SENTENCE_CHARS:
            window = rest[:MAX_SENTENCE_CHARS]
            cut = max(window.rfind(mark) for mark in (", ", "; ", ": ")) + 1
            if cut < MAX_SENTENCE_CHARS // 2:
                cut = max(window.rfind(" "), window.rfind("\n"))
            if cut <= 0:
                break
            parts.append(rest[:cut].rstrip(" \n,;:") + ".")
            rest = " " + rest[cut:].lstrip()
        return "".join(parts) + rest

    return _SENTENCE_RE.sub(split, text)


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=5.0),
        )
    return _client


def _error_message(response: httpx.Response) -> str:
    try:
        reason = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        reason = response.reason_phrase
    return f"Google TTS returned HTTP {response.status_code}: {reason}"


@retry(
    retry=retry_if_exception_type((httpx.TransportError, RetryableTTSError)),
    wait=wait_random_exponential(multiplier=1, max=8),
    stop=stop_after_attempt(3),
    reraise=True,
)
async def _synthesize(payload: dict) -> bytes:
    response = await _get_client().post(
        TTS_ENDPOINT,
        # Keep the key out of the URL, which httpx includes in logs.
        headers={"X-Goog-Api-Key": settings.GOOGLE_TTS_API_KEY},
        json=payload,
    )
    if response.status_code == 429 or response.status_code >= 500:
        raise RetryableTTSError(_error_message(response))
    if response.status_code != 200:
        raise TTSError(_error_message(response))
    audio = base64.b64decode(response.json().get("audioContent") or "")
    if not audio:
        raise TTSError("Google TTS returned no audio")
    return audio


async def generate_speech(text: str, profile: SpeechProfile) -> bytes:
    """Generate speech audio through Google Chirp 3 HD. Returns MP3 bytes."""
    text = validate_speech_text(split_long_sentences(validate_speech_text(text)))
    if not settings.GOOGLE_TTS_API_KEY:
        raise TTSError("GOOGLE_TTS_API_KEY is not configured")
    config = SPEECH_PROFILES[profile]
    async with _tts_semaphore:
        return await _synthesize({
            "input": {"text": text},
            "voice": {"languageCode": "en-US", "name": config.voice},
            "audioConfig": {"audioEncoding": "MP3", "speakingRate": config.speed},
        })

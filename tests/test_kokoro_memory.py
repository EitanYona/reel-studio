"""Kokoro killed mid-line (Docker out of memory): a clear error, and doctor's memory warning."""
from __future__ import annotations

import httpx
import pytest

from studio.cli_ops import MEMORY_HEADROOM, docker_memory
from studio.contracts import ProviderError
from studio.providers.tts_kokoro import KokoroTTS


def _kokoro(handler) -> KokoroTTS:
    return KokoroTTS("http://kokoro:8880", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_disconnect_mid_request_names_memory_and_is_retryable(tmp_path):
    def handler(request):
        raise httpx.RemoteProtocolError("Server disconnected without sending a response.", request=request)
    with pytest.raises(ProviderError) as e:
        _kokoro(handler).synthesize(text="Hello there.", voice="af_heart", speed=1.0, out_path=tmp_path / "a.mp3")
    assert e.value.retryable
    assert "kokoro unreachable at http://kokoro:8880" in str(e.value)
    assert "memory" in str(e.value) and "doctor" in str(e.value)


def test_connect_error_keeps_the_plain_message(tmp_path):
    def handler(request):
        raise httpx.ConnectError("Name or service not known", request=request)
    with pytest.raises(ProviderError) as e:
        _kokoro(handler).synthesize(text="Hi.", voice="af_heart", speed=1.0, out_path=tmp_path / "a.mp3")
    assert e.value.retryable and "memory" not in str(e.value)


def _meminfo(tmp_path, avail_kb: int):
    p = tmp_path / "meminfo"
    p.write_text(f"MemTotal:        7934000 kB\nMemFree:           94000 kB\nMemAvailable:   {avail_kb} kB\n")
    return p


def test_docker_memory_low_is_flagged(tmp_path):
    detail, enough = docker_memory(_meminfo(tmp_path, 642 * 1024))   # the kids-cartoon failure: 642 MB free
    assert not enough
    assert "0.6 GB free of 7.6 GB" in detail


def test_docker_memory_enough(tmp_path):
    detail, enough = docker_memory(_meminfo(tmp_path, MEMORY_HEADROOM // 1024 + 1))
    assert enough

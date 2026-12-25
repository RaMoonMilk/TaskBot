import asyncio
from pathlib import Path
import wave

import pytest

from tg_inbox import chat_speech


@pytest.fixture
def speech_tools(monkeypatch, tmp_path):
    model = tmp_path / "ggml-base.bin"
    model.touch()
    monkeypatch.setenv("TG_INBOX_WHISPER_MODEL", str(model))
    monkeypatch.setattr(chat_speech, "_tool", lambda name: name)
    monkeypatch.setattr(chat_speech, "MAX_AUDIO_SECONDS", 1)
    monkeypatch.setattr(chat_speech, "MAX_AUDIO_BYTES", 16)
    return model


def test_transcribes_and_removes_temporary_files(monkeypatch, speech_tools):
    temporary_dirs = []

    async def run(command, timeout):
        if command[0] == "ffmpeg":
            recording = Path(command[command.index("-i") + 1])
            temporary_dirs.append(recording.parent)
            assert recording.read_bytes() == b"recording"
            assert command[command.index("-t") + 1] == "2"
            with wave.open(command[-1], "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                wav.writeframes(bytes(32000))
        else:
            assert command[command.index("-l") + 1] == "ru"
            assert command[command.index("-m") + 1] == str(speech_tools)
            output = Path(command[command.index("-of") + 1])
            output.with_suffix(".txt").write_text("  Привет!\n", encoding="utf-8")
        return 0

    monkeypatch.setattr(chat_speech, "_run", run)
    assert asyncio.run(chat_speech.transcribe(b"recording")) == "Привет!"
    assert len(temporary_dirs) == 1
    assert not temporary_dirs[0].exists()


@pytest.mark.parametrize(
    ("data", "error"),
    [(b"", "пуста"), (b"a" * 17, "превышает")],
)
def test_rejects_invalid_size(data, error, speech_tools):
    with pytest.raises(ValueError, match=error):
        asyncio.run(chat_speech.transcribe(data))


@pytest.mark.parametrize(
    ("decode_status", "frames", "error"),
    [(1, 0, "прочитать аудио"), (0, 0, "пуста"), (0, 16001, "длиннее")],
)
def test_rejects_invalid_audio_before_whisper(
    monkeypatch, speech_tools, decode_status, frames, error,
):
    temporary_dirs = []

    async def run(command, timeout):
        assert command[0] == "ffmpeg"
        temporary_dirs.append(Path(command[-1]).parent)
        if not decode_status:
            with wave.open(command[-1], "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                wav.writeframes(bytes(frames * 2))
        return decode_status

    monkeypatch.setattr(chat_speech, "_run", run)
    with pytest.raises(ValueError, match=error):
        asyncio.run(chat_speech.transcribe(b"recording"))
    assert len(temporary_dirs) == 1
    assert not temporary_dirs[0].exists()


def test_model_lookup_requires_multilingual_model(monkeypatch, tmp_path):
    monkeypatch.delenv("TG_INBOX_WHISPER_MODEL", raising=False)
    monkeypatch.setattr(chat_speech.Path, "home", lambda: tmp_path)
    models = tmp_path / ".cache" / "whisper"
    models.mkdir(parents=True)
    english = models / "ggml-base.en.bin"
    english.touch()
    with pytest.raises(RuntimeError, match="Многоязычная модель"):
        chat_speech._model()
    monkeypatch.setenv("TG_INBOX_WHISPER_MODEL", str(english))
    with pytest.raises(RuntimeError, match="многоязычной модели"):
        chat_speech._model()
    monkeypatch.delenv("TG_INBOX_WHISPER_MODEL")
    multilingual = models / "ggml-base.bin"
    multilingual.touch()
    assert chat_speech._model() == multilingual

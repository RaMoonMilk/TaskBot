"""Local speech recognition for browser recordings."""

import asyncio
import os
from pathlib import Path
import shutil
import tempfile
import wave

MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_AUDIO_SECONDS = 120
_SAMPLE_RATE = 16000
_MODEL_ENV = "TG_INBOX_WHISPER_MODEL"


def _tool(name: str) -> str:
    executable = shutil.which(name) or shutil.which(
        name, path="/opt/homebrew/bin:/usr/local/bin"
    )
    if executable is None:
        raise RuntimeError(f"Для диктовки нужен {name}.")
    return executable


def _model() -> Path:
    configured = os.environ.get(_MODEL_ENV)
    if configured:
        model = Path(configured).expanduser()
        if model.is_file() and ".en" not in model.stem.split("-q", 1)[0]:
            return model
        raise RuntimeError(
            f"Укажи в {_MODEL_ENV} путь к многоязычной модели whisper.cpp."
        )

    directory = Path.home() / ".cache" / "whisper"
    for name in (
        "ggml-small.bin",
        "ggml-small-q5_1.bin",
        "ggml-base.bin",
        "ggml-base-q5_1.bin",
        "ggml-tiny.bin",
        "ggml-tiny-q5_1.bin",
    ):
        model = directory / name
        if model.is_file():
            return model
    raise RuntimeError(
        f"Многоязычная модель whisper.cpp для русского языка не найдена. "
        f"Укажи её путь в {_MODEL_ENV}."
    )


async def _run(command: list[str], timeout: int) -> int:
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as error:
        raise RuntimeError(f"Не удалось запустить {Path(command[0]).name}.") from error

    try:
        return await asyncio.wait_for(process.wait(), timeout=timeout)
    except (TimeoutError, asyncio.CancelledError) as error:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()
        if isinstance(error, TimeoutError):
            raise RuntimeError(
                f"Превышено время обработки записи в {Path(command[0]).name}."
            ) from error
        raise


async def transcribe(data: bytes) -> str:
    """Decode a WebM or MP4 recording and return its Russian transcript."""
    if not data:
        raise ValueError("Запись пуста.")
    if len(data) > MAX_AUDIO_BYTES:
        raise ValueError(f"Запись превышает {MAX_AUDIO_BYTES // 1024**2} МиБ.")

    ffmpeg = _tool("ffmpeg")
    with tempfile.TemporaryDirectory(prefix="tg-inbox-speech-") as directory:
        root = Path(directory)
        recording = root / "recording"
        wav = root / "speech.wav"
        output = root / "transcript"
        recording.write_bytes(data)

        # MediaRecorder WebM often has no duration in its container metadata.
        # Decode just past the limit to measure the actual duration safely.
        decode_status = await _run(
            [
                ffmpeg, "-nostdin", "-xerror", "-protocol_whitelist", "file",
                "-format_whitelist", "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2",
                "-i", str(recording), "-map", "0:a:0",
                "-t", str(MAX_AUDIO_SECONDS + 1), "-ac", "1",
                "-ar", str(_SAMPLE_RATE), "-c:a", "pcm_s16le", str(wav),
            ],
            timeout=30,
        )
        if decode_status:
            raise ValueError("Не удалось прочитать аудио. Запиши фразу ещё раз.")
        try:
            with wave.open(str(wav), "rb") as audio:
                frames = audio.getnframes()
        except (OSError, EOFError, wave.Error) as error:
            raise ValueError("Запись не содержит читаемой звуковой дорожки.") from error
        if frames == 0:
            raise ValueError("Запись пуста.")
        if frames > MAX_AUDIO_SECONDS * _SAMPLE_RATE:
            raise ValueError(f"Запись длиннее {MAX_AUDIO_SECONDS} секунд.")

        whisper = _tool("whisper-cli")
        model = _model()
        status = await _run(
            [
                whisper, "-m", str(model), "-l", "ru", "-f", str(wav),
                "-otxt", "-of", str(output), "-np", "-nt",
            ],
            timeout=180,
        )
        if status:
            raise RuntimeError("Whisper не смог распознать запись. Проверь модель.")
        try:
            transcript = output.with_suffix(".txt").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as error:
            raise RuntimeError("Whisper не вернул текст записи.") from error
        if not transcript:
            raise ValueError("В записи не удалось разобрать речь.")
        return transcript

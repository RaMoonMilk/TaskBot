"""Validation without loading the local environment."""
import re

SESSION_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}")


def validate_session_model(
    model: str, effort: str, setting: str = "TASKBOT_SESSION_MODEL / TASKBOT_SESSION_EFFORT",
) -> tuple[str, str]:
    if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        raise ValueError(f"{setting}: укажи идентификатор модели Codex.")
    if effort not in SESSION_EFFORTS:
        raise ValueError(f"{setting}: усилие должно быть одним из {', '.join(SESSION_EFFORTS)}.")
    return model, effort

"""Environment settings shared by the browser and service APIs."""

import os


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def vision_enabled() -> bool:
    return env_bool("CHBOT_VISION_ENABLED")


def image_max_mib() -> int:
    return env_int("VISION_MAX_IMAGE_MIB", 10)

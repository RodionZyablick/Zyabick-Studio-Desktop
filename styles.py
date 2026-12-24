"""Frame, timing and caption presets. "zyablick" repeats the look of the channel's 2026 Shorts."""
from dataclasses import dataclass

MIN_SECONDS, MAX_SECONDS = 30, 45


@dataclass(frozen=True)
class Style:
    key: str
    width: int
    height: int
    fps: int
    seconds: int
    crop: bool      # Always fill the frame, without black bars.
    karaoke: bool   # Up to three words on screen, the spoken one is highlighted.


STYLES = {s.key: s for s in (
    Style('zyablick', 1080, 1080, 60, 32, True, True),
    Style('classic', 1080, 1920, 30, 44, False, False),
)}


def get(key):
    if key not in STYLES:
        raise ValueError('Неизвестный стиль.')
    return STYLES[key]

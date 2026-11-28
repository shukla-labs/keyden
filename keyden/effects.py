"""Lighting effects of the Ronin, from EvoFox's own layout file ("Ronin wireless")."""

from dataclasses import dataclass

# Ranges seen in the official app's traffic: brightness 0 (off) to 4, speed byte
# 4 (slowest) to 0 (fastest); the UI shows speed the natural way round.
BRIGHTNESS_MAX = 4
SPEED_MAX = 4
DIRECTIONS = ["From right to left", "From left to right"]

# The official app's colour swatches.
SWATCHES = [
    (255, 0, 0), (255, 128, 0), (255, 255, 0), (0, 255, 0), (0, 160, 255), (0, 64, 255), (128, 0, 255),
    (255, 0, 255), (255, 0, 128), (255, 170, 0), (128, 255, 128), (0, 255, 255), (0, 64, 160),
]


@dataclass(frozen=True)
class Effect:
    value: int
    name: str
    brightness: bool
    speed: bool
    direction: bool
    color: bool


EFFECTS = [
    Effect(1, "Corrugated", True, True, True, True),
    Effect(2, "Cloud", True, True, True, True),
    Effect(3, "Serpentine", True, True, True, True),
    Effect(4, "Spectrum", True, True, False, False),
    Effect(5, "Breath", True, False, False, True),
    Effect(6, "Normal", True, False, False, True),
    Effect(7, "Reaction", True, False, False, True),
    Effect(8, "Ripples", True, True, False, True),
    Effect(9, "Traverse", True, True, False, True),
    Effect(10, "Stars", True, True, False, True),
    Effect(11, "Flowers", True, True, False, False),
    Effect(12, "Roll", True, True, True, True),
    Effect(13, "Wave", True, True, False, True),
    Effect(14, "Cartoon", True, True, False, True),
    Effect(15, "Rain", True, True, False, True),
    Effect(16, "Scan", True, False, False, True),
    Effect(17, "Surmount", True, False, False, False),
    Effect(18, "Speed", True, False, True, False),
    Effect(19, "Custom", True, False, False, True),
    Effect(20, "Off", False, False, False, False),
]


def effect_by_value(value: int) -> Effect:
    return next((e for e in EFFECTS if e.value == value), EFFECTS[0])

"""What this PC can do. Reads Windows' own lists, so it takes no time."""

import ctypes
import sys
from dataclasses import dataclass

import psutil

GB = 1024**3
_CARDS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_CPU = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"


@dataclass(frozen=True)
class Card:
    name: str
    memory: int  # bytes; 0 when Windows doesn't say

    @property
    def nvidia(self) -> bool:
        return "nvidia" in self.name.lower()


@dataclass(frozen=True)
class PC:
    cpu: str
    cores: int
    memory: int  # bytes
    cards: tuple[Card, ...]  # the strongest first

    @property
    def card(self) -> Card | None:
        return self.cards[0] if self.cards else None


def check_pc() -> PC:
    return PC(
        cpu=" ".join(str(_read(_CPU, "ProcessorNameString") or "Unknown processor").split()),
        cores=psutil.cpu_count(logical=False) or psutil.cpu_count() or 1,
        memory=psutil.virtual_memory().total,
        cards=_cards(),
    )


def preview_for(pc: PC) -> str:
    """The height of the smooth preview copies."""
    strong_card = any(card.memory >= 2 * GB for card in pc.cards)
    if pc.memory >= 15 * GB and pc.cores >= 6 and strong_card:
        return "1080"
    return "720" if pc.memory >= 7 * GB and pc.cores >= 4 else "540"


NO_MEMORY = "There is too little memory left on this PC. Close some other programs (games and browsers use the most), then try again."
_SIGNS = ("cannot allocate", "insufficient memory", "out of memory", "outofmemory", "paging file", "generic error in an external library")


def short_of_memory(error: BaseException | None = None) -> bool:
    """Whether something failed, as far as can be told, because other programs use the memory. FFmpeg and Qt only say that they could not do it."""
    return isinstance(error, MemoryError) or any(sign in str(error).lower() for sign in _SIGNS) or 0 < _memory_left() < 0.6 * GB


def _memory_left() -> int:
    """What Windows can still give, with its page file. 0 when it doesn't say."""

    class Status(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *((name, ctypes.c_ulonglong) for name in ("all", "free", "all_with_file", "free_with_file", "virtual", "free_virtual", "more"))]

    now = Status(size=ctypes.sizeof(Status))
    return now.free_with_file if sys.platform == "win32" and ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(now)) else 0


def _cards() -> tuple[Card, ...]:
    found = {}
    for number in range(16):
        place = rf"{_CARDS}\{number:04}"
        name = _read(place, "DriverDesc")
        memory = _read(place, "HardwareInformation.qwMemorySize")
        if name and isinstance(memory, int):  # virtual screens have no memory of their own
            found[name] = Card(str(name), memory)
    return tuple(sorted(found.values(), key=lambda c: (c.nvidia, c.memory), reverse=True))


def _read(place: str, name: str):
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, place) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None

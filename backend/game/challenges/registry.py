"""MiniGames command packs and selectable modes."""

from .cat import CatPack
from .cd import CdPack
from .echo import EchoPack
from .grep import GrepPack
from .head import HeadPack
from .ls import LsPack
from .sed import SedPack
from .tail import TailPack
from .wc import WcPack

PACK_TYPES = {
    "cd": CdPack,
    "ls": LsPack,
    "cat": CatPack,
    "echo": EchoPack,
    "wc": WcPack,
    "grep": GrepPack,
    "head": HeadPack,
    "sed": SedPack,
    "tail": TailPack,
}

QUESTION_MODES = {command: pack_type.modes for command, pack_type in PACK_TYPES.items()}

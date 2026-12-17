"""MiniGames command packs and selectable modes."""

from .cat import CatPack
from .cd import CdPack
from .echo import EchoPack
from .grep import GrepPack
from .head import HeadPack
from .ls import LsPack
from .mkdir import MkdirPack
from .pwd import PwdPack
from .rm import RmPack
from .sed import SedPack
from .tail import TailPack
from .touch import TouchPack
from .wc import WcPack

PACK_TYPES = {
    "cd": CdPack,
    "ls": LsPack,
    "pwd": PwdPack,
    "cat": CatPack,
    "echo": EchoPack,
    "wc": WcPack,
    "grep": GrepPack,
    "head": HeadPack,
    "sed": SedPack,
    "mkdir": MkdirPack,
    "rm": RmPack,
    "tail": TailPack,
    "touch": TouchPack,
}

QUESTION_MODES = {command: pack_type.modes for command, pack_type in PACK_TYPES.items()}

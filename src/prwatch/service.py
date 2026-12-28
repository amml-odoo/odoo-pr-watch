import sys
from types import ModuleType

from prwatch import launchd, systemd


def current() -> ModuleType:
    return launchd if sys.platform == "darwin" else systemd

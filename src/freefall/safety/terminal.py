"""Read an answer from the terminal without the keys typed before it.

Keys typed while an agent is typing or the user typed ahead wait in the console
input buffer. Discarding buffered input before reading avoids auto-confirming
a safety prompt.
"""

from __future__ import annotations

import sys

_MAX_DRAIN = 65536


def discard_typeahead(stream=None) -> None:
    """Discard waiting console keys before prompting on an interactive terminal."""
    stream = sys.stdin if stream is None else stream
    if stream is None or not getattr(stream, "isatty", lambda: False)():
        return
    if sys.platform == "win32":
        import msvcrt

        for _ in range(_MAX_DRAIN):
            if not msvcrt.kbhit():
                return
            msvcrt.getwch()
        raise OSError("console input kept arriving while discarding it")
    import termios

    termios.tcflush(stream.fileno(), termios.TCIFLUSH)


def ask_line(prompt: str) -> str:
    """Prompt on terminal after discarding buffered typeahead."""
    discard_typeahead()
    return input(prompt)

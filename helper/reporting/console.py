"""Console logging with ANSI colours chosen from tags in the line ([PARAM], [ERROR], ...)."""

import logging
import sys


def setup_logging(level=logging.INFO):
    """Send log records (incl. diffdb's) to stdout, like log(), so a notebook shows them in order.
    force=True replaces earlier handlers, so the cell can be re-run (e.g. to switch to logging.DEBUG)."""
    logging.basicConfig(level=level, format="[%(asctime)s] %(levelname)s - %(message)s", datefmt="%H:%M:%S",
                        stream=sys.stdout, force=True)


#===========================================================================================================
# Console lines coloured by their tag
#-----------------------------------------------------------------------------------------------------------
RESET = "\033[0m"
_BOLD, _BLACK, _WHITE = "\033[1m", "\033[30m", "\033[37m"
_GREEN, _YELLOW, _RED, _BLUE = "\033[92m", "\033[93m", "\033[91m", "\033[94m"
_BG_WHITE, _BG_GREY, _BG_RED, _BG_BLACK = "\033[47m", "\033[100m", "\033[41m", "\033[40m"

# (tags, style): the first entry with a tag in the line wins
_STYLES = (
    (("[PARAM]", "[🔰]"), f"{_BOLD}{_BLUE}{_BG_BLACK}"),
    (("[SKIP]",), f"{_BOLD}{_WHITE}{_BG_GREY}"),
    (("[START]",), f"{_BOLD}{_BLACK}{_BG_WHITE}"),
    (("[SUCCESS]",), f"{_BOLD}{_GREEN}{_BG_BLACK}"),
    (("[WARNING]",), f"{_BOLD}{_YELLOW}{_BG_BLACK}"),
    (("[ERROR]",), f"{_BOLD}{_RED}{_BG_BLACK}"),
    (("[CRITICAL]",), f"{_BOLD}{_WHITE}{_BG_RED}"),
)
_RULE = "-" * 100 + "\n"


def log(line=None, after=False, before=False):
    """Write a line to stdout, coloured by its tag; before/after add a separator rule. A [START] line gets a banner."""
    out = _RULE if before else ""
    if line:
        tag, style = next(((tags[0], style) for tags, style in _STYLES if any(t in line for t in tags)), (None, None))
        if tag == "[START]":
            out += f"\n\n\n{'=' * len(line)}\n"
        out += f"{style}{line}{RESET}\n" if style else line + "\n"
        if "[START]" in line:
            out += f"{'-' * len(line)}\n"
    if after:
        out += _RULE
    sys.stdout.write(out)
    sys.stdout.flush()

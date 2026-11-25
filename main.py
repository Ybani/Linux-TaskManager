import curses
import locale
import os
import sys

os.environ.setdefault("ESCDELAY", "25")

from ui import TaskManagerUI


def main(stdscr):
    TaskManagerUI(stdscr).run()


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        print("This tool only works on Linux (it reads /proc).")
        sys.exit(1)
    locale.setlocale(locale.LC_ALL, "")
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
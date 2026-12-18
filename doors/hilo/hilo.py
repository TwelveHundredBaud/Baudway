#!/usr/bin/env python3
"""Hi-Lo: a sample Baudway door (and a template for writing your own).

A door is any program that talks to a terminal: it prints text with ANSI
codes and reads keys from its input. Baudway Station runs it in a
pseudo-terminal and shows the screen on the C64. This one:
  - reads the player's name from DOOR.SYS (line 10), the path given as its
    argument, or from the SN_USER environment variable;
  - keeps to 40 columns (SN_COLUMNS) and 22 rows (SN_ROWS);
  - reads single keys (raw mode) and draws with colours and box lines.
"""
import os
import random
import sys
import termios
import tty

COLS = int(os.environ.get("SN_COLUMNS", "40"))
ESC = "\x1b["


def out(*parts):
    sys.stdout.write("".join(parts))
    sys.stdout.flush()


def at(row, col):
    return f"{ESC}{row};{col}H"


def color(n, bold=False):
    return f"{ESC}{'1;' if bold else '0;'}{30 + n}m"


def player() -> str:
    if len(sys.argv) > 1:
        try:
            with open(sys.argv[1], encoding="latin-1") as f:
                lines = f.read().splitlines()
            if len(lines) >= 10 and lines[9].strip():
                return lines[9].strip()
        except OSError:
            pass
    return os.environ.get("SN_USER", "player")


def key() -> str:
    ch = sys.stdin.read(1)
    if ch == "\x1b":                       # cursor keys arrive as ESC [ A..D
        return "esc"
    return ch


def frame(title):
    w = min(COLS, 40)
    out(ESC + "2J", at(1, 1), color(4, True), "┌" + "─" * (w - 2) + "┐")
    for r in range(2, 20):
        out(at(r, 1), "│", at(r, w), "│")
    out(at(20, 1), "└" + "─" * (w - 2) + "┘")
    out(at(1, (w - len(title)) // 2), color(3, True), f" {title} ")


def read_number() -> int | None:
    """Digits, DEL to fix, RETURN to finish; Q gives up."""
    text = ""
    while True:
        ch = key()
        if ch in "\r\n" and text:
            return int(text)
        if ch.lower() == "q":
            return None
        if ch in ("\x7f", "\x08") and text:
            text = text[:-1]
            out("\b \b")
        elif ch.isdigit() and len(text) < 3:
            text += ch
            out(color(7, True), ch)


def game(name):
    secret = random.randint(1, 100)
    frame("HI-LO")
    out(at(3, 3), color(7), f"Hello, {name[:20]}!")
    out(at(4, 3), "I'm thinking of a number, 1 to 100.")
    out(at(5, 3), "You have seven guesses. Q gives up.")
    for turn in range(1, 8):
        row = 6 + turn * 2
        out(at(row, 3), color(6), f"Guess {turn}: ", ESC + "K", at(row, COLS), color(4, True), "│",
            at(row, 13))
        guess = read_number()
        if guess is None:
            out(at(19, 3), color(1, True), f"Given up. It was {secret}.")
            return
        if guess == secret:
            out(at(row, 18), color(2, True), "█ Right!")
            out(at(19, 3), color(2, True), f"Got it in {turn}!")
            return
        out(at(row, 18), color(3, True), "▲ higher" if guess < secret else "▼ lower")
    out(at(19, 3), color(1, True), f"Out of guesses. It was {secret}.")


def main():
    name = player()
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setraw(fd)                          # keys one at a time, no echo
    try:
        while True:
            game(name)
            out(at(21, 1), color(7), "Again? (Y/N) ")
            while True:
                ch = key().lower()
                if ch in "yn":
                    break
            if ch == "n":
                break
        out(ESC + "0m", ESC + "2J", at(1, 1), "Thanks for playing Hi-Lo!\r\n")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


if __name__ == "__main__":
    main()

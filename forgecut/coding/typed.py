"""When each letter of the code is typed.

A sung word is typed while it is sung: its first letter comes when the word starts. The signs around it are typed in the
moments between the words. What the user changed in the code by hand keeps its time too, because the words are looked for
in the code again. All times are seconds in the file of the song."""

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from ..analysis.lyrics import plain
from ..plan.schema import CodeLine, CodeSong, SungWord

FAST = 0.045  # seconds for a sign that nobody sings
SLOWEST = 0.17  # for a letter of a word that is held for long
COMES = 0.24  # so long before its first letter the cursor is in a new line, when there is time
VISIT = 0.3  # a line without words gets the cursor only when there is this much time for it


@dataclass
class Row:
    """One line of code in the editor."""

    line: CodeLine
    times: np.ndarray  # when each letter appears
    come: float = 0.0  # when the cursor gets there
    done: float = 0.0  # when all of it is typed
    visited: bool = True
    places: dict[int, tuple[int, int]] = field(default_factory=dict)  # where each sung word is in the code


@dataclass
class Typing:
    rows: list[Row]
    at: np.ndarray  # when the cursor moves,
    row: np.ndarray  # to which line,
    column: np.ndarray  # and to which place in it

    def cursor(self, t: float) -> int:
        """The number of its last move. -1 before the first."""
        return int(np.searchsorted(self.at, t + 1e-6, side="right")) - 1


def pieces(code: str) -> list[tuple[int, int]]:
    """The words in a line of code: theNightIs has three."""
    found, start = [], None
    for n, c in enumerate(code + " "):
        if c.isalnum():
            hump = start is not None and c.isupper() and (not code[n - 1].isupper() or (n + 1 < len(code) and code[n + 1].islower()))
            digit = start is not None and c.isdigit() != code[n - 1].isdigit()
            if hump or digit:
                found.append((start, n))
                start = n
            elif start is None:
                start = n
        elif start is not None and not (c in "'’" and n + 1 < len(code) and code[n + 1].isalpha() and code[n - 1].isalpha()):
            found.append((start, n))
            start = None
    return found


def places(code: str, words: Sequence[SungWord]) -> dict[int, tuple[int, int]]:
    """Where the words of the song are in the code, in order. Words that are not there are left out."""
    parts = pieces(code)
    flat = [plain(code[a:b]) for a, b in parts]
    wanted = [plain(w.text) for w in words]
    rows, wide = len(wanted), len(flat)

    def reach(i: int, j: int) -> int:
        """How many parts, from this one, make the word. 0 when they don't."""
        text = ""
        for k in range(j, wide):
            text += flat[k]
            if text == wanted[i]:
                return k + 1 - j
            if not wanted[i].startswith(text):
                return 0
        return 0

    best, step = [[0.0] * (wide + 1) for _ in range(rows + 1)], {}
    for i in range(rows - 1, -1, -1):
        for j in range(wide - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1])
            if wanted[i] and (k := reach(i, j)) and best[i + 1][j + k] + len(wanted[i]) + 1 > best[i][j]:
                best[i][j], step[i, j] = best[i + 1][j + k] + len(wanted[i]) + 1, k
    found, i, j = {}, 0, 0
    while i < rows and j < wide:
        if (k := step.get((i, j))) and best[i][j] == best[i + 1][j + k] + len(wanted[i]) + 1:
            found[i] = (parts[j][0], parts[j + k - 1][1])
            i, j = i + 1, j + k
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return found


def _with_words(line: CodeLine, free: float, until: float) -> Row:
    """`free` is when the line before is done, and `until` when the next word is sung."""
    code, words = line.code, line.words
    times = np.full(len(code), np.nan)
    there = places(code, words)
    if not there:  # the user wrote something else: all of it, over the same time
        first, last = words[0].start, words[-1].end
        times[:] = first + (last - first) * np.arange(len(code)) / max(1, len(code))
    for i, (a, b) in there.items():
        word, many = words[i], b - a
        after = words[i + 1].start if i + 1 < len(words) else until
        long = max(0.02, min(word.end - word.start, SLOWEST * many, after - word.start - 0.01 if after > word.start else 0.02))
        times[a:b] = word.start + long * np.arange(many) / many
    runs, n = [], 0
    while n < len(code):
        if np.isnan(times[n]):
            m = n
            while m < len(code) and np.isnan(times[m]):
                m += 1
            runs.append((n, m))
            n = m
        else:
            n += 1
    for a, b in runs:
        many = b - a
        if a == 0:  # before the first word
            long = min(FAST * many, max(0.0, times[b] - free - 0.06))
            times[a:b] = times[b] - long * (many - np.arange(many)) / many
        else:
            start = times[a - 1] + 0.012
            end = times[b] if b < len(code) else max(start, until - 0.12)
            each = min(FAST, max(0.0, end - start) / (many + 1))
            times[a:b] = start + each * (np.arange(many) + 1)
    times = np.maximum.accumulate(times) if len(times) else times
    return Row(line, times, places=there)


def typed(code: CodeSong) -> Typing:
    rows: list[Row] = []
    lines, free = code.lines, code.begin + 0.35
    starts = [line.words[0].start if line.words else None for line in lines]
    following, soon = [], max(code.end, max((l.words[-1].end for l in lines if l.words), default=0) + 1)
    for start in reversed(starts):
        following.append(soon)
        soon = start if start is not None else soon
    following.reverse()
    n = 0
    while n < len(lines):
        if lines[n].words:
            row = _with_words(lines[n], free, following[n])
            rows.append(row)
            row.done = float(row.times[-1]) if len(row.times) else lines[n].words[-1].end
            first = float(row.times[0]) if len(row.times) else lines[n].words[0].start
            row.come = max(min(free + 0.02, first), first - COMES)
            free = row.done
            n += 1
            continue
        last = n
        while last < len(lines) and not lines[last].words:
            last += 1
        waits = last < len(lines)
        room = max(0.0, following[n] - free - (COMES if waits else 0.3))
        many = sum(len(l.code) for l in lines[n:last])
        slow = not rows  # what is typed before the song starts can take its time
        each = min(0.11 if slow else FAST, room / (many + 2 * (last - n) + 1))
        visited, at = room >= VISIT and each >= 0.012, free
        for line in lines[n:last]:
            if visited and line.code:
                times = at + 0.05 + each * (np.arange(len(line.code)) + 1)
                rows.append(Row(line, times, at + 0.02, float(times[-1])))
                at = float(times[-1]) + (0.12 if slow else 0.02)
            else:
                rows.append(Row(line, np.full(len(line.code), at + 0.01), at, at, False))
        free = at
        n = last
    at, row, column = [], [], []
    for number, r in enumerate(rows):
        if not r.visited or not r.line.code:
            continue
        at += [np.array([r.come]), r.times]
        row.append(np.full(len(r.times) + 1, number))
        column.append(np.arange(len(r.times) + 1))
    if not at:
        return Typing(rows, np.array([code.begin]), np.array([0]), np.array([0]))
    moves = np.maximum.accumulate(np.concatenate(at))
    return Typing(rows, moves, np.concatenate(row), np.concatenate(column))

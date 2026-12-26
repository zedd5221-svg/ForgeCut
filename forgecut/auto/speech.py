"""Finding what a speaker would cut out: filler words, repeated takes and mistakes.

Works on the words of the transcript. Every result is a range of words, first to last.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from ..analysis.result import Line, Word

SOUNDS = {"um", "umm", "ummm", "uh", "uhh", "uhm", "uhmm", "erm", "er", "hmm", "hm", "mm", "mmm", "ehm", "ahm", "ahmm"}
PHRASES = (("you", "know"), ("i", "mean"), ("like",), ("basically",), ("actually",), ("parang",), ("kumbaga",), ("bale",))
# After these, "ano" asks something: "ano ang", "ano ba". Before these it is part of a sentence: "kung ano".
ANO_ASKS = {"ang", "ba", "yung", "iyon", "yun", "ito", "to", "nga", "ka", "ko", "mo", "si", "kaya", "po", "naman", "man", "daw", "raw", "pa", "na"}
ANO_BELONGS = {"kung", "sa", "ng", "ang", "yung", "mga", "kahit", "at", "o", "si"}
# Said twice, these are a stutter. Other words can be doubled on purpose: "very very", "araw araw".
SMALL = {"the", "a", "an", "i", "and", "to", "so", "we", "it", "is", "in", "of", "but", "my", "you", "for", "if", "this", "with",
         "yung", "ang", "sa", "ng", "ako", "at", "kasi", "pero", "para", "si", "mga", "ay"}  # fmt: skip
ON_PURPOSE = {("thank", "you"), ("bye", "bye"), ("come", "on"), ("oh", "my"), ("oh", "no"), ("let's", "go"), ("wait", "wait")}
LINKS = {"and", "or", "by", "at", "nang", "na"}  # "on and on and", "step by step by"
OOPS = re.compile(
    r"\b(let me (start (over|again)|say that again|redo|repeat that|try (that )?again|do that again)|start over|cut that( out)?|cut this part|"
    r"take (two|three)|ulitin ko|uulitin ko|ulit ulit|ay mali|mali ulit|teka mali)\b"
)
END = (".", "?", "!", "…")

Kind = Literal["filler", "repeat", "mistake"]


@dataclass(frozen=True)
class Slip:
    first: int
    last: int
    kind: Kind
    reason: str


def plain(text: str) -> str:
    return re.sub(r"[^\w']", "", text.lower().replace("’", "'")).strip("'")


def quote(words: list[Word]) -> str:
    text = "".join(w.text for w in words).strip().rstrip(",.")
    return f"“{text if len(text) <= 60 else text[:57].rstrip() + '…'}”"


def find_fillers(words: list[Word], phrases: bool, tight: bool) -> list[Slip]:
    """`phrases` also looks for "you know", "like" and so on, set off by commas or pauses.
    `tight` also takes a filler that is glued to the words around it, where a cut can be heard."""
    said = [plain(w.text) for w in words]
    found, at = [], 0
    while at < len(words):
        count = 0
        if said[at] in SOUNDS or _is_filler_ano(words, said, at):
            count = 1
        elif phrases:
            count = next((len(p) for p in PHRASES if tuple(said[at : at + len(p)]) == p and _set_off(words, at, at + len(p) - 1)), 0)
        if count and (tight or _room(words, at, at + count - 1) >= 0.08):
            found.append(Slip(at, at + count - 1, "filler", f"Removed {quote(words[at : at + count])}"))
        at += count or 1
    return found


def _room(words: list[Word], first: int, last: int) -> float:
    before = words[first].start - words[first - 1].end if first else 1
    after = words[last + 1].start - words[last].end if last + 1 < len(words) else 1
    return before + after


def _set_off(words: list[Word], first: int, last: int) -> bool:
    """A comma or a pause on both sides."""
    before = first == 0 or words[first - 1].text.endswith((",", *END)) or words[first].start - words[first - 1].end >= 0.25
    after = last + 1 == len(words) or words[last].text.endswith((",", "…", "...")) or words[last + 1].start - words[last].end >= 0.25
    return before and after


def _is_filler_ano(words: list[Word], said: list[str], at: int) -> bool:
    if said[at] != "ano" or words[at].text.endswith(("?", "!")) or not _set_off(words, at, at):
        return False
    before = said[at - 1] if at else ""
    after = said[at + 1] if at + 1 < len(said) else ""
    return after not in ANO_ASKS and before not in ANO_BELONGS and after != "" and before != ""


def find_repeats(words: list[Word]) -> list[Slip]:
    """The last take is kept, because that is the one the speaker was happy with."""
    said = [plain(w.text) for w in words]
    found, at = [], 0
    while at < len(words):
        length = _repeated(words, said, at)
        if length:
            found.append(Slip(at, at + length - 1, "repeat", f"Said again after this: {quote(words[at : at + length])}"))
        at += length or 1
    return found


def find_punchlines(words: list[Word]) -> list[tuple[int, int]]:
    """A few words after a pause that end a longer story: their first and last place."""
    found, start = [], 0
    for at in range(1, len(words) + 1):
        ends = words[at - 1].text.rstrip("\"'”’)").endswith(END)
        if at < len(words) and not ends and words[at].start - words[at - 1].end < 0.45:
            continue
        before = words[start - 1] if start else None
        closes = ends or at == len(words) or words[at].start - words[at - 1].end >= 0.45
        if before and closes and at - start <= 6 and words[start].start - before.end >= 0.45:
            story = [w for w in words[max(0, start - 12) : start] if words[start].start - w.end < 8]
            if len(story) >= 6 and not (found and words[start].start - words[found[-1][1]].end < 3):
                found.append((start, at - 1))
        start = at
    return found


def _repeated(words: list[Word], said: list[str], at: int) -> int:
    """How many words from here on were dropped and then said again. 0 when there is no repeat."""
    best = 0
    for length in range(1, min(40, len(said) - at - 1) + 1):
        again = at + length
        if words[again].start - words[at].start > 30:
            break
        if said[at] != said[again] or not said[at]:
            continue
        first, second = said[at:again], said[again : again + length]
        same = next((n for n, (a, b) in enumerate(zip(said[at:], said[again:])) if a != b), len(said) - again)
        finished = words[again - 1].text.rstrip("\"'”’)").endswith(END) and not words[again - 1].text.rstrip().endswith(("...", "…"))
        gap = words[again].start - words[again - 1].end
        if length == 1:
            right = said[at] in SMALL and gap < 0.8 and not finished
        elif first == second and len(set(first)) > 1 and length <= 3:
            right = tuple(first) not in ON_PURPOSE and not finished and gap < 1.5 and not (length == 2 and LINKS & set(first))
        elif finished:  # a whole sentence; "I love my dog. I love my cat." is not a repeat
            right = length >= 4 and SequenceMatcher(None, first, second, autojunk=False).ratio() >= 0.86 and first[-1] == second[-1]
        else:
            right = same >= 3 and same >= length / 2
        if right:
            best = length
            if length > 1:
                break
    return best


def find_mistakes(lines: tuple[Line, ...]) -> list[Slip]:
    """ "Let me say that again", and the try before it when the next line starts the same way."""
    found, first = [], 0
    starts = []
    for line in lines:
        starts.append(first)
        first += len(line.words)
    for number, line in enumerate(lines):
        said = [plain(w.text) for w in line.words]
        if len(said) > 9 or not OOPS.search(" ".join(said)):
            continue
        begin = starts[number]
        if number + 1 < len(lines):
            after = [plain(w.text) for w in lines[number + 1].words]
            for back in range(1, min(3, number) + 1):
                before = [plain(w.text) for w in lines[number - back].words]
                if len(before) >= 2 and before[:2] == after[:2]:
                    begin = starts[number - back]
                    break
        last = starts[number] + len(line.words) - 1
        found.append(Slip(begin, last, "mistake", f"Mistake: {quote(list(line.words))}"))
    return found

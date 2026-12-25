"""Auto Subtitles: puts the words of the transcript on the edited video."""

import re
from collections.abc import Iterable

from ..analysis.result import Analysis
from ..captions.lines import Fits, group, spread
from ..plan.schema import Caption, Clip, Cut, Word


def make_captions(video: Iterable[Clip | Cut], found: dict[str, Analysis], look: dict, fits: Fits, most_words: int,
                  replacements: dict[str, str] | None = None, taken: tuple[Caption, ...] = ()) -> list[Caption]:  # fmt: skip
    """`taken` are captions that stay: their moments don't get another one."""
    return group([(edit, _words_in(edit, found, replacements or {}, taken)) for edit in video], look, fits, most_words)


def _words_in(edit: Clip | Cut, found: dict[str, Analysis], replacements: dict[str, str], taken: tuple[Caption, ...]) -> list[Word]:
    analysis = found.get(edit.media_id)
    if not analysis or not analysis.transcript:
        return []
    busy = [(c.start, c.end) for c in taken if c.clip_id == edit.id]
    words = []
    for word in tidy_words(analysis, replacements):
        middle = (word.start + word.end) / 2
        if edit.start <= middle < edit.end and not any(a <= middle < b for a, b in busy):
            words.append(word)
    return words


def tidy_words(analysis: Analysis, replacements: dict[str, str]) -> list[Word]:
    """Joins the pieces of a word such as "pag" and "-uusapan", and fixes words from the user's dictionary."""
    words: list[Word] = []
    for word in analysis.transcript.words:
        text = word.text.strip()
        if not text:
            continue
        start = max(word.start, words[-1].end if words else 0)
        end = max(word.end, start + 0.01)
        if words and not word.text.startswith(" ") and start - words[-1].end < 0.3:
            last = words[-1]
            words[-1] = Word(text=last.text + text, start=last.start, end=end, sure=min(last.sure, word.sure))
        else:
            words.append(Word(text=text, start=start, end=end, sure=min(1, max(0, word.sure))))
    return fix_words(words, replacements)


def fix_words(words: list[Word], replacements: dict[str, str]) -> list[Word]:
    """The user's dictionary: "forge cut" becomes "ForgeCut". Commas and question marks around it stay."""
    if not replacements:
        return words
    rules = {tuple(_bare(w) for w in wrong.split()): right.split() for wrong, right in replacements.items() if wrong.strip() and right.strip()}
    longest = max(map(len, rules), default=0)
    fixed, at = [], 0
    bare = [_bare(w.text) for w in words]
    while at < len(words):
        count = next((n for n in range(min(longest, len(words) - at), 0, -1) if tuple(bare[at : at + n]) in rules), 0)
        if not count:
            fixed.append(words[at])
            at += 1
            continue
        old, new = words[at : at + count], list(rules[tuple(bare[at : at + count])])
        new[0] = re.match(r"\W*", old[0].text).group() + new[0]
        new[-1] += re.search(r"\W*$", old[-1].text).group()
        fixed += spread(new, old[0].start, old[-1].end)
        at += count
    return fixed


def _bare(text: str) -> str:
    return re.sub(r"^\W+|\W+$", "", text).lower()

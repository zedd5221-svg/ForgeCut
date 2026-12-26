"""Turns the words of a song into lines of code. Chance decides, but it listens to the words: a line that starts with
"if" becomes an `if`, an "oh oh" a comment, and what is said, printed."""

import random
import re
from collections.abc import Sequence
from dataclasses import dataclass

from ..analysis.lyrics import plain
from ..plan.schema import CodeLine, SungWord
from .languages import LANGUAGES, PLACE, Form, Language

MOST_WORDS, MOST_LETTERS = 5, 25  # in one line of code
GAP = 3.2  # seconds without a word: the code goes on by itself, on the beat
BREATH = 0.55  # a pause this long ends a line
SOUNDS = {"oh", "ooh", "oooh", "ohh", "ah", "aah", "ahh", "yeah", "yea", "ye", "hey", "whoa", "woah", "wo", "la", "na", "da", "doo", "du", "uh", "huh", "mm", "mmm", "hmm", "ay", "ayy", "eh", "woo", "wooh", "hoo", "ha", "haha", "oo", "ohoh"}  # fmt: skip
SAID = {"say", "said", "tell", "told", "call", "calling", "sing", "singing", "scream", "shout", "whisper", "talk", "speak", "hear", "listen", "write", "sabihin", "sabi", "awit", "kanta"}
WAITING = {"wait", "waiting", "hold", "stay", "still", "until", "forever", "always", "hintay", "hanggang", "lagi"}
LOST = {"gone", "lost", "lose", "broken", "break", "cry", "tears", "hurt", "pain", "die", "dead", "never", "alone", "lonely", "goodbye", "leave", "left", "sorry", "wala", "iiwan", "sakit", "masakit", "luha", "paalam", "pay", "price", "wrong", "fall", "falling", "burn", "fire", "cold", "scared", "hate", "miss"}  # fmt: skip
SHOWS = ("print", "console", "println", "echo", "write", "cout", "log")
STOPS = ("throw", "raise", "panic", "error", "drop", "delete", "kill", "rm")
WAITS = ("await", "defer", "while", "sleep", "ssh")
SMALL = {"the", "and", "that", "this", "with", "will", "from", "your", "they", "them", "were", "have", "been", "just", "when", "what", "then", "than", "into", "tell", "like", "ang", "mga", "nang", "kung", "para"}  # too plain for an error
NOTES = {  # what an error says. {w} is a word of the line
    True: ("'{w}' was never handled", "cannot undo '{w}'", "too much '{w}'", "'{w}' may hurt", "no way back from '{w}'", "'{w}' is out of reach", "warning: '{w}' again"),
    False: ("'{w}' is not a constant", "'{w}' has no limit", "'{w}' is never used up", "cannot forget '{w}'", "'{w}' is everything", "did you mean '{w}'?", "'{w}' runs forever", "unexpected '{w}'"),
}
MUSIC = ("beat", "drop", "bass", "loop", "play", "next", "again", "louder", "pulse", "echo", "kick", "wave", "tempo", "flow", "rise", "night", "lights", "move")


@dataclass(frozen=True)
class Phrase:
    """The words of one line of code. `sung` is False for words that were made up where nobody sings."""

    words: tuple[SungWord, ...]
    last: bool = False  # the line of the song ends here
    sung: bool = True

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end

    @property
    def plain(self) -> list[str]:
        return [plain(w.text) for w in self.words]


def phrases(lines: Sequence[Sequence[SungWord]]) -> list[Phrase]:
    """Lines of a song in short pieces, broken where the singer breathes."""
    done = []
    for line in lines:
        words, pieces = [w for w in line if plain(w.text)], []
        while words:
            sounds = next((n for n, w in enumerate(words) if plain(w.text) not in SOUNDS), len(words))
            if sounds == len(words) or sounds > 1:  # "oh oh oh" stays together
                pieces.append(tuple(words[: min(sounds, 8)]))
                words = words[min(sounds, 8) :]
                continue
            most, letters = 0, 0
            while most < len(words) and most < MOST_WORDS and (most == 0 or letters + len(words[most].text) <= MOST_LETTERS):
                letters += len(words[most].text)
                most += 1
            cut = most
            for n in range(1, min(most + 1, len(words))):  # a breath or a comma comes first
                if words[n].start - words[n - 1].end >= BREATH or words[n - 1].text.rstrip().endswith((",", ";", ".", "!", "?", "—")) and n > 1:
                    cut = n
                    break
            else:
                left = len(words) - most
                if 0 < left < 2 and most > 3:  # no word alone at the end
                    cut = most - 1
                elif left and len(words) <= 2 * most and len(words) > 3:
                    cut = min(most, (len(words) + 1) // 2)
            pieces.append(tuple(words[:cut]))
            words = words[cut:]
        done += [Phrase(piece, n == len(pieces) - 1) for n, piece in enumerate(pieces)]
    return sorted(done, key=lambda p: p.start)


def by_beat(beats: Sequence[float], start: float, end: float, chance: random.Random, words: Sequence[str] = MUSIC) -> list[Phrase]:
    """Made-up words where nobody sings, one on each beat, four in a line."""
    here, done, bag = [b for b in beats if start <= b < end - 0.15], [], []
    if len(here) < 2:
        return []
    gap = (here[-1] - here[0]) / (len(here) - 1)
    each = max(1, round(0.42 / gap))  # a very fast song has a word on every second beat
    here = here[::each]
    for n in range(0, len(here), 4):
        group = here[n : n + 4]
        if len(group) < 2:
            break
        if len(bag) < 4:
            bag = [*bag, *chance.sample(list(words), len(words))]
        made = tuple(SungWord(text=bag.pop(0), start=b, end=min(b + gap * each * 0.7, end)) for b in group)
        done.append(Phrase(made, True, False))
    return done


def named(words: Sequence[str], case: str) -> str:
    """Words as one name. A name can't start with a number, and has no signs."""
    parts = [re.sub(r"[^\w]|_", "", w, flags=re.UNICODE) for w in words]
    parts = [p for p in parts if p]
    if not parts:
        return "x"
    if case in ("snake", "kebab"):
        name = ("_" if case == "snake" else "-").join(p.lower() for p in parts)
    else:
        name = "".join(p[:1].upper() + p[1:].lower() if p.upper() != p or len(p) == 1 or case else p for p in parts)
        name = name[:1].lower() + name[1:] if case == "camel" else name
    return "_" + name if name[0].isdigit() else name


def text_of(words: Sequence[str]) -> str:
    return " ".join(w.strip().strip("\"“”") for w in words)


def _shared(many: int, places: list[str], chance: random.Random) -> list[int]:
    """How many words each place gets. Texts take more than names."""
    sizes = [1] * len(places)
    for _ in range(many - len(places)):
        weight = [{"s": 3.0, "t": 4.0, "f": 1.3, "C": 0.7, "v": 0.8}[p] / (n * n if p not in "st" else n) for p, n in zip(places, sizes)]
        sizes[chance.choices(range(len(places)), weight)[0]] += 1
    return sizes


def filled(form: Form, words: Sequence[str], language: Language, chance: random.Random) -> str:
    """The form with these words in it."""
    words = list(words)[1:] if form.first else list(words)
    sizes, at = iter(_shared(len(words), form.places, chance)), 0
    q = language.quote

    def put(m: re.Match) -> str:
        nonlocal at
        some = words[at : at + next(sizes)]
        at += len(some)
        kind = m[1]
        if kind == "s":
            return q + text_of(some).replace(q, "’").strip(",.;") + q
        if kind == "t":
            return text_of(some).replace("<", "").replace(">", "").strip(",;")
        name = named(some, "pascal" if kind == "C" else language.case if kind == "f" or language.case != "pascal" else "camel")
        return f"{name}Now" if name in language.words and language.case in ("camel", "pascal") else f"{name}_now" if name in language.words and language.case == "snake" else name

    return PLACE.sub(put, form.code).replace("{v2}", "").replace("</>", "")


def _fits(form: Form, phrase: Phrase, depth: int) -> bool:
    many = len(phrase.words)
    if form.least > many or (form.first and phrase.plain[0] != form.first):
        return False
    if not any(p in "st" for p in form.places) and many - bool(form.first) > 2 * len(form.places) + 1:
        return False  # names of many words can't be read
    if form.close is not None and depth >= 3:
        return False
    return True


def _weight(form: Form, phrase: Phrase, used: dict[str, int], last: str) -> float:
    """How much this form suits these words."""
    words, code = set(phrase.plain), form.code.lower()
    much = 1.0 / (1 + used.get(form.code, 0)) ** 2
    if form.first:
        much *= 9
    if form.code == last:
        much *= 0.05
    if any(k in code for k in SHOWS):
        much *= 4 if words & SAID else 0.6
    if any(k in code for k in STOPS):
        much *= 4 if words & LOST else 0.25
    if any(k in code for k in WAITS):
        much *= 3 if words & WAITING else 0.8
    if form.close is not None:
        much *= 0.9
    return much


def as_comment(text: str, language: Language) -> str:
    before, after = language.comment
    return f"{before}{text}{after}"


def write(parts: Sequence[Phrase], language_id: str, chance: random.Random, extras: float = 0.5, title: str = "", maker: str = "", begin: float = 0.0) -> list[CodeLine]:
    """The code of these phrases. `extras` says how often the editor shows something beside a line."""
    language = LANGUAGES[language_id]
    lines: list[CodeLine] = []
    blocks: list[tuple[str, int]] = []  # what closes them, and how many lines they still get
    used: dict[str, int] = {}
    own = random.Random(chance.random())  # so another title doesn't change the lines after it
    last, since, fill = "", 9, [f for f in language.fill if "{maker}" not in f or maker]
    room = parts[0].start - begin if parts else 0

    def close(all_of_them: bool = False) -> None:
        closed = False
        while blocks and (all_of_them or blocks[-1][1] <= 0):
            end, _ = blocks.pop()
            if end:
                lines.append(CodeLine(code=end, depth=len(blocks)))
            closed = True
            if blocks:
                blocks[-1] = (blocks[-1][0], blocks[-1][1] - 1)
        if closed and not blocks:
            lines.append(CodeLine())

    if room > 0.8:  # something is typed before the singing starts
        for row in own.sample(fill, min(len(fill), 1 if room < 2.2 else 2)):
            lines.append(CodeLine(code=row.replace("{title}", title or "song").replace("{maker}", maker)[:200]))
        lines.append(CodeLine())
    for number, phrase in enumerate(parts):
        texts, words = [w.text for w in phrase.words], phrase.plain
        before = parts[number - 1] if number else None
        if before and phrase.start - before.end > GAP:
            close(True)
        else:
            close()
        depth = len(blocks)
        extra = note = ""
        if all(w in SOUNDS for w in words):
            code, closer = as_comment(text_of(texts).strip(",.") + chance.choice(("...", "", "!", " ~")), language), None
        else:
            able = [f for f in language.forms if _fits(f, phrase, depth)]
            late = number >= len(parts) - 1
            able = [f for f in able if f.close is None or not late] or able
            if able:
                form = chance.choices(able, [_weight(f, phrase, used, last) for f in able])[0]
                code, closer, last = filled(form, texts, language, chance), form.close, form.code
                used[form.code] = used.get(form.code, 0) + 1
            else:
                code, closer = as_comment(text_of(texts), language), None
            if since >= 2 and chance.random() < extras * 0.62:
                extra = chance.choices(("error", "suggest", "ghost", "select"), (3.0 if set(words) & LOST else 1.4, 1.6 if phrase.end - phrase.start > 0.7 else 0.2, 1.0, 0.8))[0]
                if extra == "error":
                    longest = max((w for w in texts if plain(w) not in SOUNDS), key=lambda w: (plain(w) not in SMALL, len(plain(w))), default=texts[-1])
                    note = chance.choice(NOTES[bool(set(words) & LOST)]).replace("{w}", longest.strip(" ,.!?;:\"'")[:24].lower())
        since = 0 if extra else since + 1
        lines.append(CodeLine(code=code[:200], depth=depth, words=phrase.words, extra=extra, note=note[:60]))
        if blocks:
            blocks[-1] = (blocks[-1][0], blocks[-1][1] - 1)
        if closer is not None:
            blocks.append((closer, chance.choice((1, 2, 2, 3))))
        elif not blocks and phrase.last and chance.random() < 0.3:
            lines.append(CodeLine())
    close(True)
    while lines and not lines[-1].code:
        lines.pop()
    return lines


def rewritten(line: CodeLine, language_id: str, chance: random.Random) -> CodeLine:
    """The same words in another line of code. What it opened stays open."""
    language, phrase = LANGUAGES[language_id], Phrase(line.words)
    if not line.words:
        return line
    opens = any(f.close is not None and _like(f, line.code) for f in language.forms)
    able = [f for f in language.forms if _fits(f, phrase, 0) and (f.close is not None) == opens] or [f for f in language.forms if _fits(f, phrase, 0) and f.close is None]
    for _ in range(12):
        code = filled(chance.choice(able), [w.text for w in line.words], language, chance) if able else as_comment(text_of([w.text for w in line.words]), language)
        if code != line.code:
            return replace_code(line, code)
    return line


def _like(form: Form, code: str) -> bool:
    return code.rstrip()[-1:] == form.code[-1:] and code.rstrip().endswith((":", "{", "[", "do", "then", ">", "(")) if code.strip() else False


def replace_code(line: CodeLine, code: str) -> CodeLine:
    return line.model_copy(update={"code": code[:200]})

"""The texts of a post: three titles, a caption and hashtags, in the language of the video. From an AI service, or from the words of the video alone."""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, ValidationError

from ..ai.choice import Choice
from ..ai.usage import Usage
from ..ai.writing import LONGEST, POST, write
from ..ai.writing import Post as Written
from ..analysis.result import Analysis
from ..auto.best import GREETING, STRONG, _opening, _score
from ..auto.speech import plain
from ..captions.transcript import spoken_words
from ..plan.brand import apart
from ..plan.schema import EditPlan
from .shorts import ENDS, QUESTIONS, shorten

TITLE = 70  # letters
COMMON = frozenset(
    """a about after again all also am an and any are as at back be because been before being but by came can come could did do does doing done down each even every for from get gets getting give go goes going gone gonna got had
    has have he her here hers him his how i if in into is it its just kind know let like little lot made make makes many may maybe me mean might more most much must my need never new no not now of off okay on once one only or other our
    out over own people put really right said same saw say see she should so some something still such take than that the their them then there these they thing things think this those three through time to today too try two under up us use used very
    already always anyone anything away best better big both bring called channel comes different easy else enough ever everybody everyone everything far few first find good great guys happen happened hello help here's hey hold important keep last
    later least left less long look looking lost lots maybe myself next nobody nothing often part place quite ready rest second show simple small someone something sometimes somewhere soon started stop sure tell ten thank thanks took tried turn until
    video videos wait watch week welcome whatever whole without wrong yourself
    want was way we well went were what when where which while who why will with would yeah yes yet you your i'm i've i'll it's that's there's don't didn't can't won't isn't you're you'll they're we're let's
    ako akin aking ang ano at ay ba bago bakit bang basta bawat bilang dahil dahilan dapat dati din dito diyan doon eh gusto habang hanggang hindi ikaw ilan inyo ito iyan iyo iyon isa isang ka kahit kami kanila kanilang kanya kanyang kapag karamihan kasi kaya kayo
    ko kong kung lahat lamang lang mag maging mas may mayroon meron mga mo mong muna na nag naging nakita nang naman namin nasa natin ng nga ngayon ni nila nito niya niyo nung oo o pa paano pag pala para parang pero po pwede rin saan sabi sa sana si sila sino siya
    siyempre sobrang sya talaga tapos tayo tulad una upang wala walang yan yung yun kapag niyang kong ating""".split()
)
WIDE = {"tl": ("pinoy", "philippines")}  # hashtags that fit every video in this language


class Post(BaseModel):
    """What the window shows. The user can change all of it, and the project remembers it."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    titles: tuple[str, ...] = ()
    caption: str = ""
    hashtags: tuple[str, ...] = ()
    by_ai: bool = False


@dataclass(frozen=True)
class About:
    """What is known of the video: its words in the order in which they are heard, or what the user wrote about it."""

    text: str = ""
    sentences: tuple[str, ...] = ()
    language: str = ""
    note: str = ""

    def __bool__(self) -> bool:
        return bool(self.text.strip() or self.note.strip())


def about(plan: EditPlan, found: dict[str, Analysis | None], fix: Callable[[str], str] = lambda text: text, note: str = "") -> About:
    """Only words that are heard in the finished video."""
    texts = {m: f.transcript for m, f in found.items() if f and f.transcript}
    spoken = [w for w in spoken_words(apart(plan)[0], lambda m: texts[m].words if m in texts else [], fix) if w.on]
    languages = Counter(texts[m].language for m in {e.media_id for e in plan.video} if m in texts and texts[m].lines)
    sentences, now, last = [], [], None
    for word in spoken:
        if last and now and (last.text.rstrip("\"'”’)").endswith(ENDS) or word.start - last.end > 1.5 and word.edit_id == last.edit_id):
            sentences.append(" ".join(now))
            now = []
        now.append(word.text.strip())
        last = word
    sentences += [" ".join(now)] if now else []
    return About(" ".join(w.text.strip() for w in spoken), tuple(sentences), languages.most_common(1)[0][0] if languages else "", " ".join(note.split())[:600])


# Without an AI


@dataclass(frozen=True)
class _Said:
    """So the rules of `auto/best.py` can judge a sentence."""

    text: str
    words: tuple
    start: float = 0.0
    end: float = 1.0


@dataclass(frozen=True)
class _Word:
    text: str
    sure: float = 0.9


def own_words(video: About) -> Post:
    """The strongest lines of the speaker as titles. Nothing is made up, so they are as good as what was said."""
    sentences = [s for s in dict.fromkeys(video.sentences) if len(s.split()) >= 3 and not GREETING.match(s.lower())] or [s for s in dict.fromkeys(video.sentences) if s]
    if video.note and not sentences:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", video.note) if s.strip()]
    if not sentences:
        return Post()
    said = {s: _Said(s, tuple(_Word(w) for w in s.split())) for s in sentences}
    topics = keywords(video)
    names = {t for t, _ in topics[:6]}

    def worth(s: str) -> float:
        count = len(s.split())
        about_it = sum(plain(w) in names for w in s.split()) / count
        return _score(said[s]) + 0.5 * _opening(said[s]) + about_it - (0.5 if len(s) > TITLE else 0) - (0.4 if count < 4 else 0)

    ranked, titles = sorted(sentences, key=worth, reverse=True), []
    question = next((s for s in ranked if s.rstrip().endswith("?") or plain(s.split()[0]) in QUESTIONS and len(s.split()) <= 12), None)
    for one in (*ranked[:1], *([question] if question else []), *ranked[1:]):
        title = shorten(one, TITLE)
        if title.lower() not in (t.lower() for t in titles):
            titles.append(title)
    if len(titles) < 3 and topics:  # little was said
        subject = " + ".join(t.capitalize() for t, _ in topics[:2])
        titles += [t for t in (subject, f"{topics[0][0].capitalize()}!") if t.lower() not in (x.lower() for x in titles)]
    first = {s: n for n, s in enumerate(sentences)}
    caption = " ".join(_ended(s) for s in sorted((s for s in ranked[:4] if len(s) <= 180), key=first.get)[:2]) or _ended(shorten(ranked[0], 180))
    return Post(titles=tuple(titles[:3]), caption=caption, hashtags=tuple(tags([t for t, _ in topics[:7]] + list(WIDE.get(video.language, ())))))


def keywords(video: About) -> list[tuple[str, float]]:
    """What the video is about: words that come again, and long or capital ones."""
    words = [w for w in (re.sub(r"^\W+|\W+$", "", w) for w in f"{video.text} {video.note}".split()) if w]
    starts = {re.sub(r"^\W+|\W+$", "", s.split()[0]) for s in video.sentences if s}
    counts, names = Counter(), Counter()
    for word in words:
        low = plain(word)
        if len(low) < 4 or low in COMMON or low.isdigit() or low in STRONG and low not in ("free", "money", "love"):
            continue
        counts[low] += 1
        names[low] += word[:1].isupper() and word not in starts
    scores = {w: n + 0.6 * bool(names[w]) + min(1.0, len(w) / 12) for w, n in counts.items()}
    return sorted(scores.items(), key=lambda p: -p[1])[:12]


def tags(words) -> list[str]:
    """As hashtags: no spaces, no signs, none twice."""
    done = []
    for word in words:
        tag = re.sub(r"[^\w]", "", word.replace("-", "").replace(" ", ""), flags=re.UNICODE).strip("_")[:40]
        if tag and not tag.isdigit() and tag.lower() not in (d.lower() for d in done):
            done.append(tag)
    return done


def _ended(text: str) -> str:
    text = text.strip()
    return text[:1].upper() + text[1:] + ("" if text.endswith(ENDS) else ".")


# With an AI


def sent(video: About) -> str:
    """Everything that the AI gets. No file names."""
    parts = [f"Language of the video: {video.language or 'not known'}"]
    if video.note:
        parts.append(f"The user says about it: {video.note}")
    if video.text:
        parts.append(f"What is said in the finished video:\n{video.text[:LONGEST]}")
    return "\n\n".join(parts)


def by_ai(choice: Choice, video: About, usage: Usage, progress=lambda *_: None, stopped=lambda: False) -> tuple[Post, int]:
    """Raises AIError. For a background thread."""
    done, tokens = write(choice, POST, sent(video), Written, usage, progress, stopped)
    titles = [" ".join(t.split())[:120] for t in done.titles if t.strip()]
    return Post(titles=tuple(titles[:3]), caption=done.caption.strip()[:2200], hashtags=tuple(tags(t.lstrip("#") for t in done.hashtags)[:12]), by_ai=True), tokens


def saved(extra: dict) -> Post:
    """The one that the project remembers."""
    try:
        return Post.model_validate(extra.get("post") or {})
    except ValidationError:
        return Post()

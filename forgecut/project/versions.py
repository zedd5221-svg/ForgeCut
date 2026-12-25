"""Named versions of the edit, kept in the project file. One is saved by itself before every
Auto Edit and every AI edit, so there is always a way back."""

import json
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property

from ..plan.schema import EditPlan, new_id

MOST_AUTO = 20  # the ones the user named are never thrown away


@dataclass(frozen=True)
class Version:
    name: str
    plan: EditPlan
    auto: bool = False
    when: datetime = field(default_factory=lambda: datetime.now().replace(microsecond=0))
    id: str = field(default_factory=new_id)

    @cached_property
    def packed(self) -> bytes:
        """For the file. Remembered, because a version never changes."""
        return zlib.compress(self.plan.model_dump_json().encode(), 6)

    @classmethod
    def unpack(cls, id: str, name: str, when: str, auto: int, packed: bytes) -> "Version":
        version = cls(name, EditPlan.model_validate(json.loads(zlib.decompress(packed))), bool(auto), datetime.fromisoformat(when), id)
        version.__dict__["packed"] = packed
        return version


def added(versions: list[Version], new: Version) -> list[Version]:
    """The newest first. An automatic one that is the same as the last is not needed twice."""
    if new.auto and any(v.plan == new.plan for v in versions):
        return versions
    kept = [new, *versions]
    old = [v for v in kept if v.auto][MOST_AUTO:]
    return [v for v in kept if v not in old]

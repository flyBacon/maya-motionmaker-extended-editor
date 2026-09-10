"""Maya/Qt-free inclusive Clip layout proposals. No scene writes."""
from dataclasses import dataclass, replace
import math


@dataclass(frozen=True)
class LayoutClip:
    record_id: str
    name: str
    character: str
    generator: str
    action_style: str
    start: float
    end: float


class TimelineLayoutPlan:
    def __init__(self, clips, context):
        self.original = {c.record_id: c for c in clips}
        if len(self.original) != len(clips):
            raise ValueError("Duplicate Clip identity")
        self.context = float(context)
        self.clips = dict(self.original)
        self.validate_numbers()

    def validate_numbers(self):
        if not math.isfinite(self.context) or self.context < 0:
            raise ValueError("Invalid context")
        for c in self.clips.values():
            if not all(map(math.isfinite, (c.start, c.end))) or c.end < c.start:
                raise ValueError("Invalid frame range: " + c.name)

    def reset(self):
        self.clips = dict(self.original)

    def reserved(self, clip):
        return clip.start - self.context, clip.end + self.context

    @property
    def moved(self):
        return [c for key, c in self.clips.items() if key in self.original
                and (c.start, c.end) != (self.original[key].start, self.original[key].end)]

    @property
    def added(self):
        return [c for k, c in self.clips.items() if k not in self.original]

    @property
    def deleted(self):
        return [c for k, c in self.original.items() if k not in self.clips]

    @property
    def renamed(self):
        return [c for k, c in self.clips.items() if k in self.original and c.name != self.original[k].name]

    @property
    def dirty(self):
        return self.clips != self.original

    def rename(self, key, name):
        name = name.strip()
        if not name:
            raise ValueError('Clip name cannot be empty.')
        self.clips[key] = replace(self.clips[key], name=name)

    def delete(self, ids):
        for key in ids:
            self.clips.pop(key, None)


    def conflicts(self):
        self.validate_numbers()
        result = set()
        furthest = {}
        for c in sorted(self.clips.values(), key=lambda c: c.start):
            start, end = self.reserved(c)
            previous = furthest.get(c.character)
            if previous and start <= previous[0]:
                result.update((c.record_id, previous[1]))
            if not previous or end > previous[0]:
                furthest[c.character] = (end, c.record_id)
        return result

    def move(self, ids, delta):
        if not math.isfinite(delta):
            raise ValueError("Invalid move")
        for key in ids:
            c = self.clips[key]
            self.clips[key] = replace(c, start=c.start + delta, end=c.end + delta)

    def snap_delta(self, ids, delta, tolerance=5, gap=0):
        ids = set(ids)
        best, guide = float('inf'), None
        for key in sorted(ids):
            c = self.clips[key]
            left, right = self.reserved(c)
            for other in self.clips.values():
                if other.record_id in ids or c.character != other.character:
                    continue
                a, b = self.reserved(other)
                for adjustment, edge in ((b + 1 + gap - left - delta, b + 1 + gap),
                                         (a - 1 - gap - right - delta, a - 1 - gap)):
                    if abs(adjustment) <= tolerance and abs(adjustment) < abs(best):
                        best, guide = adjustment, edge
        if guide is not None:
            return delta + best, guide
        anchor = self.clips[sorted(ids)[0]].start
        return round(anchor + delta) - anchor, None

    def compact(self, ids=None, order='timeline', gap=0):
        ids = set(self.clips if ids is None else ids)
        if gap < 0:
            raise ValueError("Gap must be nonnegative")
        for character in sorted({self.clips[k].character for k in ids}):
            clips = [self.clips[k] for k in ids if self.clips[k].character == character]
            anchor = min(c.start for c in clips)
            key = (lambda c: (c.name.casefold(), c.start)) if order == 'name' else lambda c: (c.start, c.name)
            for c in sorted(clips, key=key):
                length = c.end - c.start
                self.clips[c.record_id] = replace(c, start=anchor, end=anchor + length)
                anchor += length + 2 * self.context + 1 + gap


def intersects(a, b):
    return a[0] <= b[1] and b[0] <= a[1]

"""Seeded long-horizon histories: what an agent is told, what it is asked, and what the right answer is.

Every step has a query. Some steps also bring a new memory, and some queries are probes with a known answer.
Facts change over time, so most of them have outdated versions. Three in ten questions about facts are
paraphrased: they do not contain the name of the attribute.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np

from chronos_pager.pages import Key, fact_key
from chronos_pager.rng import rng

WRITE_RATE: Final = 0.6
FACT_SHARE: Final = 0.4
RESTATE_SHARE: Final = 0.25
PROBE_RATE: Final = 0.25
FACT_PROBES: Final = 0.7
PARAPHRASED: Final = 0.3


@dataclass(frozen=True, slots=True)
class Memory:
    """Something the agent is told."""

    text: str
    kind: str
    entity: str
    attribute: str
    value: str
    others: tuple[str, ...] = ()

    @property
    def key(self) -> Key:
        return fact_key(self.entity, self.attribute)


@dataclass(frozen=True, slots=True)
class Probe:
    """A question with its answer: the latest value, the steps that stated it, and the values it replaced."""

    key: Key
    gold: str
    gold_steps: tuple[int, ...]
    former: frozenset[str]


@dataclass(frozen=True, slots=True)
class Step:
    t: int
    query: str
    memory: Memory | None = None
    probe: Probe | None = None


@dataclass(frozen=True, slots=True)
class Attribute:
    """A kind of fact, with its values, a direct question and one that avoids the attribute's name."""

    name: str
    values: tuple[str, ...]
    statement: str
    question: str
    paraphrase: str


@dataclass(frozen=True, slots=True)
class Domain:
    entities: tuple[str, ...]
    attributes: tuple[Attribute, ...]
    event: str
    event_attribute: str
    event_question: str
    partners: tuple[str, ...]
    places: tuple[str, ...]
    chatter: tuple[str, ...]


def _numbers(low: int, high: int, step: int, unit: str) -> tuple[str, ...]:
    return tuple(f"{n} {unit}" for n in range(low, high, step))


PEOPLE: Final = (
    "Ana",
    "Bo",
    "Cyrus",
    "Dalia",
    "Emil",
    "Farah",
    "Goran",
    "Hana",
    "Ivo",
    "Jun",
    "Kofi",
    "Lena",
)
PLACES: Final = tuple(
    f"{a} {b}"
    for a in ("old", "north", "green", "stone", "river", "corner", "quiet", "glass")
    for b in ("cafe", "library", "station", "market", "garden", "museum", "harbour", "bakery")
)

DOMAINS: Final[dict[str, Domain]] = {
    "assistant": Domain(
        PEOPLE,
        (
            Attribute(
                "favourite tea",
                ("sencha", "oolong", "mint", "rooibos", "assam", "chai", "jasmine", "matcha"),
                "{e}'s favourite tea is {v}.",
                "What is {e}'s favourite tea?",
                "What should I pour for {e}?",
            ),
            Attribute(
                "home city",
                ("Lyon", "Porto", "Ghent", "Turin", "Malmo", "Bergen", "Graz", "Leeds"),
                "{e}'s home city is {v}.",
                "Which city is {e}'s home?",
                "Where does {e} live now?",
            ),
            Attribute(
                "gym day",
                ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
                "{e}'s gym day is {v}.",
                "Which day is {e}'s gym day?",
                "When does {e} work out?",
            ),
            Attribute(
                "phone brand",
                ("Nokia", "Fairphone", "Motorola", "Sony", "Pixel", "Oppo"),
                "{e}'s phone brand is {v}.",
                "What phone brand does {e} have?",
                "Which mobile is {e} carrying?",
            ),
            Attribute(
                "diet",
                ("vegan", "vegetarian", "pescatarian", "gluten free", "halal", "kosher"),
                "{e}'s diet is {v}.",
                "What is {e}'s diet?",
                "What can {e} eat?",
            ),
        ),
        "{e} met {p} at the {v}.",
        "last meeting with {p}",
        "Where did {e} last meet {p}?",
        PEOPLE,
        PLACES,
        (
            "How is {e} doing?",
            "Remind me about {e}.",
            "Tell {e} I said hello.",
            "Good morning!",
            "Any news today?",
        ),
    ),
    "tracker": Domain(
        tuple(f"task {n}" for n in range(1, 25)),
        (
            Attribute(
                "status",
                ("open", "in progress", "blocked", "in review", "done", "reopened"),
                "The status of {e} is {v}.",
                "What is the status of {e}?",
                "How far along is {e}?",
            ),
            Attribute(
                "owner",
                PEOPLE,
                "The owner of {e} is {v}.",
                "Who is the owner of {e}?",
                "Who works on {e}?",
            ),
            Attribute(
                "deadline",
                tuple(f"{m} {d}" for m in ("March", "April", "May", "June") for d in range(1, 29, 3)),
                "The deadline of {e} is {v}.",
                "What is the deadline of {e}?",
                "When must {e} be finished?",
            ),
        ),
        "{p} left a note on {e} about the {v}.",
        "last note by {p}",
        "What was {p}'s last note on {e} about?",
        PEOPLE,
        tuple(
            f"{a} {b}"
            for a in ("login", "export", "search", "billing", "upload", "email", "cache", "mobile")
            for b in ("timeout", "layout", "crash", "test", "copy", "rollback", "migration", "warning")
        ),
        ("What else is there on {e}?", "Let us discuss {e}.", "Close the board.", "Start the stand-up."),
    ),
    "research": Domain(
        tuple(f"sample {a}{n}" for a in "ABCD" for n in range(1, 6)),
        (
            Attribute(
                "density",
                _numbers(1010, 9000, 37, "kg per cubic metre"),
                "The density of {e} is {v}.",
                "What is the density of {e}?",
                "How heavy is {e} for its size?",
            ),
            Attribute(
                "melting point",
                _numbers(210, 1900, 13, "kelvin"),
                "The melting point of {e} is {v}.",
                "What is the melting point of {e}?",
                "When does {e} turn liquid?",
            ),
            Attribute(
                "purity",
                tuple(f"{n / 10} percent" for n in range(800, 1000, 3)),
                "The purity of {e} is {v}.",
                "What is the purity of {e}?",
                "How clean is {e}?",
            ),
        ),
        "{p} examined {e} with the {v}.",
        "last examination by {p}",
        "What did {p} last examine {e} with?",
        PEOPLE,
        tuple(
            f"{a} {b}"
            for a in ("small", "new", "infrared", "electron", "portable", "cold", "manual", "spare")
            for b in ("microscope", "furnace", "scale", "laser", "probe", "camera", "press", "filter")
        ),
        (
            "What do we know about {e}?",
            "Put {e} back on the shelf.",
            "Clean the bench.",
            "Print the protocol.",
        ),
    ),
}


class _Story:
    """The state behind one history."""

    def __init__(self, domain: Domain, gen: np.random.Generator) -> None:
        self.domain = domain
        self.gen = gen
        self.truth: dict[Key, list[tuple[str, int]]] = {}
        self.questions: dict[Key, tuple[str, str]] = {}
        weights = 1.0 / np.arange(1, len(domain.entities) + 1) ** 0.7
        self._weights = weights / weights.sum()

    def pick(self, options: Sequence[str]) -> str:
        return options[int(self.gen.integers(len(options)))]

    def entity(self) -> str:
        """Some entities come up more often than others."""
        return self.domain.entities[int(self.gen.choice(len(self.domain.entities), p=self._weights))]

    def fact(self, entity: str) -> Memory:
        attribute = self.domain.attributes[int(self.gen.integers(len(self.domain.attributes)))]
        key = fact_key(entity, attribute.name)
        past = self.truth.get(key)
        if past and self.gen.random() < RESTATE_SHARE:
            value = past[-1][0]
        else:
            value = self.pick([v for v in attribute.values if not past or v != past[-1][0]])
        self.questions[key] = attribute.question.format(e=entity), attribute.paraphrase.format(e=entity)
        return Memory(attribute.statement.format(e=entity, v=value), "fact", entity, attribute.name, value)

    def event(self, entity: str) -> Memory:
        partner = self.pick([p for p in self.domain.partners if p != entity])
        place = self.pick(self.domain.places)
        memory = Memory(
            self.domain.event.format(e=entity, p=partner, v=place),
            "event",
            entity,
            self.domain.event_attribute.format(p=partner),
            place,
            (partner,),
        )
        question = self.domain.event_question.format(e=entity, p=partner)
        self.questions[memory.key] = question, question
        return memory

    def probe(self, memory_is_fact: bool) -> tuple[str, Probe] | None:
        """A question about something told before; recent things are not favoured."""
        names = {a.name for a in self.domain.attributes}
        keys = [key for key in self.truth if (key[1] in names) == memory_is_fact]
        if not keys:
            return None
        key = keys[int(self.gen.integers(len(keys)))]
        history = self.truth[key]
        gold = history[-1][0]
        steps = []
        for value, t in reversed(history):
            if value != gold:
                break
            steps.append(t)
        question = self.questions[key][int(self.gen.random() < PARAPHRASED)]
        return question, Probe(key, gold, tuple(reversed(steps)), frozenset(v for v, _ in history) - {gold})


def make_history(name: str, steps: int, seed: int) -> list[Step]:
    """The history ``name`` with ``steps`` steps."""
    if name not in DOMAINS:
        raise ValueError(f"workload must be one of {', '.join(DOMAINS)}")
    domain = DOMAINS[name]
    story = _Story(domain, rng(seed, list(DOMAINS).index(name)))
    gen = story.gen
    out = []
    for t in range(steps):
        memory = None
        if gen.random() < WRITE_RATE:
            entity = story.entity()
            memory = story.fact(entity) if gen.random() < FACT_SHARE else story.event(entity)
            story.truth.setdefault(memory.key, []).append((memory.value, t))
        query, probe = story.pick(domain.chatter).format(e=story.entity()), None
        if gen.random() < PROBE_RATE:
            asked = story.probe(gen.random() < FACT_PROBES)
            if asked:
                query, probe = asked
        out.append(Step(t, query, memory, probe))
    return out

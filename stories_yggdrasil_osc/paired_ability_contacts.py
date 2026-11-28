"""TB19 prototype exact-ID contact edges. Local presentation is not authorization."""
from dataclasses import dataclass, field
import re

SPELL_IDS = frozenset({1, 3, 5, 6, 16, 18, 24, 101, 104, 107, 112, 120, 124, 126})
TECHNICK_IDS = frozenset({1, 42})
PREFIXES = ("SoY_PairedSpell", "SoY_PairedTechnick")
PATTERN = re.compile(r"SoY_Paired(Spell|Technick)(Attempt|Receipt)_([1-9][0-9]{0,2})")


def decode_contact(name):
    """Return (tier, direction) only for exact prototype IDs."""
    match = PATTERN.fullmatch(name)
    if not match:
        return None
    kind, direction, raw = match.groups()
    aid = int(raw)
    if aid not in (SPELL_IDS if kind == "Spell" else TECHNICK_IDS):
        return None
    return f"{kind.lower()}:{aid}", direction.lower()


@dataclass
class AbilityContactEdges:
    context: tuple = ()
    armed: set[str] = field(default_factory=set)
    last: dict[str, float] = field(default_factory=dict)

    def reset(self):
        self.context = ()
        self.armed.clear()
        self.last.clear()

    def observe(self, name, value, now, context):
        """Require a low sample under this exact generation before a high edge.
        Consume each high even if the short dedup window suppresses it.
        """
        if context != self.context:
            self.reset()
            self.context = context
        if not context or decode_contact(name) is None:
            return False
        if type(value) is bool:
            high = value
        elif type(value) in (int, float) and value in (0, 1):
            high = bool(value)
        else:
            return False
        if not high:
            self.armed.add(name)
            return False
        if name not in self.armed:
            return False
        self.armed.remove(name)
        prior = self.last.get(name)
        if prior is not None and (now < prior or now - prior < 0.85):
            return False
        self.last[name] = now
        return True

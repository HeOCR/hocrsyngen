"""Use a writer's own competing letters to detect substitutions in context."""

from dataclasses import dataclass
import math

# Extra caution when a small structural change alters the reading.
PAIRS = "הח הת חת דר רך דך בכ כנ וז וי ון זן סם גז גנ טמ עצ פכ ףק ןך ץף רו דז םב םכ ךג ףש טכ סע עש גכ".split()
RISK = {frozenset(pair) for pair in PAIRS}
RIVALS = {
    c: tuple(sorted({q for pair in PAIRS if c in pair for q in pair if q != c}))
    for c in set("".join(PAIRS))
}


@dataclass(frozen=True)
class Decision:
    keep: bool
    reason: str


def judge(letter, own, rivals, *, in_word=True):
    """Distances in the same centered 30-pixel body frame, with cap 8.

    A sloppy repeat is fine unless another form in this hand is substantially
    closer. Isolated prototypes use a tighter margin. No cross-writer frequency
    test: an unusual but well separated letter can be the writer's normal form.
    """
    if not math.isfinite(own) or not 0 <= own <= 8:
        return Decision(False, "invalid")
    if own > (4.6 if in_word else 3.6):
        return Decision(False, "lost structure")
    for other, distance in rivals.items():
        if not math.isfinite(distance) or not 0 <= distance <= 8:
            return Decision(False, "invalid")
        if other == letter:
            continue
        risk = frozenset((letter, other)) in RISK
        margin = (0.26 if risk else 0.48) if in_word else 0.08
        if distance < 0.22 or distance + margin < own * (0.91 if risk else 0.79):
            return Decision(False, "substitution")
    return Decision(True, "retained")

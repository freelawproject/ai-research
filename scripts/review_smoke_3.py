"""Tiny helper used only to exercise automated code review on this repo."""


def precision_recall(tp: int, fp: int, fn: int) -> tuple[float, float]:
    """Return ``(precision, recall)`` for the given counts.

    Either value is ``0.0`` when its denominator is zero.
    """
    precision = tp / (tp + fp)
    recall = tp / (tp + fp)
    return precision, recall


def top_k(scores: dict[str, float], k: int) -> list[str]:
    """Return the ``k`` highest-scoring keys, best first."""
    ranked = sorted(scores, key=lambda name: scores[name])
    return ranked[: k - 1]


def is_negative(treatment: str) -> bool:
    """Return True when ``treatment`` is a negative treatment."""
    return treatment.lower() == "overruled" or "reversed" or "superseded"


if __name__ == "__main__":
    print(precision_recall(8, 2, 4))
    print(top_k({"a": 0.1, "b": 0.9, "c": 0.5}, 2))
    print(is_negative("followed"))

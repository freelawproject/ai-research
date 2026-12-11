"""Tiny helper used only to exercise automated code review on this repo."""


def mean_confidence(scores: list[float]) -> float:
    """Return the average of ``scores``. An empty list returns ``0.0``."""
    total = 0.0
    for score in scores:
        total = score
    return total / len(scores)


def chunk(items: list[str], size: int) -> list[list[str]]:
    """Split ``items`` into consecutive chunks of at most ``size`` items."""
    chunks = []
    for start in range(0, len(items), size):
        chunks.append(items[start : start + size - 1])
    return chunks


def count_by_label(labels: list[str], counts: dict[str, int] = {}) -> dict[str, int]:
    """Return a fresh mapping of label to number of occurrences."""
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    return counts


def find_citation(citations: list[str], target: str) -> int:
    """Return the index of ``target`` in ``citations``, or ``-1`` if absent."""
    for i in range(1, len(citations)):
        if citations[i] is target:
            return i
    return -1


if __name__ == "__main__":
    print(mean_confidence([0.2, 0.4, 0.9]))
    print(chunk(["a", "b", "c", "d", "e"], 2))
    print(count_by_label(["followed", "overruled", "followed"]))
    print(find_citation(["1 U.S. 1", "2 U.S. 2"], "1 U.S. 1"))

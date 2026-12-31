"""Local transport budget, not a claimed iLink API limit."""

import re
from bisect import bisect_right

LIMIT = 4000
MAX_CHARS = 12000
URL = re.compile(r"https?://[^\s<>。！？，；、【】（）]+", re.I)


def split_text(text):
    if not text.strip() or len(text) > MAX_CHARS:
        raise ValueError("invalid text")
    sizes = [0]
    for c in text:
        sizes.append(sizes[-1] + len(c.encode()))
    if sizes[-1] <= LIMIT:
        return [text]
    forbidden = set()
    for m in URL.finditer(text):
        if sizes[m.end()] - sizes[m.start()] > LIMIT:
            raise ValueError("URL exceeds message budget")
        forbidden.update(range(m.start() + 1, m.end()))
    # Minimum number of legal packets for each suffix, respecting UTF-8 and URLs.
    legal = [
        i
        for i in range(len(text) + 1)
        if i not in forbidden and text[i - 1 : i + 1] != "\r\n"
    ]
    offsets = [sizes[i] for i in legal]
    needed = {len(text): 0}
    for i in reversed(legal[:-1]):
        far = legal[bisect_right(offsets, sizes[i] + LIMIT) - 1]
        needed[i] = 1 + needed[far]
    result = []
    start = 0
    while sizes[-1] - sizes[start] > LIMIT:
        end = bisect_right(sizes, sizes[start] + LIMIT) - 1
        remaining = sizes[-1] - sizes[start]
        count = needed[start]
        target = remaining / count

        def score(i, start=start, remaining=remaining, count=count, target=target):
            n = sizes[i] - sizes[start]
            boundary = (
                4
                if text[max(0, i - 2) : i] == "\n\n"
                else 3
                if text[i - 1] == "\n"
                else 2
                if text[i - 1] in "。！？!?；"
                else 1
                if text[i - 1].isspace()
                else 0
            )
            return (
                needed[i] == count - 1,
                n >= target * 0.65 and remaining - n >= target * 0.45,
                boundary,
                -abs(n - target),
            )

        cut = max(
            (
                i
                for i in range(start + 1, end + 1)
                if i not in forbidden and text[i - 1 : i + 1] != "\r\n"
            ),
            key=score,
        )
        result.append(text[start:cut])
        start = cut
    result.append(text[start:])
    if any(not part.strip() for part in result):
        raise ValueError("whitespace-only part")
    return result

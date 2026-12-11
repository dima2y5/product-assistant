import re

from rapidfuzz.distance import DamerauLevenshtein


def _words(text):
    return tuple(re.findall(r"\w+", text.casefold().replace("ё", "е")))


def match_products(text, products, aliases):
    """Return distinct catalog names mentioned in the message."""
    words = _words(text)
    titles = {_words(name): name for name in products if name}
    labels = [(label, name, True) for label, name in titles.items()]
    for alias, name in aliases.items():
        title = _words(name)
        label = _words(alias)
        if title in titles and label and (alias not in {"классика", "компакт"} or words == label):
            labels.append((label, titles[title], False))

    matches = set()
    for label, name, allow_typo in labels:
        for start in range(len(words) - len(label) + 1):
            window = words[start:start + len(label)]
            differences = [(a, b) for a, b in zip(window, label) if a != b]
            exact = not differences
            if not exact:
                if not allow_typo or len(differences) != 1:
                    continue
                actual, expected = differences[0]
                minimum = 3 if len(label) > 1 else 4
                if min(len(actual), len(expected)) < minimum:
                    continue
                if DamerauLevenshtein.distance(actual, expected) != 1:
                    continue
            matches.add((start, start + len(label), exact, name))

    return {
        name for start, end, exact, name in matches
        if not any(
            left <= start and end <= right and
            (right - left > end - start or (left == start and right == end and precise and not exact))
            for left, right, precise, _ in matches
        )
    }


RISK_QUESTION = "Прошу уточнить, вас интересует покрытие военных действий или БПЛА?"
DRONE = re.compile(r"\b(?:бпла|дрон\w*|беспилот\w*)\b", re.I)
MILITARY = re.compile(
    r"\b(?:военн\w*\s+(?:действ\w*|конфликт\w*|риск\w*)|войн\w*|вооруж[её]нн\w*\s+конфликт\w*)\b",
    re.I,
)


def is_risk_question(text):
    normalized = " ".join(re.findall(r"\w+", text.casefold()))
    return normalized == RISK_QUESTION.rstrip("?").casefold().replace(",", "")

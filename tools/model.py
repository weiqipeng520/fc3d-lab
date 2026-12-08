"""Position-frequency forecasts and settlement for the thirteen 福彩3D play types."""
from collections import Counter
from itertools import combinations, product
from math import prod

MODEL = 'position-frequency-v2'
POSITIONS = ((0, 1), (0, 2), (1, 2))
TRACTORS = frozenset(str(n) + str(n + 1) + str(n + 2) for n in range(8))
TRACTORS |= frozenset(text[::-1] for text in TRACTORS)


def describe(digits):
    text = ''.join(map(str, digits))
    return text, ''.join(sorted(text)), len(set(digits)), sum(digits)


OUTCOMES = tuple((digits, *describe(digits)) for digits in product(range(10), repeat=3))


def position_scores(history):
    scores = [[0.0] * 10 for _ in range(3)]
    for size, weight in ((80, 0.55), (365, 0.30), (len(history), 0.15)):
        sample = history[-size:]
        for pos, values in enumerate(scores):
            counts = Counter(row['digits'][pos] for row in sample)
            for digit in range(10):
                values[digit] += weight * (counts[digit] + 2) / (len(sample) + 20)
    return scores


def ranked(values, score):
    return sorted(values, key=lambda value: (-round(score(value), 12), value))


def forecast(history):
    scores = position_scores(history)
    positional = [ranked(range(10), values.__getitem__)[:4] for values in scores]
    presence = [1 - prod(1 - values[digit] for values in scores) for digit in range(10)]
    digit_order = ranked(range(10), presence.__getitem__)
    combos = sorted(OUTCOMES, key=lambda row: (-round(prod(scores[pos][d] for pos, d in enumerate(row[0])), 12), row[1]))
    grouped = {2: {}, 3: {}}
    totals = Counter()
    size_mass = Counter()
    parity_mass = Counter()
    triples, tractors = [], []
    for digits, text, key, unique, total in combos:
        weight = prod(scores[pos][d] for pos, d in enumerate(digits))
        totals[total] += weight
        if total <= 8 or total >= 19:
            size_mass['小' if total <= 8 else '大'] += weight
        if all(d % 2 == digits[0] % 2 for d in digits):
            parity_mass['全奇' if digits[0] % 2 else '全偶'] += weight
        if unique == 1:
            triples.append(text)
        else:
            grouped[unique].setdefault(key, text)
        if text in TRACTORS:
            tractors.append(text)

    two_d = []
    for left, right in POSITIONS:
        pairs = ranked(product(range(10), repeat=2), lambda pair: scores[left][pair[0]] * scores[right][pair[1]])
        two_d.append([''.join(map(str, pair)) for pair in pairs[:8]])
    favored = digit_order[:4]
    picks = {
        'direct': [row[1] for row in combos[:12]],
        'group3': list(grouped[2])[:8],
        'group6': list(grouped[3])[:8],
        'oneD': positional,
        'guessOneD': favored,
        'twoD': two_d,
        'guessTwoD': {
            'same': [str(digit) * 2 for digit in favored],
            'different': [f'{a}{b}' for a, b in combinations(sorted(favored), 2)],
        },
        'tongxuan': [row[1] for row in combos[:8]],
        'sum': ranked(totals, totals.__getitem__)[:6],
        'bao3': list(grouped[2].values())[:6],
        'bao6': list(grouped[3].values())[:6],
        'bigSmall': ranked(size_mass, size_mass.__getitem__)[0],
        'threeSame': triples[:4],
        'tractor': tractors[:6],
        'parity': ranked(parity_mass, parity_mass.__getitem__)[0],
    }
    # Every larger set extends the preceding set by one digit.
    kill_order = ranked(range(10), lambda digit: -presence[digit])[:7]
    return picks, kill_order


def settle(picks, kills, digits):
    actual, key, _, total = describe(digits)
    counts = Counter(actual)
    one_guess = {str(d): counts[str(d)] for d in picks['guessOneD'] if counts[str(d)]}
    two_guess = picks['guessTwoD']
    tongxuan = {ticket: 1 + (ticket != actual) for ticket in picks['tongxuan']
                if sum(a == b for a, b in zip(ticket, actual)) >= 2}

    def bao(tickets):
        return {ticket: '全中' if ticket == actual else '组中'
                for ticket in tickets if ''.join(sorted(ticket)) == key}

    parity = ('全奇' if digits[0] % 2 else '全偶') if all(d % 2 == digits[0] % 2 for d in digits) else None
    size = '大' if total >= 19 else '小' if total <= 8 else None
    return {
        'direct': [actual] if actual in picks['direct'] else [],
        'group3': [key] if key in picks['group3'] else [],
        'group6': [key] if key in picks['group6'] else [],
        'oneD': [[d] if d in picks['oneD'][pos] else [] for pos, d in enumerate(digits)],
        'guessOneD': one_guess,
        'twoD': [[value] if value in values else [] for value, values in zip(
            (actual[a] + actual[b] for a, b in POSITIONS), picks['twoD'])],
        'guessTwoD': {
            'same': [ticket for ticket in two_guess['same'] if counts[ticket[0]] >= 2],
            'different': [ticket for ticket in two_guess['different'] if all(counts[d] for d in ticket)],
        },
        'tongxuan': tongxuan,
        'sum': [total] if total in picks['sum'] else [],
        'bao3': bao(picks['bao3']),
        'bao6': bao(picks['bao6']),
        'bigSmall': size == picks['bigSmall'],
        'threeSame': len(counts) == 1,
        'tractor': actual in TRACTORS,
        'parity': parity == picks['parity'],
        'kill': [digit for digit in kills if digit in digits],
    }

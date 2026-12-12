"""Position-frequency forecasts and settlement for the thirteen 福彩3D play types."""
from collections import Counter
from itertools import combinations, product
from math import prod

LEGACY_MODEL = 'position-frequency-v2'
TONGXUAN_MODEL = 'position-frequency-v3'
MODEL = 'position-frequency-v4'
SUPPORTED_MODELS = frozenset({LEGACY_MODEL, TONGXUAN_MODEL, MODEL})
POSITIONS = ((0, 1), (0, 2), (1, 2))
TRACTORS = frozenset(str(n) + str(n + 1) + str(n + 2) for n in range(8))
TRACTORS |= frozenset(text[::-1] for text in TRACTORS)


def describe(digits):
    text = ''.join(map(str, digits))
    return text, ''.join(sorted(text)), len(set(digits)), sum(digits)


OUTCOMES = tuple((digits, *describe(digits)) for digits in product(range(10), repeat=3))
TONGXUAN_COVERAGE = {
    text: frozenset(text[:pos] + str(digit) + text[pos + 1:]
                    for pos in range(3) for digit in range(10))
    for _, text, *_ in OUTCOMES
}


def tongxuan_picks(ranked_numbers):
    """Take eight candidates with pairwise disjoint sets of winning outcomes."""
    picks = []
    covered = set()
    for ticket in ranked_numbers:
        outcomes = TONGXUAN_COVERAGE[ticket]
        if covered.isdisjoint(outcomes):
            picks.append(ticket)
            covered.update(outcomes)
        if len(picks) == 8:
            break
    return picks


def position_scores(history, windows=None, prior=2):
    if windows is None:
        windows = ((80, 0.55), (365, 0.30), (len(history), 0.15))
    scores = [[0.0] * 10 for _ in range(3)]
    for size, weight in windows:
        sample = history[-size:]
        for pos, values in enumerate(scores):
            counts = Counter(row['digits'][pos] for row in sample)
            for digit in range(10):
                values[digit] += weight * (counts[digit] + prior) / (len(sample) + 10 * prior)
    return scores


def ranked(values, score):
    return sorted(values, key=lambda value: (-round(score(value), 12), value))


def positioned_pairs(scores, orders, separate):
    groups = []
    for left, right in POSITIONS:
        if separate:
            # Each position occurs in two groups. Give them disjoint rank parities
            # so no outcome matches tickets in both groups (01, 12, 20 cycle).
            side = 0 if right == left + 1 else 1
            pairs = product(orders[left][side::2], orders[right][1 - side::2])
        else:
            pairs = product(range(10), repeat=2)
        best = ranked(pairs, lambda pair: scores[left][pair[0]] * scores[right][pair[1]])[:8]
        groups.append([f'{a}{b}' for a, b in best])
    return groups


def different_pairs(order):
    # Three disjoint pairs and a separate triangle. Only three endpoints also
    # have doubles, limiting overlaps without buying more combinations.
    pairs = list(zip(order[:3], order[4:7])) + list(combinations(order[7:], 2))
    return [f'{min(a, b)}{max(a, b)}' for a, b in pairs]


def forecast(history, model=MODEL):
    return forecast_from_scores(position_scores(history), model)


def forecast_from_scores(scores, model=MODEL):
    if model not in SUPPORTED_MODELS:
        raise ValueError(f'未知模型 {model}')
    orders = [ranked(range(10), values.__getitem__) for values in scores]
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

    favored = digit_order[:4]
    ranked_numbers = [row[1] for row in combos]
    picks = {
        'direct': ranked_numbers[:12],
        'group3': list(grouped[2])[:8],
        'group6': list(grouped[3])[:8],
        'oneD': [order[:4] for order in orders],
        'guessOneD': favored,
        'twoD': positioned_pairs(scores, orders, separate=model == MODEL),
        'guessTwoD': {
            'same': [str(digit) * 2 for digit in favored],
            'different': (different_pairs(digit_order) if model == MODEL else
                          [f'{a}{b}' for a, b in combinations(sorted(favored), 2)]),
        },
        'tongxuan': ranked_numbers[:8] if model == LEGACY_MODEL else tongxuan_picks(ranked_numbers),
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


def play_hit_summaries(result, digits):
    """Persist named, auditable hit results for all thirteen published game types."""
    positions = ('百位', '十位', '个位')
    total = sum(digits)
    size = '大' if total >= 19 else '小' if total <= 8 else '中段'
    parity_pattern = ''.join('奇' if digit % 2 else '偶' for digit in digits)
    parity_type = '全奇' if all(digit % 2 for digit in digits) else '全偶' if not any(digit % 2 for digit in digits) else '混合'
    one_d_details = [f'{positions[pos]} {digits[pos]}' for pos, values in enumerate(result['oneD']) if values]
    two_d_details = [
        f"{' + '.join(positions[pos] for pos in pair)} {digits[pair[0]]}{digits[pair[1]]}"
        for pair, values in zip(POSITIONS, result['twoD']) if values
    ]
    guess_1d_details = [f'{digit}（出现 {count} 次）' for digit, count in result['guessOneD'].items()]
    guess_2d_details = [
        *(f'两同号 {ticket}' for ticket in result['guessTwoD']['same']),
        *(f'两不同号 {ticket}' for ticket in result['guessTwoD']['different']),
    ]
    entries = [
        ('单选（直选）', bool(result['direct']), result['direct']),
        ('组选三' if result['group3'] else '组选六' if result['group6'] else '组选',
         bool(result['group3'] or result['group6']), result['group3'] or result['group6']),
        ('定位胆 1D', bool(one_d_details), one_d_details),
        ('任选二 2D', bool(two_d_details), two_d_details),
        ('猜 1D', bool(guess_1d_details), guess_1d_details),
        ('猜 2D', bool(guess_2d_details), guess_2d_details),
        ('通选', bool(result['tongxuan']), [f'{ticket}（通选 {tier}）' for ticket, tier in result['tongxuan'].items()]),
        ('和值', bool(result['sum']), result['sum']),
        ('包选三' if result['bao3'] else '包选六' if result['bao6'] else '包选',
         bool(result['bao3'] or result['bao6']),
         [f'{ticket}（{tier}）' for ticket, tier in (result['bao3'] or result['bao6']).items()]),
        ('猜大小', result['bigSmall'], [f'和值 {total}，{size}'] if result['bigSmall'] else []),
        ('猜奇偶', result['parity'], [f'{parity_pattern}（{parity_type}）'] if result['parity'] else []),
        ('猜三同', result['threeSame'], [''.join(map(str, digits))] if result['threeSame'] else []),
        ('拖拉机', result['tractor'], [''.join(map(str, digits))] if result['tractor'] else []),
    ]
    return [{'name': name, 'hit': bool(hit), 'detail': detail} for name, hit, detail in entries]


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
    result = {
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
        'threeSame': actual in picks['threeSame'],
        'tractor': actual in picks['tractor'],
        'parity': parity == picks['parity'],
        'kill': [digit for digit in kills if digit in digits],
        'killBySize': {
            str(size): [digit for digit in kills[:size] if digit in digits]
            for size in range(1, len(kills) + 1)
        },
    }
    result['playHits'] = play_hit_summaries(result, digits)
    result['hitGames'] = [item['name'] for item in result['playHits'] if item['hit']]
    return result

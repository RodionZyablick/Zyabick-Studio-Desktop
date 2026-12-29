"""What the author likes, learned from the marks under clips and from the views of the channel."""
import titles

NUMBERS = ('motion', 'speech', 'power')


def features(window, cues):
    """A few plain numbers about a scene, kept with its clip for later."""
    inside = [c for c in cues if window.start <= c.start < window.end]
    power = sum(min(4, max(0, titles.strength(c.words))) for c in inside) * 30 / max(1, window.end - window.start)
    return {'motion': round(min(1, max(0, window.motion) / 12), 3), 'speech': round(min(1, window.speech), 3),
            'power': round(min(1, power / 16), 3), 'mood': titles.mood(inside)}


def judge(examples):
    """A function: features -> points for the choice of scenes. Few marks weigh little.

    examples: [{'mark': from -1 to 1, 'features': {...}}]."""
    good = [(e['mark'], e['features']) for e in examples if e['mark'] > 0]
    bad = [(-e['mark'], e['features']) for e in examples if e['mark'] < 0]
    much, little = sum(w for w, _ in good), sum(w for w, _ in bad)
    lean, moods = {}, {}
    if good and bad:
        trust = min(much, little) / (min(much, little) + 4)
        for k in NUMBERS:
            lean[k] = trust * (sum(w * f[k] for w, f in good) / much - sum(w * f[k] for w, f in bad) / little)
    for sign, group in ((1, good), (-1, bad)):
        for w, f in group:
            moods.setdefault(f['mood'], []).append(sign * w)
    moods = {k: sum(v) / (sum(map(abs, v)) + 4) for k, v in moods.items() if k != 'plain'}
    return lambda f: 8 * sum(v * (f[k] - .5) for k, v in lean.items()) + 3 * moods.get(f['mood'], 0)

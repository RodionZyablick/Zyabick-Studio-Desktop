"""How the channel grows: what comes out next, what is a repeat, what the channel's own numbers say.

Plain calculations without network. Nothing here promises views: every advice carries the numbers it comes from."""
from datetime import datetime, timedelta, timezone
import math, re
import titles

GOAL = 1_500_000
middle = lambda x: sorted(x)[len(x) // 2]
when = lambda text: datetime.fromisoformat(text.replace('Z', '+00:00'))


def hook(title):
    """The part of a title that people read, without hashtags and emoji."""
    return titles._key(re.sub(r'#\S+', '', title or ''))


def spread(count):
    """So many moments of a day, evenly from 9:00 to 23:00."""
    if not 1 <= count <= 24:
        raise ValueError('Роликов в день может быть от 1 до 24.')
    if count == 1:
        return ['18:00']
    step = min(240, 14 * 60 / (count - 1))
    first = 23 * 60 - step * (count - 1) if count > 3 else 12 * 60
    return [f'{int(m) // 60:02d}:{int(m) % 60 // 5 * 5:02d}' for m in (first + step * n for n in range(count))]


def order(items):
    """The best first, and two clips of one anime do not follow each other while there is another one.

    item: {'work', 'mark', 'rank', 'of', 'part', 'episode', 'clip'}; numbered parts keep their order."""
    def value(x):
        if x.get('part'):
            return (0, .5, x['episode'], x['clip'])
        return (-(x.get('mark') or 0), x.get('rank', 0) / max(1, x.get('of') or 1), x['episode'], x['clip'])
    groups, result, last = {}, [], None
    for x in sorted(items, key=value):
        groups.setdefault(titles._key(x.get('work') or ''), []).append(x)
    while groups:
        name = min((k for k in groups if k != last or len(groups) == 1), key=lambda k: (value(groups[k][0]), -len(groups[k])))
        result.append(groups[name].pop(0))
        last = name
        if not groups[name]:
            del groups[name]
    return result


def same_episode(a, b):
    if a.get('source_id') and a.get('source_id') == b.get('source_id'):
        return True
    number = lambda x: (titles._key(x.get('work') or ''), x.get('season') or 1, x.get('number'))
    return bool(a.get('number') and a.get('work') and number(a) == number(b))


def repeats(item, others):
    """The clip among others that shows the same moment, or None."""
    long = sum(b - a for a, b in item.get('spans') or [])
    for x in others:
        if long and same_episode(item, x):
            common = sum(max(0, min(b, d) - max(a, c)) for a, b in item['spans'] for c, d in x.get('spans') or [])
            if common > .35 * min(long, sum(b - a for a, b in x.get('spans') or []) or long):
                return x
    return None


PLACES = {'tiktok': 'TikTok', 'instagram': 'Instagram'}


def caption(meta):
    """The text for TikTok and Reels: the hook and the hashtags, there is no separate title there."""
    tags = [t for t in re.findall(r'#\w+', meta['title'] + ' ' + meta.get('description', '')) if t.casefold() not in ('#shorts', '#youtube', '#youtubeshorts')]
    tags = list({t.casefold(): t for t in reversed(tags)}.values())[::-1][:titles.HASHTAGS]
    return (_plain(meta['title']) + '\n\n' + ' '.join(tags)).strip()


def deal(rows, accounts, handed, each, today):
    """{account id: clips for today}. A moment comes out once on a platform, whatever the number of accounts there.

    handed: what went out or was skipped, {'account', 'place', 'day', 'skip', …item}. An account with a theme takes only its own,
    and chooses before those that take everything."""
    result = {a['id']: [] for a in accounts}
    gone = {p: [x for x in handed if x['place'] == p and not x.get('skip')] for p in PLACES}
    refused = {(x['account'], x['episode'], x['clip']) for x in handed if x.get('skip')}
    room = {a['id']: each - sum(x['account'] == a['id'] and x['day'] == today and not x.get('skip') for x in handed) for a in accounts}
    # The rules of TikTok forbid programs to publish a clip with a logo; an ad does not go next to the author's own banner.
    bare = lambda a: a.get('ad') or a.get('link') and a['place'] == 'tiktok'
    fits = lambda a, x: not (x.get('banner') and bare(a)) and (not a.get('theme') or a['theme'] in ('work:' + titles._key(x['work']), 'mood:' + (x.get('mood') or '')))
    pool = order([x for x in rows if x['mark'] != -1])
    for some in ([a for a in accounts if a.get('theme')], [a for a in accounts if not a.get('theme')]):
        live = list(some)
        while live:
            for a in list(live):
                known = gone[a['place']]
                one = next((x for x in pool if fits(a, x) and (a['id'], x['episode'], x['clip']) not in refused
                            and not any((x['episode'], x['clip']) == (y['episode'], y['clip']) for y in known) and not repeats(x, known)), None) if len(result[a['id']]) < room[a['id']] else None
                if one is None:
                    live.remove(a)
                    continue
                result[a['id']].append(one)
                known.append(one)
    return result


SOON = timedelta(minutes=15)


def moments(day, each, place, now, taken=()):
    """Free publishing times of one account on a day, 10:00 to 22:00. Accounts come out a few minutes apart, `place` is the number of the account."""
    found = []
    for n in range(each):
        local = datetime(day.year, day.month, day.day, 10) + timedelta(minutes=round(720 * (n + .5) / each) + place * 7 % 60)
        moment = local.replace(tzinfo=now.tzinfo) if now.tzinfo is timezone.utc else local.astimezone()
        if moment >= now + SOON and all(abs(moment - t) >= timedelta(minutes=20) for t in taken):
            found.append(moment)
    return found


def timetable(rows, accounts, handed, each, days, now):
    """Clips of the coming days with their times: [{…item, 'account', 'day', 'when'}]. What does not fit into today waits for tomorrow."""
    plan = []
    for n in range(days):
        day = (now + timedelta(days=n)).date()
        given = deal(rows, accounts, [*handed, *plan], each, str(day))
        for k, a in enumerate(accounts):
            taken = [datetime.fromisoformat(x['when'].replace('Z', '+00:00')) for x in handed if x['account'] == a['id'] and x.get('when')]
            for x, when in zip(given[a['id']], moments(day, each, k, now, taken)):
                plan.append({**x, 'account': a['id'], 'place': a['place'], 'day': str(day), 'when': when.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
    return plan


def reactions(videos, usual, published, now=None, most=10):
    """(what people watched, what they did not), as lines for Gemini. Whatever the anime, the channel itself shows what works."""
    now = now or datetime.now(timezone.utc)
    if not usual:
        return [], []
    said = {x.get('video_id'): x.get('text') or '' for x in published}
    old = sorted(((v['views'] / usual, v) for v in videos if v.get('at') and (now - datetime.fromisoformat(v['at'].replace('Z', '+00:00'))).days >= 2), key=lambda x: -x[0])
    line = lambda share, v: f"{v['views']} просмотров, в {share:.1f} раза от обычного: «{_plain(v['title'])}»" + (' Реплики: ' + said[v['id']] if said.get(v['id']) else '')
    return [line(*x) for x in old if x[0] >= 1.5][:most], [line(*x) for x in old[::-1] if x[0] <= .5][:most]


SIGNS = {'question': ('с вопросом', lambda t: '?' in t), 'shout': ('с восклицанием', lambda t: '!' in t), 'caps': ('капсом', lambda t: t.upper() == t and t.lower() != t),
         'short': ('до 25 знаков', lambda t: len(t) <= 25), 'part': ('с номером части', lambda t: re.search(r'част[ьи]', t, re.I)), 'emoji': ('с эмодзи', lambda t: re.search('[\U0001F300-\U0001FAFF\u2600-\u27BF]', t))}
_plain = lambda t: re.sub(r'#\S+', '', t).strip()


def lessons(videos, now=None):
    """Which titles do better on this very channel. A popular anime must not look like a good way of writing:
    views are compared with the usual ones of the same anime. {sign: times}, 1 when nothing is known."""
    now = now or datetime.now(timezone.utc)
    old = [v for v in videos if v.get('at') and now - when(v['at']) > timedelta(days=2)]
    groups = {}
    for v in old:
        groups.setdefault(titles.work_in(v['title']), []).append(v)
    if not old:
        return {}
    usual, share = max(1, middle([v['views'] for v in old])), []
    for name, some in groups.items():
        base = max(1, middle([v['views'] for v in some])) if name and len(some) >= 5 else usual
        share += [(_plain(v['title']), (v['views'] + 1) / base) for v in some]
    found = {}
    for sign, (_, test) in SIGNS.items():
        yes, no = [s for t, s in share if test(t)], [s for t, s in share if not test(t)]
        least = min(len(yes), len(no))
        if least >= 5:
            # A few examples prove little: the answer is pulled to 1.
            found[sign] = round(math.exp(max(-1.2, min(1.2, math.log(max(.01, middle(yes)) / max(.01, middle(no))))) * least / (least + 10)), 2)
    return found


def rate(title, known):
    text = _plain(title)
    return math.prod(known[s] ** (1 if test(text) else 0) for s, (_, test) in SIGNS.items() if s in known)


def best_title(meta, known, used=()):
    """One of the ready variants: not used on the channel before, and closer to what works there.
    A title written by the author stays."""
    options = meta.get('title_candidates') or []
    if meta['title'] not in options:
        return meta['title']
    free = [t for t in options if hook(t) not in used] or options
    return max(free, key=lambda t: rate(t, known) * (1 - .06 * options.index(t)))


def burst(videos, now=None):
    """[usual views of clips that came out four and more within half an hour, usual views of the others], if there is a clear difference."""
    now = now or datetime.now(timezone.utc)
    old = sorted((when(v['at']), v['views']) for v in videos if v.get('at') and now - when(v['at']) > timedelta(days=2))
    crowd = [v for t, v in old if sum(abs(t - x) <= timedelta(minutes=30) for x, _ in old) >= 4]
    alone = [v for t, v in old if sum(abs(t - x) <= timedelta(minutes=30) for x, _ in old) < 4]
    return [middle(crowd), middle(alone)] if len(crowd) >= 5 and len(alone) >= 5 and middle(crowd) < .7 * middle(alone) else None


def advise(meta, used=()):
    """What is worth improving before the clip comes out. Only what a person can check by eye."""
    found, text = [], _plain(meta.get('title', ''))
    if re.match(r'МОМЕНТ \d+', text):
        found.append('Название общее. Напиши, что происходит в сцене.')
    elif len(text) > 48:
        found.append('Название длинное: в ленте видно только начало.')
    if hook(meta.get('title')) in used:
        found.append('Такое название на канале уже было.')
    lines = meta.get('lines') or []
    if lines and lines[0][0] > 3:
        found.append(f'Первая реплика только на {round(lines[0][0])}-й секунде. Попробуй «Другой вариант».')
    return found


def month(videos, snapshots, goal=GOAL, exact=None, now=None):
    """Views of the last 30 days and what is missing to the goal."""
    now = now or datetime.now(timezone.utc)
    age = lambda v: (now - when(v['at'])).total_seconds() / 86400
    fresh = [v for v in videos if v.get('at') and age(v) <= 30]
    # Clips of the last days are still collecting views.
    grown = [v['views'] for v in videos if v.get('at') and 3 <= age(v) <= 33]
    views, source = exact, 'точно, из YouTube Analytics'
    if views is None:
        past = [s for s in snapshots if 25 <= (now - when(s['at'])).total_seconds() / 86400 <= 35]
        if past and snapshots:
            views, source = max(0, snapshots[-1]['views'] - past[0]['views']), 'по счётчику канала'
        else:
            views, source = sum(v['views'] for v in fresh), 'только ролики, вышедшие за 30 дней'
    each = sum(grown) / len(grown) if grown else 0
    daily = len(fresh) / 30
    return {'goal': goal, 'views': int(views), 'source': source, 'clips': len(fresh), 'daily': round(daily, 1), 'each': round(each),
            'need_daily': math.ceil(goal / 30 / each) if each else 0, 'need_each': math.ceil(goal / max(1, len(fresh))) if fresh else 0}


def advice(found, plan, known, stock=0, daily=0, blocked=()):
    """Steps in order of use: [{'text', 'why', 'times'?}]."""
    result, short = [], lambda n: f'{n / 1e6:.1f} млн'.replace('.', ',') if n >= 1e6 else f'{round(n / 1000)} тыс.' if n >= 1000 else str(round(n))
    if plan['each'] and plan['views'] < plan['goal']:
        if plan['need_daily'] <= 24 and plan['need_daily'] > plan['daily']:
            result.append({'text': f'Выпускай по {plan["need_daily"]} в день', 'why': f'Сейчас выходит {str(plan["daily"]).replace(".", ",")} в день, ролик собирает в среднем {short(plan["each"])}. Если среднее не упадёт, цель закроется.', 'daily': plan['need_daily']})
        elif plan['need_each'] > plan['each']:
            result.append({'text': f'Поднимай просмотры ролика до {short(plan["need_each"])}', 'why': f'Сейчас в среднем {short(plan["each"])}. Одним количеством цель не взять, важнее тайтлы и моменты.'})
    usual, works = found.get('usual') or 0, found.get('works') or []
    good = [w for w in works if usual and w['views'] >= 1.3 * usual and w['name'] not in blocked][:3]
    weak = [w for w in works if usual and w['views'] <= .6 * usual][-2:]
    if good:
        result.append({'text': 'Режь чаще: ' + ', '.join(w['name'] for w in good), 'why': '; '.join(f'{w["name"]} обычно {short(w["views"])}' for w in good) + f'. По каналу {short(usual)}.'})
    if weak:
        result.append({'text': 'Реже: ' + ', '.join(w['name'] for w in weak), 'why': '; '.join(f'{w["name"]} обычно {short(w["views"])}' for w in weak) + '.'})
    for sign, times in sorted(known.items(), key=lambda x: -abs(math.log(x[1])))[:1]:
        if not .85 < times < 1.18:
            result.append({'text': ('Чаще' if times > 1 else 'Реже') + ' ставь названия ' + SIGNS[sign][0], 'why': 'На канале такие набирают ' + (f'в {times:.1f} раза больше' if times > 1 else f'в {1 / times:.1f} раза меньше').replace('.', ',') + '. Программа уже учитывает это сама.'})
    if found.get('burst'):
        result.insert(0, {'text': 'Не выпускай пачкой', 'why': f'Ролики, вышедшие по четыре и больше за полчаса, обычно набирают {short(found["burst"][0])}, вышедшие отдельно — {short(found["burst"][1])}. Выбери «По расписанию».'})
    hours = found.get('hours') or []
    if len(hours) >= 2 and hours[0]['views'] >= 1.3 * max(1, hours[-1]['views']):
        result.append({'text': f'Лучшее время: {hours[0]["name"]} ч', 'why': f'Ролики в это время набирают {short(hours[0]["views"])}, в {hours[-1]["name"]} ч — {short(hours[-1]["views"])}.'})
    if stock and daily:
        result.append({'text': 'Докинь ролики из архива', 'why': f'Там {stock} без повторов, это дней на {max(1, round(stock / daily))}.', 'view': 'plan'})
    if blocked:
        result.append({'text': 'Не трать время на: ' + ', '.join(blocked[:3]), 'why': 'Ролики по ним YouTube блокировал, и ни один не прошёл.'})
    for x in result:
        x['why'] = x['why'].replace('тыс..', 'тыс.')
    return result

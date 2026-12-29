"""Titles, descriptions and tags in the channel's manner. Texts per anime live in titles.json."""
from datetime import datetime
import json
from pathlib import Path
import re
import unicodedata

TITLE_LIMIT, TAG_LIMIT, HASHTAGS = 100, 450, 5
_YOU = re.compile(r'\b(я|мы|ты|вы|меня|мне|тебя|тебе|мой|моя|твой|твоя|наш\w*)\b')


def _key(text):
    text = unicodedata.normalize('NFKC', text).casefold().replace('ё', 'е')
    return re.sub(r'[\W_]', '', text)


def load():
    raw = (Path(__file__).resolve().parent / 'titles.json').read_text(encoding='utf-8')
    return json.loads(raw.replace('{year}', str(datetime.now().year)))


def _matches(profile, text):
    return any(_key(a) in text for a in profile['aliases'])


# Where the name of an anime ends in a file name: season, episode, quality or the kind of release.
_END = re.compile(r'''(?<![\w-])(?:
    s\d{1,2}(?:\s*e\d+)?|e\d{1,4}|\d{1,2}x\d{2,3}|
    (?:сезон|серия|серии|эпизод|часть|season|episode|part|ep)\s*[№\#]?\s*\d+|
    \d+(?:\s*-?\s*(?:й|я|ый|ая|st|nd|rd|th))?\s*(?:сезон|серия|серии|эпизод|часть|season|episode|part)|
    \d+\s*сез\w*|   # sites and phones cut long names: «2 сезо ниме сериал»
    (?:19|20)\d\d(?=\s*$|\s+(?:web|bd|blu|hd|dvd|\d{3,4}p))|
    \d{3,4}[pр]|4k|web(?:-?dl(?:rip)?|-?rip)|bd-?rip|bdremux|blu-?ray|hdtv(?:rip)?|hd-?rip|dvd-?rip|remux|x26[45]|h\.?\s?26[45]|hevc|10-?bit|
    (?:tv|тв)-\d|anilibria|анилибрия|anidub|анидаб|animevost|jam\s?club|studio\s?band|shiza|субтитры|озвучка
)(?!\w)''', re.I | re.X)


def plain(work):
    """The name of the anime alone: «[Release] Наруто - 05 (1080p)» -> «Наруто»."""
    whole = ' '.join(re.sub('[<>]', '', work).split())
    text = re.sub(r'\.(?:mkv|mp4|avi|mov|ts|webm|m4v)$', '', whole, flags=re.I)
    text = re.sub(r'\[[^\]]*\]|\([^)]*\)|\{[^}]*\}', ' ', text)
    text = text.replace('_', ' ')
    if ' ' not in text.strip():
        text = text.replace('.', ' ')
    end = _END.search(text)
    if end:
        # «5 серия Наруто»: the name may also stand after the number.
        text = text[:end.start()] if re.search(r'\w', text[:end.start()]) else _END.sub(' ', text)
    text = ' '.join(text.split())
    # A lone number at the end is an episode, but not in «Моб Психо 100» and «Кайдзю № 8».
    text = re.sub(r'(?<=\w)(?:\s+[-–—]\s+\d{1,4}|(?<!кайдзю)(?<!kaiju)\s+\d{1,2})$', '', text, flags=re.I)
    # What a site adds around the name: «Смотреть аниме … сериал онлайн на русском».
    text = text.strip(' -–—,.:;|')
    bare = _SITE_END.sub('', _SITE_START.sub('', text)).strip(' -–—,.:;|')
    text = bare if re.search(r'\w', bare) else text
    return text if re.search(r'\w', text) else whole


def find(work):
    """Profile of a known anime by any of its names, or a neutral one built from the title."""
    data, text = load(), _key(work)
    for profile in data['titles']:
        if _matches(profile, text):
            return profile
    name = plain(work)
    tag = re.sub(r'[\W_]', '', name.casefold())
    own = ['#' + tag] if 1 < len(tag) <= 32 and not tag.isdigit() else []
    base = data['default']
    return {**base, 'name': name, 'title_tags': own + base['title_tags'], 'tags': [name, *base['tags']]}


def work_in(title):
    """The anime a published title is about: a known name, or the first hashtag that is not about anime at large."""
    key = _key(title)
    known = next((p['name'] for p in load()['titles'] if _matches(p, key)), '')
    common = re.compile(r'(аниме|anime|shorts?|шортс|моменты?|нарезк\w*|эдит|edit|рек|рекомендации|viral|zyablick|топ|top|манга|manga)$', re.I)
    return known or next(('#' + t for t in re.findall(r'#(\w+)', title) if not common.match(t)), '')


def strength(text):
    """How well a line stops a viewer: a question, a shout, a direct address, few words."""
    words = text.split()
    return (3 if '?' in text else 0) + (2 if '!' in text else 0) + (1 if re.search(r'…|\.\.', text) else 0) \
        + bool(_YOU.search(text.casefold())) - .5 * abs(len(words) - 4)


_SITE_START = re.compile(r'^(?:(?:смотреть|скачать|онлайн|аниме|сериал|мультсериал|watch|anime)\b[\s:«"]*)+', re.I)
_SITE_END = re.compile(r'(?:[\s,.|»"–—-]+(?:смотреть|скачать|онлайн|аниме|сериал|мультсериал|бесплатно|на русском(?: языке)?|в хорошем качестве|все серии|подряд|online|free|anime))+$', re.I)


def phrases(cues):
    """Short spoken lines that can be a title, best first."""
    found = []
    # In a Russian dub a line in Latin letters is a mistake of the recognition: «DON'T YOU RED FOR».
    latin = lambda t: len(re.findall('[a-z]', t, re.I)) > len(re.findall('[а-яё]', t, re.I))
    russian = not latin(' '.join(c.words for c in cues))
    for cue in cues:
        for text in re.findall(r'[^.!?…]+(?:[.!?…]+|$)', cue.words):
            words = re.sub(r'[<>«»"“”*_]', '', text).strip(' ,;:–—-').split()
            text = ' '.join(words)
            if not 2 <= len(words) <= 7 or not 8 <= len(text) <= 44 or russian and latin(text):
                continue
            found.append((strength(text) - .02 * cue.start, text))
    result = []
    for _, text in sorted(found, key=lambda x: -x[0]):
        if _key(text) not in map(_key, result):
            result.append(text)
    return result


def shout(text):
    """Кто это сделал? -> КТО ЭТО СДЕЛАЛ?!"""
    body = text.rstrip(' .!?…')
    end = text[len(body):]
    return body.upper() + ('?!' if '?' in end else '...' if '…' in end or '..' in end else '!')


def _length(text):
    return len(text.encode('utf-16-le')) // 2


def build(hook, profile, number=1, part=None):
    emoji = profile['emoji']
    first = emoji[(number - 1) % len(emoji)]
    title = f'{hook} {first}'
    if part:
        second = emoji[number % len(emoji)]
        title += f' ЧАСТЬ {part}' + (f' {second}' if second != first else '')
    for tag in dict.fromkeys(profile['title_tags']):
        if _length(title) + 1 + _length(tag) <= TITLE_LIMIT:
            title += ' ' + tag
    return title


MOODS = {
    'fight': ('бой бою битв удар убью убить враг сильн сила силу атак сраж победи кров оруж техник умри сдохн драк меч',
              ['Кто здесь сильнее, решают секунды.', 'Напряжение растёт с каждым ударом.', 'Отступать уже некуда.'],
              ['Кто победит, как думаешь?', 'На чьей ты стороне?', 'Кто здесь сильнее?']),
    'laugh': ('дура дурак идиот придур смешн прикол туалет сортир яйц извращ чокнут балбес тупой ха-ха',
              ['Такого поворота никто не ждал.', 'Серьёзного разговора не получилось.', 'Удержаться от смеха сложно.'],
              ['Кому отправишь этот момент?', 'Засмеялся?', 'А ты бы что ответил?']),
    'sad': ('прости прощай умер умерл умрёт смерт потеря слез слёз плач плак одинок больно жаль скучаю',
            ['Момент, после которого хочется помолчать.', 'Эту сцену трудно забыть.', 'Здесь важна каждая фраза.'],
            ['Тебя тоже зацепило?', 'Что бы ты сделал на его месте?', 'Какая сцена тронула тебя сильнее?']),
    'love': ('люблю любовь любишь любит поцел нравишься нравится свидан влюб красив',
             ['Одна фраза, и всё между ними меняется.', 'Кажется, это уже не просто дружба.', 'Неловко и очень мило.'],
             ['Они подходят друг другу?', 'Признался бы первым?', 'Какая пара твоя любимая?']),
    'mystery': ('кто почему тайн секрет правд призрак дух духа духи проклят странн исчез знаешь скрыва',
                ['Вопросов становится больше, чем ответов.', 'Что-то здесь не так.', 'Правда ближе, чем кажется.'],
                ['Уже догадался, в чём дело?', 'Кому из них ты веришь?', 'Что будет дальше?']),
    'plain': ('', ['Момент, который стоит пересмотреть.', 'Одна сцена, а сколько характера.', 'Смотри, как меняется тон разговора.'],
              ['Как тебе этот момент?', 'Какой персонаж здесь лучший?', 'Смотрел эту серию?']),
}
CALLS = ['Подпишись, чтобы не пропустить продолжение.', 'Подписывайся, лучшие моменты выходят каждый день.', 'Поставь лайк, если ждёшь следующую часть.']


def mood(cues):
    said = re.findall(r'[\w-]+', ' '.join(c.words for c in cues).casefold())
    score = {name: sum(any(w.startswith(stem) for stem in data[0].split()) for w in said) for name, data in MOODS.items() if data[0]}
    best = max(score, key=score.get)
    return best if score[best] else 'plain'


THEMES = {'fight': '#анимебитвы', 'laugh': '#анимеприколы', 'sad': '#грустноеаниме', 'love': '#романтика', 'mystery': '#мистика'}


def hashtags(profile, cues, heroes=()):
    """A few exact ones: the anime, who is in the scene, what it is about."""
    named = [t for t in profile['title_tags'] if _matches(profile, _key(t)) or profile['name'] and _key(t) == _key(profile['name'])]
    people = [t for t in heroes if not re.match(r'аниме|anime|манга|manga', t.strip(), re.I) and not _matches(profile, _key(t))]
    theme = THEMES.get(mood(cues))
    return few([*named[:1], *['#' + re.sub(r'[\W_]', '', t.casefold()) for t in people[:2]], *([theme] if theme else []), *named[1:2], '#аниме'])


def few(tags):
    """No repeats, no more than HASHTAGS, #shorts last."""
    unique = {}
    for tag in tags:
        if 2 < len(tag) <= 34 and not tag[1:].isdigit() and tag.casefold() != '#shorts':
            unique.setdefault(tag.casefold(), tag)
    return ' '.join([*list(unique.values())[:HASHTAGS - 1], '#shorts'])


def where(name, info):
    """«Аниме: Дандадан (Dandadan), 2 сезон, 5 серия», or nothing when there is only a name."""
    numbers = [f'{info[k]} {word}' for k, word in (('season', 'сезон'), ('episode', 'серия')) if info.get(k)]
    original = info.get('original', '')
    if not name or not numbers and not original:
        return ''
    return ', '.join([f'Аниме: {name}' + (f' ({original})' if original and _key(original) != _key(name) else ''), *numbers])


def numbers(name):
    """Season and episode from the name of a file: «[Release] Наруто S02E05 (1080p)» -> (2, 5)."""
    text = re.sub(r'\.(?:mkv|mp4|avi|mov|ts|webm|m4v)$', '', name, flags=re.I).replace('_', ' ')
    text = re.sub(r'\d{3,4}[pр]\b|\b(?:19|20)\d\d\b|x26[45]|h\.?26[45]|10-?bit|\d+x\d{3,}', ' ', text, flags=re.I)
    both = re.search(r'\bs(\d{1,2})\s*[. _-]?\s*e(\d{1,4})\b|\b(\d{1,2})x(\d{2,3})\b', text, re.I)
    if both:
        return tuple(int(x) for x in both.groups() if x)
    def find_one(words, short):
        found = re.search(rf'(?:{words})[a-zа-я]*\s*[№#]?\s*(\d{{1,4}})\b|\b(\d{{1,4}})(?:\s*-?\s*(?:й|я|ый|ая|st|nd|rd|th))?\s*(?:{words}){short}', text, re.I)
        return int(found[1] or found[2]) if found else None
    season = find_one(r'сезо|season|\btv-|\bтв-', '') or (int(x[1]) if (x := re.search(r'\bs(\d{1,2})\b', text, re.I)) else None)
    episode = find_one(r'сери|эпизод|episode|\bep\b|\bэп\b', '')
    if episode is None:
        # «Наруто - 05», «Наруто [05]»: a number of its own after the name.
        x = re.search(r'\s[-–—]\s(\d{1,4})\b|[\[(](\d{1,3})(?:\s*(?:из|of)\s*\d+)?[\])]', text)
        episode = int(x[1] or x[2]) if x else None
    return season or None, episode or None


def describe(profile, cues, quote, number, heroes=(), info=None):
    """A description of this very scene. The first line is what people see before "more"."""
    _, scenes, questions = MOODS[mood(cues)]
    # Another clip of the same episode gets another wording.
    pick = lambda options: options[(number - 1) % len(options)]
    name = profile['name']
    lines = []
    if quote:
        lines.append(f'«{quote[:1].upper()}{quote[1:]}» {profile["emoji"][(number - 1) % len(profile["emoji"])]}')
    lines.append(f'Сцена из «{name}». {pick(scenes)}' if name else pick(scenes))
    lines.append(pick(questions) + ' Пиши в комментариях 👇')
    source = where(name, info or {})
    lines.append((source + '\n' if source else '') + pick(CALLS))
    return '\n\n'.join([*lines, hashtags(profile, cues, heroes)])


def compose(work, cues, number=1, event='', part=None, entities='', used=None, trends=None, info=None):
    """Everything YouTube needs for one clip. `used` keeps hooks of one episode different.

    info: {'season', 'episode', 'original', 'characters'}, any of them may be missing."""
    info = info or {}
    used = set() if used is None else used
    profile = find(work)
    lines = phrases(cues)
    if event.strip():
        hooks = [shout(event.strip()[:60])]
    else:
        fresh = [x for x in lines if _key(x) not in used]
        hooks = [shout(x) for x in fresh[:4]] or [f'МОМЕНТ {number:02d}!']
        if fresh:
            used.add(_key(fresh[0]))
    candidates = list(dict.fromkeys(build(h, profile, number, part) for h in hooks))
    tags, size = [], 0
    people = [' '.join(x.split()) for x in entities.split(',') if x.strip()]
    said = _key(' '.join(c.words for c in cues))
    # A name counts as heard in any case: «Окаруна» is still «Окарун».
    people += [x for x in info.get('characters', []) if x not in people and any(len(w) > 3 and _key(w)[:max(4, len(w) - 2)] in said for w in x.split())]
    popular = (trends or {}).get('tags', [])
    name, original = profile['name'], info.get('original', '')
    exact = [name] if name else []
    if name:
        exact += [f'{name} {n} {word}' for n, word in ((info.get('season'), 'сезон'), (info.get('episode'), 'серия')) if n]
    exact += [original] if original and _key(original) != _key(name) else []
    # First what is heard in this scene, then what people search now, then the usual tags of the title.
    heard = [t for t in [*popular, *profile['tags']] if len(_key(t)) > 3 and _key(t) in said]
    for tag in [*people, *heard, *exact, *popular[:14], *profile['tags']]:
        if len(tag) <= 80 and tag.casefold() not in {t.casefold() for t in tags} and size + len(tag) + 3 <= TAG_LIMIT:
            tags.append(tag)
            size += len(tag) + 3
    return {'title': candidates[0], 'title_candidates': candidates, 'description': describe(profile, cues, lines[0] if lines else event.strip(), number, [*people, *heard], info), 'tags': tags,
            'hooks': [shout(x) for x in lines[:5]],
            'work': work, 'visibility': 'private', 'review_required': True}


def warnings(meta):
    """Slips that are easy to publish by accident."""
    result = []
    title, description, tags = meta.get('title', ''), meta.get('description', ''), meta.get('tags') or []
    hashtags = [t.casefold() for t in re.findall(r'#[^\s#]+', title)]
    if len(set(hashtags)) != len(hashtags):
        result.append('В названии повторяется хештег.')
    blank = re.search(r'\[[^\]\n]{2,40}\]', title + '\n' + description)
    if blank:
        result.append(f'В тексте осталась незаполненная вставка {blank[0]}.')
    if meta.get('work'):
        own, text = find(meta['work'])['name'], _key(' '.join([title, description, *tags]))
        other = [p['name'] for p in load()['titles'] if p['name'] != own and _matches(p, text)]
        if other:
            result.append('В названии, описании или тегах упомянут другой тайтл: ' + ', '.join(other) + '.')
    return result

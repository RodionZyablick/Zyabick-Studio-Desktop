"""Titles, descriptions and tags in the channel's manner. Texts per anime live in titles.json."""
from datetime import datetime
import json
from pathlib import Path
import re
import unicodedata

TITLE_LIMIT, TAG_LIMIT = 100, 450
_YOU = re.compile(r'\b(я|мы|ты|вы|меня|мне|тебя|тебе|мой|моя|твой|твоя|наш\w*)\b')


def _key(text):
    text = unicodedata.normalize('NFKC', text).casefold().replace('ё', 'е')
    return re.sub(r'[\W_]', '', text)


def load():
    raw = (Path(__file__).resolve().parent / 'titles.json').read_text(encoding='utf-8')
    return json.loads(raw.replace('{year}', str(datetime.now().year)))


def _matches(profile, text):
    return any(_key(a) in text for a in profile['aliases'])


def find(work):
    """Profile of a known anime by any of its names, or a neutral one built from the title."""
    data, text = load(), _key(work)
    for profile in data['titles']:
        if _matches(profile, text):
            return profile
    name = ' '.join(work.replace('<', '').replace('>', '').split())
    tag = re.sub(r'[\W_]', '', name.casefold())
    own = ['#' + tag] if 1 < len(tag) <= 32 and not tag.isdigit() else []
    base = data['default']
    return {**base, 'name': name, 'title_tags': own + base['title_tags'], 'tags': [name, *base['tags']],
            'description': base['description'].replace('{work}', name) + (' ' + own[0] if own else '')}


def strength(text):
    """How well a line stops a viewer: a question, a shout, a direct address, few words."""
    words = text.split()
    return (3 if '?' in text else 0) + (2 if '!' in text else 0) + (1 if re.search(r'…|\.\.', text) else 0) \
        + bool(_YOU.search(text.casefold())) - .5 * abs(len(words) - 4)


def phrases(cues):
    """Short spoken lines that can be a title, best first."""
    found = []
    for cue in cues:
        for text in re.findall(r'[^.!?…]+(?:[.!?…]+|$)', cue.words):
            words = re.sub(r'[<>«»"“”*_]', '', text).strip(' ,;:–—-').split()
            text = ' '.join(words)
            if not 2 <= len(words) <= 7 or not 8 <= len(text) <= 44:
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


def describe(profile, cues, quote, number, trends=None):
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
    lines.append(pick(CALLS))
    tags = list(profile['title_tags'])
    for text in (trends or {}).get('tags', [])[:25]:
        tag = '#' + re.sub(r'[\W_]', '', text)
        if len(tag) <= 30 and not tag[1:].isdigit():
            tags.append(tag)
    tags += re.findall(r'#\w+', profile['description']) + ['#shorts']
    unique = {}
    for tag in tags:
        unique.setdefault(tag.casefold(), tag)
    chosen = list(unique.values())[:14]
    if '#shorts' not in map(str.casefold, chosen):
        chosen.append('#shorts')
    return '\n\n'.join([*lines, ' '.join(chosen)])


def compose(work, cues, number=1, event='', part=None, entities='', used=None, trends=None):
    """Everything YouTube needs for one clip. `used` keeps hooks of one episode different."""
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
    popular = (trends or {}).get('tags', [])
    # First what is heard in this scene, then what people search now, then the usual tags of the title.
    heard = [t for t in [*popular, *profile['tags']] if len(_key(t)) > 3 and _key(t) in said]
    for tag in [*people, *heard, *popular[:14], *profile['tags']]:
        if len(tag) <= 80 and tag.casefold() not in {t.casefold() for t in tags} and size + len(tag) + 3 <= TAG_LIMIT:
            tags.append(tag)
            size += len(tag) + 3
    return {'title': candidates[0], 'title_candidates': candidates, 'description': describe(profile, cues, lines[0] if lines else event.strip(), number, trends), 'tags': tags,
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

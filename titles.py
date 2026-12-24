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


def phrases(cues):
    """Short spoken lines that can be a title, best first."""
    found = []
    for cue in cues:
        for text in re.findall(r'[^.!?…]+(?:[.!?…]+|$)', cue.words):
            words = re.sub(r'[<>«»"“”*_]', '', text).strip(' ,;:–—-').split()
            text = ' '.join(words)
            if not 2 <= len(words) <= 7 or not 8 <= len(text) <= 44:
                continue
            score = (3 if '?' in text else 0) + (2 if '!' in text else 0) + (1 if re.search(r'…|\.\.', text) else 0)
            score += bool(_YOU.search(text.casefold())) - .5 * abs(len(words) - 4) - .02 * cue.start
            found.append((score, text))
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


def compose(work, cues, number=1, event='', part=None, entities='', used=None):
    """Everything YouTube needs for one clip. `used` keeps hooks of one episode different."""
    used = set() if used is None else used
    profile = find(work)
    if event.strip():
        hooks = [shout(event.strip()[:60])]
    else:
        lines = phrases(cues)
        fresh = [x for x in lines if _key(x) not in used]
        hooks = [shout(x) for x in fresh[:4]] or [f'МОМЕНТ {number:02d}!']
        if fresh:
            used.add(_key(fresh[0]))
    candidates = list(dict.fromkeys(build(h, profile, number, part) for h in hooks))
    tags, size = [], 0
    people = [' '.join(x.split()) for x in entities.split(',') if x.strip()]
    for tag in [*people, *profile['tags']]:
        if len(tag) <= 80 and tag.casefold() not in {t.casefold() for t in tags} and size + len(tag) + 3 <= TAG_LIMIT:
            tags.append(tag)
            size += len(tag) + 3
    return {'title': candidates[0], 'title_candidates': candidates, 'description': profile['description'], 'tags': tags,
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

"""What people search and watch right now: vidIQ, YouTube and its search suggestions.

Every source is optional. Nothing about the user's videos is sent, only the title of the anime.
Results are kept for a day: vidIQ charges credits for every request.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json, os, re, time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import titles
import youtube

VIDIQ = 'https://mcp.vidiq.com/mcp'
SUGGEST = 'https://suggestqueries.google.com/complete/search'
ANALYTICS = 'https://youtubeanalytics.googleapis.com/v2/reports'
KEEP = 24 * 3600
# Searches for whole episodes, trailers and songs: a clip under such a tag would mislead people.
WRONG = re.compile(r'сери[яиюей]|трейлер|опенинг|эндинг|реакци|смотреть|минут|\bчас|скачать|переозвучк|озвучк|онлайн|полностью|фильм|песн|обзор|'
                   r'full|episode|trailer|opening|ending|reaction|\bost\b|download|watch|movie|sub\b|dub\b', re.I)
GENERIC = re.compile(r'^(#?)(аниме|anime|shorts?|шортс|манга|manga|эдит|edit|моменты?|moments?|лучшие|топ|top|best|нарезк\w*|отаку|otaku|сезон|season|'
                     r'смешн\w*|эпичн\w*|грустн\w*|рекомендации|тренды?|viral|trending|\d+|из|что|про|и|of|the|\s)+$', re.I)


class TrendsError(ValueError):
    pass


def _get(url, headers=None, data=None, timeout=20):
    with urlopen(Request(url, data=data, headers={'User-Agent': 'Mozilla/5.0', **(headers or {})}), timeout=timeout) as r:
        return r.headers.get('Content-Type', ''), r.read()


class VidIQ:
    """Minimal client for vidIQ's official MCP server with a read-only API key."""
    def __init__(self, key):
        self.key, self.session, self.n = key, None, 0

    def _call(self, method, params=None, notify=False):
        self.n += 1
        body = {'jsonrpc': '2.0', 'method': method, **({'params': params} if params is not None else {}), **({} if notify else {'id': self.n})}
        headers = {'Authorization': 'Bearer ' + self.key, 'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
                   'MCP-Protocol-Version': '2025-06-18', **({'Mcp-Session-Id': self.session} if self.session else {})}
        try:
            with urlopen(Request(VIDIQ, json.dumps(body).encode(), headers), timeout=60) as r:
                self.session = r.headers.get('Mcp-Session-Id') or self.session
                kind, raw = r.headers.get('Content-Type', ''), r.read().decode('utf-8', 'replace')
        except HTTPError as e:
            if e.code in (401, 403):
                raise TrendsError('vidIQ не принял ключ. Создай новый: vidIQ, Account Settings, MCP.') from None
            if e.code in (402, 429):
                raise TrendsError('Кредиты vidIQ закончились или запросов слишком много.') from None
            raise TrendsError(f'vidIQ ответил ошибкой {e.code}.') from None
        except (URLError, OSError) as e:
            raise TrendsError('Нет связи с vidIQ.') from e
        if notify or not raw.strip():
            return {}
        try:
            if 'event-stream' in kind:
                answers = [json.loads(line[5:]) for line in raw.splitlines() if line.startswith('data:') and line[5:].strip()]
                answer = next(a for a in answers if a.get('id') == self.n)
            else:
                answer = json.loads(raw)
        except (ValueError, StopIteration):
            raise TrendsError('vidIQ прислал непонятный ответ.') from None
        if 'error' in answer:
            raise TrendsError('vidIQ: ' + str(answer['error'].get('message', 'ошибка'))[:160])
        return answer.get('result') or {}

    def open(self):
        self._call('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'ShiroCut', 'version': '1'}})
        self._call('notifications/initialized', notify=True)
        return self

    def tools(self):
        return {t['name'] for t in self._call('tools/list').get('tools', [])}

    def tool(self, name, **arguments):
        result = self._call('tools/call', {'name': name, 'arguments': arguments})
        text = ' '.join(c.get('text', '') for c in result.get('content', []) if c.get('type') == 'text')
        if result.get('isError'):
            low = 'credit' in text.lower()
            raise TrendsError('Кредиты vidIQ закончились.' if low else 'vidIQ: ' + text[:160])
        if result.get('structuredContent'):
            return result['structuredContent']
        try:
            return json.loads(text)
        except ValueError:
            return {}


def _rows(data, *names):
    """Every object that has one of the fields, wherever the answer keeps it."""
    if isinstance(data, dict):
        if any(isinstance(data.get(n), str) for n in names):
            yield data
        for value in data.values():
            yield from _rows(value, *names)
    elif isinstance(data, list):
        for value in data:
            yield from _rows(value, *names)


def _number(row, *names):
    for n in names:
        value = row.get(n)
        if isinstance(value, dict):
            value = value.get('value') or value.get('score')
        try:
            if value is not None:
                return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _video(ident, title, channel, views, published, tags=(), vph=0, seconds=0):
    if not vph and published:
        try:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(published.replace('Z', '+00:00'))
            vph = views / max(1, age.total_seconds() / 3600)
        except (ValueError, TypeError):
            pass
    return {'id': ident, 'title': title, 'channel': channel, 'views': int(views), 'vph': round(vph), 'tags': [str(t) for t in tags or ()], 'seconds': seconds}


def from_vidiq(client, work):
    since = (datetime.now(timezone.utc) - timedelta(days=60)).strftime('%Y-%m-%d')
    found = client.tool('vidiq_keyword_research', mode='research', keyword=work, includeRelated=True)
    words = [{'text': r.get('keyword') or r.get('term'), 'score': _number(r, 'overall', 'overallScore', 'score'), 'volume': _number(r, 'volume'),
              'monthly': _number(r, 'estimatedMonthlySearch', 'searchVolume', 'monthlySearches')} for r in _rows(found, 'keyword', 'term')]
    found = client.tool('vidiq_trending_videos', videoFormat='short', titleQuery=work, videoTitleLanguage='ru', sortBy='vph', limit=20, videoPublishedAfter=since)
    videos = []
    for r in _rows(found, 'videoId', 'id'):
        title = r.get('title') or r.get('videoTitle')
        if title:
            videos.append(_video(r.get('videoId') or r.get('id'), title, r.get('channelTitle') or r.get('channelName') or '',
                                 _number(r, 'viewCount', 'views'), r.get('publishedAt') or r.get('videoPublishedAt') or '',
                                 r.get('tags') if isinstance(r.get('tags'), list) else (), _number(r, 'vph', 'viewsPerHour')))
    if videos and not any(v['tags'] for v in videos):
        tags = {(r.get('id') or r.get('videoId')): r.get('tags') for r in _rows(client.tool('vidiq_get_videos_by_ids', videoIds=[v['id'] for v in videos[:20]]), 'id', 'videoId')}
        for v in videos:
            v['tags'] = [str(t) for t in tags.get(v['id']) or ()]
    return words, videos


def from_youtube(account, work):
    """Popular recent Shorts on the topic, with their tags, through the connected channel."""
    head = {'Authorization': 'Bearer ' + account.token()}
    since = (datetime.now(timezone.utc) - timedelta(days=60)).strftime('%Y-%m-%dT%H:%M:%SZ')
    found = youtube._json(youtube.API + '/search?' + urlencode({'part': 'id', 'q': work, 'type': 'video', 'videoDuration': 'short', 'order': 'viewCount',
                                                                'relevanceLanguage': 'ru', 'publishedAfter': since, 'maxResults': 25}), headers=head)
    ids = [i['id']['videoId'] for i in found.get('items', []) if i.get('id', {}).get('videoId')]
    if not ids:
        return []
    found = youtube._json(youtube.API + '/videos?' + urlencode({'part': 'snippet,statistics,contentDetails', 'id': ','.join(ids)}), headers=head)
    videos = []
    for i in found.get('items', []):
        s, length = i['snippet'], re.fullmatch(r'PT(?:(\d+)M)?(?:(\d+)S)?', i.get('contentDetails', {}).get('duration', ''))
        videos.append(_video(i['id'], s['title'], s.get('channelTitle', ''), _number(i.get('statistics', {}), 'viewCount'), s.get('publishedAt', ''),
                             s.get('tags'), seconds=int(length[1] or 0) * 60 + int(length[2] or 0) if length else 0))
    return videos


def own_best(account):
    """Most watched titles among the last 50 videos of the connected channel."""
    head = {'Authorization': 'Bearer ' + account.token()}
    # The list of uploads has the id of the channel with another prefix.
    found = youtube._json(youtube.API + '/playlistItems?' + urlencode({'part': 'contentDetails', 'playlistId': 'UU' + account.channel['id'][2:], 'maxResults': 50}), headers=head)
    ids = [i['contentDetails']['videoId'] for i in found.get('items', [])]
    if not ids:
        return []
    found = youtube._json(youtube.API + '/videos?' + urlencode({'part': 'snippet,statistics', 'id': ','.join(ids)}), headers=head)
    ranked = sorted(found.get('items', []), key=lambda i: -_number(i.get('statistics', {}), 'viewCount'))
    return [i['snippet']['title'] for i in ranked[:10]]


def channel(account, most=200):
    """The latest videos of the connected channel with their views."""
    head, ids, page = {'Authorization': 'Bearer ' + account.token()}, [], ''
    while len(ids) < most:
        found = youtube._json(youtube.API + '/playlistItems?' + urlencode({'part': 'contentDetails', 'playlistId': 'UU' + account.channel['id'][2:], 'maxResults': 50, **({'pageToken': page} if page else {})}), headers=head)
        ids += [i['contentDetails']['videoId'] for i in found.get('items', [])]
        page = found.get('nextPageToken', '')
        if not page:
            break
    videos = []
    for n in range(0, len(ids), 50):
        found = youtube._json(youtube.API + '/videos?' + urlencode({'part': 'snippet,statistics,status', 'id': ','.join(ids[n:n + 50])}), headers=head)
        for i in found.get('items', []):
            if i.get('status', {}).get('privacyStatus', 'public') == 'public':
                videos.append({'id': i['id'], 'title': i['snippet']['title'], 'at': i['snippet'].get('publishedAt', ''), 'views': int(_number(i.get('statistics', {}), 'viewCount')),
                               'likes': int(_number(i.get('statistics', {}), 'likeCount'))})
    return videos


def counter(account):
    """All views of the channel, or None. Two of these a month apart give the exact month."""
    try:
        items = youtube._json(youtube.API + '/channels?part=statistics&mine=true', headers={'Authorization': 'Bearer ' + account.token()}).get('items') or []
        return int(items[0]['statistics']['viewCount']) if items else None
    except (youtube.YouTubeError, KeyError, TypeError, ValueError):
        return None


def analytics(account, now=None):
    """(views of the last 30 days, {'usual', 'best', 'worst'} by the share of a clip that people watch).
    Needs the YouTube Analytics API in the Google project and a sign-in made in 1.7 or later."""
    now, head = now or datetime.now(timezone.utc), {'Authorization': 'Bearer ' + account.token()}
    span = {'ids': 'channel==MINE', 'startDate': f'{now - timedelta(days=30):%Y-%m-%d}', 'endDate': f'{now:%Y-%m-%d}'}
    try:
        total = youtube._json(ANALYTICS + '?' + urlencode({**span, 'metrics': 'views'}), headers=head)
        rows = youtube._json(ANALYTICS + '?' + urlencode({**span, 'metrics': 'views,averageViewPercentage,subscribersGained', 'dimensions': 'video', 'sort': '-views', 'maxResults': 200}), headers=head).get('rows') or []
    except youtube.YouTubeError as e:
        raise TrendsError('Удержания пока не видно. Включи YouTube Analytics API в том же проекте Google Cloud и подключи канал заново.' if '403' in str(e) or 'не включён' in str(e) or 'не разрешил' in str(e) else str(e)) from None
    # A handful of views says nothing about how people watch.
    seen = sorted(({'id': i, 'views': int(v), 'kept': round(float(k)), 'subs': int(n)} for i, v, k, n in rows if v >= 100), key=lambda x: -x['kept'])
    return int(((total.get('rows') or [[0]])[0] or [0])[0]), {'usual': seen[len(seen) // 2]['kept'], 'best': seen[:5], 'worst': seen[-5:]} if len(seen) >= 10 else None


def digest(videos, now=None):
    """What does better than usual on the channel: titles, hours, the way of naming. Only groups of three and more."""
    now = now or datetime.now(timezone.utc)
    when = lambda v: datetime.fromisoformat(v['at'].replace('Z', '+00:00'))
    # A fresh video has not collected its views yet.
    old = [v for v in videos if v['at'] and (now - when(v)).total_seconds() > 2 * 86400]
    middle = lambda x: sorted(x)[len(x) // 2]
    if len(old) < 5:
        return {'count': len(old), 'usual': 0, 'top': [], 'works': [], 'hours': [], 'notes': []}
    usual, works, hours = middle([v['views'] for v in old]), {}, {}
    for v in old:
        name = titles.work_in(v['title'])
        if name:
            works.setdefault(name, []).append(v['views'])
        hour = when(v).astimezone().hour // 3 * 3
        hours.setdefault(f'{hour:02d}–{hour + 3:02d}', []).append(v['views'])
    table = lambda groups: sorted(({'name': k, 'count': len(x), 'views': middle(x)} for k, x in groups.items() if len(x) >= 3), key=lambda x: -x['views'])
    notes = []
    for label, test in (('с вопросом', lambda t: '?' in t), ('капсом', lambda t: t.upper() == t), ('с номером части', lambda t: re.search(r'част', t, re.I))):
        yes = [v['views'] for v in old if test(v['title'].split('#')[0].strip())]
        no = [v['views'] for v in old if not test(v['title'].split('#')[0].strip())]
        if len(yes) >= 5 and len(no) >= 5 and middle(no) and not .8 < middle(yes) / middle(no) < 1.25:
            better = middle(yes) / middle(no)
            notes.append(f'Названия {label} набирают ' + (f'в {better:.1f} раза больше' if better > 1 else f'в {1 / max(better, .01):.1f} раза меньше').replace('.', ','))
    return {'count': len(old), 'usual': usual, 'top': sorted(old, key=lambda v: -v['views'])[:8], 'works': table(works)[:8], 'hours': table(hours)[:3], 'notes': notes}


def from_suggestions(work):
    _, raw = _get(SUGGEST + '?' + urlencode({'client': 'firefox', 'ds': 'yt', 'hl': 'ru', 'oe': 'utf-8', 'q': work}), timeout=8)
    return [str(x) for x in json.loads(raw.decode('utf-8'))[1]]


def _fits(text, work):
    """About this anime or about anime at all. Tags of other titles, channels and people stay out."""
    text = text.strip().lstrip('#')
    if not 2 < len(text) <= 60 or WRONG.search(text) or '<' in text or '>' in text:
        return False
    key = titles._key(text)
    own = titles.find(work)
    for profile in titles.load()['titles']:
        if profile['name'] != own['name'] and titles._matches(profile, key):
            return False
    return bool(GENERIC.match(text)) or titles._matches(own, key) or bool(own['name']) and titles._key(own['name']) in key


def insights(videos):
    """What the most watched titles have in common, in plain numbers."""
    top = sorted(videos, key=lambda v: -v['vph'])[:12]
    if len(top) < 5:
        return []
    names = [v['title'].split('#')[0].strip() for v in top]
    n, result = len(top), []
    for label, test in (('с вопросом', lambda t: '?' in t), ('капсом', lambda t: t.upper() == t and re.search(r'\w', t)),
                        ('с эмодзи', lambda t: re.search('[\u2600-\u27bf\U0001f300-\U0001faff]', t)), ('с номером части', lambda t: re.search(r'част|part|#\d', t, re.I))):
        k = sum(bool(test(t)) for t in names)
        if k * 3 >= n:
            result.append(f'{label} — {k} из {n}')
    words = sorted(len(re.findall(r'\w+', t)) for t in names)
    result.append(f'обычно {words[n // 2]} сл. в названии')
    seconds = sorted(v['seconds'] for v in top if v['seconds'])
    if len(seconds) >= 5:
        result.append(f'обычно {seconds[len(seconds) // 2]} с')
    return result


def combine(work, words, videos, suggestions):
    """One ranked list of honest tags."""
    score, shown = Counter(), {}
    def add(text, value):
        text = ' '.join(str(text).strip().lstrip('#').split())
        if _fits(text, work):
            k = titles._key(text)
            shown.setdefault(k, text)
            score[k] += value
    for w in words:
        if w['text']:
            add(w['text'], 1 + w['score'] / 25 + w['volume'] / 50)
    best = max([v['vph'] for v in videos] or [1]) or 1
    for v in videos:
        for tag in {titles._key(t): t for t in [*v['tags'], *re.findall(r'#(\w+)', v['title'])]}.values():
            add(tag, .4 + v['vph'] / best)
    for n, text in enumerate(suggestions):
        add(text, 1.5 - n * .1)
    return [shown[k] for k, _ in score.most_common(40)]


class Trends:
    def __init__(self, folder, account):
        self.keyfile, self.cachefile, self.account = Path(folder) / '.vidiq.json', Path(folder) / '.trends.json', account
        try:
            self.key = json.loads(self.keyfile.read_text(encoding='utf-8'))['key']
        except (OSError, ValueError, KeyError, TypeError):
            self.key = ''
        try:
            self.cache = json.loads(self.cachefile.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.cache = {}

    def connect(self, key):
        key = key.strip()
        if not re.fullmatch(r'[\x21-\x7e]{12,512}', key):
            raise TrendsError('Это не похоже на ключ vidIQ.')
        if 'vidiq_keyword_research' not in VidIQ(key).open().tools():
            raise TrendsError('Ключ принят, но поиск ключевых слов для него закрыт.')
        with open(os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as f:
            json.dump({'key': key}, f)
        self.key, self.cache = key, {}

    def disconnect(self):
        self.key = ''
        self.keyfile.unlink(missing_ok=True)

    def cached(self, work):
        found = self.cache.get(titles._key(self.topic(work)))
        return found if found and time.time() - found['at'] < KEEP else None

    @staticmethod
    def topic(work):
        """The name people search, without the episode number from a file name."""
        return titles.find(work)['name'] or work

    def research(self, work, fresh=False, report=lambda text: None):
        topic = self.topic(work)
        found = None if fresh else self.cached(work)
        if found:
            return found
        words, videos, suggestions, sources, problems = [], [], [], [], []
        def step(name, action):
            report(f'Смотрю тренды: {name}')
            try:
                result = action()
                if any(result) if isinstance(result, tuple) else result:
                    sources.append(name)
                return result
            except (ValueError, KeyError, TypeError, IndexError, OSError) as e:
                problems.append(str(e)[:200] if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError) else f'{name}: нет ответа')
                return None
        if self.key:
            words, videos = step('vidIQ', lambda: from_vidiq(VidIQ(self.key).open(), topic)) or ([], [])
        if self.account.channel:
            known = {v['id'] for v in videos}
            videos += [v for v in step('YouTube', lambda: from_youtube(self.account, topic)) or [] if v['id'] not in known]
        suggestions = step('подсказки поиска', lambda: from_suggestions(topic)) or []
        videos.sort(key=lambda v: -v['vph'])
        result = {'topic': topic, 'at': time.time(), 'sources': sources, 'problems': problems, 'tags': combine(topic, words, videos, suggestions),
                  'words': sorted((w for w in words if w['text']), key=lambda w: -w['score'])[:20], 'searches': suggestions,
                  'videos': [{k: v[k] for k in ('id', 'title', 'channel', 'views', 'vph')} for v in videos[:15]], 'insights': insights(videos)}
        if sources:
            self.cache = {k: v for k, v in self.cache.items() if time.time() - v['at'] < KEEP}
            self.cache[titles._key(topic)] = result
            try:
                self.cachefile.write_text(json.dumps(self.cache, ensure_ascii=False), encoding='utf-8')
            except OSError:
                pass
        return result

"""Publishing to TikTok and Instagram through Zernio, a service whose app these platforms have approved.

Plain HTTPS as in writer.py. The clip and its text leave the device, the passwords stay with the platforms:
the author signs in there on the site of the service. A post carries a key of its own, so a repeated request never makes a second one.
"""
import json, os, re, time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

API = 'https://zernio.com/api/v1'
PLACES = ('tiktok', 'instagram')
PAUSE = 2.0
HEAD = {'User-Agent': 'video-uploader/1.0', 'Accept': 'application/json'}
# How our names of the TikTok switches are called in the request. The guides of the service and its own library spell them differently.
SNAKE = lambda name: re.sub('[A-Z]', lambda m: '_' + m[0].lower(), name)


class PosterError(ValueError):
    """`fatal` means the next clip would fail in the same way."""
    def __init__(self, text, fatal=False, code=0):
        super().__init__(text)
        self.fatal, self.code = fatal, code


class Unsure(PosterError):
    """The request has left, no answer came: the post may exist."""


def _explain(code, raw):
    try:
        body = json.loads(raw)
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    error = body.get('error')
    text = str((error.get('message') if isinstance(error, dict) else error) or body.get('message') or '')
    if code == 401:
        return PosterError('Zernio не принял ключ. Создай новый в разделе API Keys.', True, code)
    if code == 402:
        return PosterError('Zernio просит оплату: бесплатно работают только 2 аккаунта. ' + text[:160], True, code)
    if code == 429:
        return PosterError('Zernio или площадка просят подождать. Попробуй позже. ' + text[:160], False, code)
    if code >= 500:
        return PosterError('Zernio сейчас не отвечает. Попробуй позже.', True, code)
    return PosterError(f'Zernio отказал: {text[:240] or code}', False, code)


def _request(key, method, path, body=None, headers=None, tries=3):
    """Only requests that may be repeated come here: reading, deleting, and a post with its own key."""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    head = {**HEAD, 'Authorization': 'Bearer ' + key, **({'Content-Type': 'application/json'} if data else {}), **(headers or {})}
    for n in range(tries):
        wait = PAUSE * 4 ** n
        try:
            with urlopen(Request(API + path, data, head, method=method), timeout=120) as r:
                raw = r.read()
            return json.loads(raw) if raw.strip() else {}
        except HTTPError as e:
            with e:
                raw = e.read()
            problem = _explain(e.code, raw)
            again = e.code >= 500 or e.code == 429 or e.code == 409 and b'idempotency_conflict' in raw
            try:
                wait = max(wait, float(e.headers.get('Retry-After') or 0))
            except ValueError:
                pass
            if not again or n + 1 == tries or wait > 60:
                if method == 'POST' and (e.code >= 500 or b'idempotency_conflict' in raw):
                    raise Unsure('Zernio не ответил, вышел ли ролик. Проверю сам.', True, e.code) from None
                raise problem from None
        except (URLError, OSError):
            if n + 1 == tries:
                raise (Unsure if method == 'POST' else PosterError)('Нет связи с Zernio.', True) from None
        except ValueError:
            raise (Unsure if method == 'POST' else PosterError)('Zernio прислал непонятный ответ.', True) from None
        time.sleep(wait)


class _Watched:
    """A file that tells how much of it has been read."""
    def __init__(self, file, size, tell):
        self.file, self.size, self.tell, self.done = file, size, tell, 0

    def read(self, n=-1):
        part = self.file.read(min(n, 65536) if n and n > 0 else n)
        self.done += len(part)
        self.tell(min(100, self.done * 100 // max(1, self.size)))
        return part


def _line(x, n):
    return ' '.join(str(x or '').split())[:n]


class Poster:
    def __init__(self, folder):
        self.keyfile, self.key = Path(folder) / '.zernio.json', ''
        try:
            self.key = json.loads(self.keyfile.read_text(encoding='utf-8'))['key']
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def connect(self, key):
        key = key.strip()
        if not re.fullmatch(r'[\x21-\x7e]{16,300}', key):
            raise PosterError('Это не похоже на ключ Zernio.')
        found = self.accounts(key)
        with open(os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as f:
            json.dump({'key': key}, f)
        self.key = key
        return found

    def disconnect(self):
        self.key = ''
        self.keyfile.unlink(missing_ok=True)

    def accounts(self, key=''):
        """The TikTok and Instagram accounts that the author has connected on the site of the service."""
        found = _request(key or self.key, 'GET', '/accounts')
        return [{'link': str(a['_id']), 'place': a['platform'], 'name': _line(a.get('username') or a.get('displayName'), 60).lstrip('@') or a['platform'],
                 'off': a.get('isActive') is False or a.get('needsReconnection') is True or a.get('enabled') is False}
                for a in found.get('accounts') or [] if isinstance(a, dict) and a.get('platform') in PLACES and a.get('_id')]

    def options(self, link):
        """What TikTok lets this account choose: who sees a clip, and whether comments, duets and stitches are possible."""
        found = _request(self.key, 'GET', f'/accounts/{quote(link)}/tiktok/creator-info')
        may = (found.get('postingLimits') or {}).get('interactionSettings') or {}
        return {'levels': [str(x['value']) for x in found.get('privacyLevels') or [] if x.get('value')],
                'may': [k for k in ('comment', 'duet', 'stitch') if (may.get('allow_' + k) or {}).get('enabled') is not False]}

    def upload(self, path, tell=lambda percent: None, tries=3):
        """The address of the uploaded clip, for a post."""
        size = Path(path).stat().st_size
        for n in range(tries):
            place = _request(self.key, 'POST', '/media/presign', {'filename': 'clip.mp4', 'contentType': 'video/mp4', 'size': size})
            target, public = str(place.get('uploadUrl') or ''), str(place.get('publicUrl') or '')
            if not (target.startswith('https://') or target.startswith(API.split('/api')[0])) or not public:
                raise PosterError('Zernio не дал места для ролика.', True)
            try:
                with open(path, 'rb') as f, urlopen(Request(target, _Watched(f, size, tell), {'Content-Type': 'video/mp4', 'Content-Length': str(size), 'User-Agent': HEAD['User-Agent']}, method='PUT'), timeout=300):
                    return public
            except HTTPError as e:
                e.close()
                if n + 1 == tries or e.code < 500 and e.code != 429:
                    raise PosterError(f'Ролик не загрузился в Zernio, ошибка {e.code}.', True) from None
            except (URLError, OSError):
                if n + 1 == tries:
                    raise PosterError('Связь пропала, ролик не загружен.', True) from None
            time.sleep(PAUSE * 4 ** n)

    def post(self, account, media, text, when, key, synthetic=False):
        """Schedule one clip. Returns the id of the post. account: as in the settings of the program."""
        one = {'platform': account['place'], 'accountId': account['link']}
        body = {'content': text, 'mediaItems': [{'type': 'video', 'url': media}], 'platforms': [one], 'scheduledFor': when, 'externalId': key}
        if account['place'] == 'tiktok':
            chosen = account['tik']
            body['tiktokSettings'] = {'privacyLevel': chosen['privacy'], 'allowComment': chosen['comment'], 'allowDuet': chosen['duet'], 'allowStitch': chosen['stitch'],
                                      'commercialContentType': 'none', 'videoMadeWithAi': synthetic, 'contentPreviewConfirmed': True, 'expressConsentGiven': True}
        else:
            extra = {**({'isPaidPartnership': True} if account.get('ad') else {}), **({'isAiGenerated': True} if synthetic else {})}
            if extra:
                one['platformSpecificData'] = extra
        send = lambda: _request(self.key, 'POST', '/posts', body, {'Idempotency-Key': key})
        try:
            made = send()
        except PosterError as e:
            # Refused before anything was created, because the switches are spelled the other way.
            if e.code != 400 or 'tiktokSettings' not in body or not re.search(r'privacy_?level|preview_?confirmed|consent_?given|allow_?(comment|duet|stitch)', str(e), re.I):
                raise
            body['tiktokSettings'] = {SNAKE(k): v for k, v in body['tiktokSettings'].items()}
            made = send()
        ident = (made.get('post') or {}).get('_id')
        if not ident:
            raise Unsure('Zernio не сказал, принят ли ролик. Проверю сам.')
        return str(ident)

    def _seen(self, post):
        one = next((p for p in post.get('platforms') or [] if isinstance(p, dict)), {})
        state = one.get('status') if one.get('status') in ('published', 'failed', 'cancelled') else 'gone' if post.get('status') in ('cancelled', 'draft') else 'failed' if post.get('status') == 'failed' else 'scheduled'
        url = str(one.get('platformPostUrl') or '')
        return {'post': str(post.get('_id') or ''), 'state': 'gone' if state == 'cancelled' else state, 'url': url if url.startswith('https://') else '',
                'text': _line(one.get('errorMessage'), 240), 'removed': bool(one.get('removedFromPlatformAt'))}

    def status(self, ident):
        """{'post', 'state': scheduled, published, failed or gone, 'url', 'text', 'removed'}."""
        try:
            return self._seen(_request(self.key, 'GET', '/posts/' + quote(ident)).get('post') or {})
        except PosterError as e:
            if e.code == 404:
                return {'post': ident, 'state': 'gone', 'url': '', 'text': '', 'removed': False}
            raise

    def find(self, key):
        """The post made with this key, or None: for a request that got no answer."""
        found = _request(self.key, 'GET', '/posts?' + urlencode({'externalId': key})).get('posts') or []
        return self._seen(found[0]) if found else None

    def cancel(self, ident):
        try:
            _request(self.key, 'DELETE', '/posts/' + quote(ident))
        except PosterError as e:
            if e.code != 404:
                raise

    def views(self, link, since):
        """(views of all posts of an account since that day, [{id, url, text, at, views}]), or None when the plan has no statistics."""
        total, posts, page = 0, [], 1
        while page <= 10:
            found = _request(self.key, 'GET', '/analytics?' + urlencode({'accountId': link, 'fromDate': since, 'limit': 100, 'page': page}))
            if found.get('hasAnalyticsAccess') is False:
                return None
            for p in found.get('posts') or []:
                n = (p.get('analytics') or {}).get('views')
                if type(n) in (int, float) and n >= 0:
                    total += int(n)
                    posts.append({'id': str(p.get('latePostId') or p.get('_id') or ''), 'url': p.get('platformPostUrl') or '', 'text': str(p.get('content') or '')[:300], 'at': str(p.get('publishedAt') or ''), 'views': int(n)})
            if page >= ((found.get('pagination') or {}).get('pages') or 1):
                break
            page += 1
        return total, posts

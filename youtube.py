"""YouTube sign-in and upload with the standard library only, so that it also works inside the APK.

A video is sent once. A receipt next to the clip blocks a second upload,
and an upload with an unknown outcome is never repeated by itself.
"""
import base64, hashlib, hmac, json, os, re, secrets, threading, time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

AUTH = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
REVOKE = 'https://oauth2.googleapis.com/revoke'
API = 'https://www.googleapis.com/youtube/v3'
UPLOAD = 'https://www.googleapis.com/upload/youtube/v3/videos'
SCOPES = 'https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly ' \
         'https://www.googleapis.com/auth/youtube.force-ssl ' \
         'https://www.googleapis.com/auth/yt-analytics.readonly'  # force-ssl only takes a blocked clip off the schedule; analytics shows how clips are watched
# What channels.update may change besides the country.
BRANDING = {'description': 'описание', 'keywords': 'ключевые слова', 'defaultLanguage': 'язык', 'trackingAnalyticsAccountId': 'Google Analytics', 'unsubscribedTrailer': 'трейлер'}
CHUNK = 4 * 1024 * 1024      # a multiple of 256 KiB, as the resumable protocol requires
LEAD = timedelta(minutes=30)  # time for YouTube to process the video and check copyright
REASONS = {
    'quotaExceeded': 'Дневной лимит YouTube API исчерпан. Продолжи завтра.',
    'uploadLimitExceeded': 'YouTube временно ограничил загрузки на канал. Продолжи завтра.',
    'youtubeSignupRequired': 'У этого аккаунта Google нет канала YouTube.',
    'accessNotConfigured': 'В проекте Google Cloud не включён YouTube Data API v3.',
    'forbidden': 'YouTube не разрешил загрузку. Проверь канал в Studio.',
    'invalidTitle': 'YouTube не принял название ролика.',
    'invalidDescription': 'YouTube не принял описание ролика.',
    'invalidTags': 'YouTube не принял теги ролика.',
}


class YouTubeError(ValueError):
    pass


class Unknown(YouTubeError):
    """The last byte was sent but no answer came: the video may already be on the channel."""


def _send(url, data=None, headers=None, method=None, timeout=60):
    with urlopen(Request(url, data=data, headers=headers or {}, method=method), timeout=timeout) as r:
        return r.status, dict(r.headers), r.read()


def _explain(error):
    try:
        body = json.loads(error.read())
    except (ValueError, OSError):
        body = {}
    detail = body.get('error')
    if isinstance(detail, str):
        if detail == 'invalid_grant':
            return YouTubeError('Вход в YouTube устарел. Подключи канал заново.')
        return YouTubeError('Google отклонил вход: ' + str(body.get('error_description') or detail)[:200])
    errors = (detail or {}).get('errors') or [{}]
    reason = errors[0].get('reason', '')
    return YouTubeError(REASONS.get(reason) or f'YouTube ответил ошибкой {error.code}' + (f' ({reason})' if reason else '') + '.')


def _json(url, data=None, headers=None, method=None):
    try:
        return json.loads(_send(url, data, headers, method)[2] or b'{}')
    except HTTPError as e:
        raise _explain(e) from None
    except (URLError, OSError) as e:
        raise YouTubeError('Нет связи с YouTube. Проверь интернет.') from e


def read_client(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))['installed']
        return {'client_id': data['client_id'], 'client_secret': data.get('client_secret', '')}
    except (KeyError, TypeError, ValueError):
        raise YouTubeError('Нужен файл OAuth-клиента типа «Desktop app» из Google Cloud.') from None


class Account:
    """One connected channel. The refresh token stays in the program's own data folder."""
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.access, self.until = '', 0
        try:
            self.data = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.data = {}

    @property
    def channel(self):
        return self.data.get('channel') if self.data.get('refresh_token') else None

    @property
    def manage(self):
        """May the program change videos? Sign-ins made before 0.16 may only upload and read."""
        return bool(self.channel and self.data.get('manage'))

    def _save(self):
        temporary = self.path.with_suffix('.tmp')
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as f:
            json.dump(self.data, f)
        os.replace(temporary, self.path)

    def token(self):
        with self.lock:
            if not self.data.get('refresh_token'):
                raise YouTubeError('Сначала подключи канал YouTube.')
            if time.time() > self.until - 60:
                answer = _json(TOKEN, urlencode({'client_id': self.data['client_id'], 'client_secret': self.data['client_secret'],
                                                 'refresh_token': self.data['refresh_token'], 'grant_type': 'refresh_token'}).encode())
                self.access, self.until = answer['access_token'], time.time() + int(answer.get('expires_in', 3600))
            return self.access

    def connect(self, client, open_url, timeout=300):
        """Sign in with the system browser; Google returns the code to a one-time local address."""
        client = read_client(client)
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        got = {}

        class Back(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                query = parse_qs(urlsplit(self.path).query)
                mine = hmac.compare_digest(query.get('state', [''])[0].encode(), state.encode())
                if mine:
                    got.update({k: query[k][0] for k in ('code', 'error') if k in query})
                text = 'Готово. Вернись в ShiroCut.' if mine and 'code' in got else 'Вход не выполнен. Вернись в ShiroCut.'
                page = f'<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width"><body style="font:20px sans-serif;background:#0b0b0d;color:#fff;padding:32px">{text}'.encode()
                self.send_response(200 if mine else 404)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(page)))
                self.end_headers()
                self.wfile.write(page)

        with HTTPServer(('127.0.0.1', 0), Back) as server:
            redirect = f'http://127.0.0.1:{server.server_address[1]}'
            open_url(AUTH + '?' + urlencode({
                'client_id': client['client_id'], 'redirect_uri': redirect, 'response_type': 'code', 'scope': SCOPES, 'state': state,
                'code_challenge': challenge, 'code_challenge_method': 'S256', 'access_type': 'offline', 'prompt': 'consent select_account'}))
            end = time.monotonic() + timeout
            while not got and time.monotonic() < end:
                server.timeout = min(1, max(.05, end - time.monotonic()))
                server.handle_request()
        if 'code' not in got:
            raise YouTubeError('Вход отменён.' if got else 'Время входа вышло. Попробуй ещё раз.')
        answer = _json(TOKEN, urlencode({**client, 'code': got['code'], 'code_verifier': verifier, 'redirect_uri': redirect,
                                         'grant_type': 'authorization_code'}).encode())
        if 'refresh_token' not in answer:
            raise YouTubeError('Google не выдал постоянный доступ. Попробуй ещё раз.')
        if 'youtube.upload' not in answer.get('scope', SCOPES):
            raise YouTubeError('Не отмечено разрешение на загрузку видео. Войди ещё раз и отметь все пункты.')
        items = _json(API + '/channels?part=snippet&mine=true', headers={'Authorization': 'Bearer ' + answer['access_token']}).get('items') or []
        if not items:
            raise YouTubeError(REASONS['youtubeSignupRequired'])
        self.data = {**client, 'refresh_token': answer['refresh_token'], 'manage': 'youtube.force-ssl' in answer.get('scope', ''),
                     'channel': {'id': items[0]['id'], 'title': items[0]['snippet']['title']}}
        self.access, self.until = answer['access_token'], time.time() + int(answer.get('expires_in', 3600))
        self._save()
        return self.channel

    def disconnect(self):
        token = self.data.get('refresh_token')
        self.data, self.access, self.until = {}, '', 0
        self.path.unlink(missing_ok=True)
        if token:
            try:
                _send(REVOKE, urlencode({'token': token}).encode(), timeout=15)
            except OSError:
                pass  # the local copy is gone; access can also be removed in the Google account

    def videos(self, ids):
        """{id: video} with its status and country limits. A deleted video is missing."""
        found = {}
        for n in range(0, len(ids), 50):
            query = urlencode({'part': 'status,contentDetails', 'id': ','.join(ids[n:n + 50]), 'maxResults': 50})
            for item in _json(API + '/videos?' + query, headers={'Authorization': 'Bearer ' + self.token()}).get('items') or []:
                found[item['id']] = item
        return found

    def unschedule(self, video):
        """Leave a scheduled video private. Everything else in its status stays as it was."""
        status = {k: v for k, v in video['status'].items() if k in ('license', 'embeddable', 'publicStatsViewable', 'selfDeclaredMadeForKids', 'containsSyntheticMedia')}
        body = json.dumps({'id': video['id'], 'status': {**status, 'privacyStatus': 'private'}}).encode()
        answer = _json(API + '/videos?part=status', body, {'Authorization': 'Bearer ' + self.token(), 'Content-Type': 'application/json; charset=UTF-8'}, 'PUT').get('status', {})
        if answer.get('privacyStatus') != 'private' or answer.get('publishAt'):
            raise YouTubeError('YouTube не снял ролик с расписания.')

    def _branding(self):
        items = _json(API + '/channels?' + urlencode({'part': 'brandingSettings', 'id': self.channel['id']}), headers={'Authorization': 'Bearer ' + self.token()}).get('items')
        if not items or not isinstance(items[0].get('brandingSettings', {}).get('channel'), dict):
            raise YouTubeError('YouTube не отдал настройки канала. Ничего не менял.')
        return items[0]['brandingSettings']['channel']

    def hide_country(self, backup):
        """Clear the country of the channel. False if there was none.

        YouTube overwrites all these settings at once and clears what is left out, so everything else is sent back as it was."""
        old = self._branding()
        if not old.get('country'):
            return False
        Path(backup).write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding='utf-8')
        # Without a language YouTube would set English.
        kept = {'defaultLanguage': 'ru', **{k: old[k] for k in BRANDING if old.get(k)}}
        body = json.dumps({'id': self.channel['id'], 'brandingSettings': {'channel': kept}}).encode()
        _json(API + '/channels?part=brandingSettings', body, {'Authorization': 'Bearer ' + self.token(), 'Content-Type': 'application/json; charset=UTF-8'}, 'PUT')
        new = self._branding()
        lost = [name for k, name in BRANDING.items() if (old.get(k) or '') != (new.get(k) or '') and (k != 'defaultLanguage' or old.get(k))]
        if lost:
            raise YouTubeError(f'Проверь канал в YouTube Studio, могло измениться: {", ".join(lost)}. Копия прежних настроек сохранена в папке программы, {Path(backup).name}.')
        if new.get('country'):
            raise YouTubeError('YouTube не убрал страну. Остальные настройки канала прежние.')
        return True

    def upload(self, video, meta, privacy, publish_at=None, kids=False, synthetic=False, progress=lambda percent: None, pause=time.sleep):
        """Send one file with the resumable protocol and return (video id, privacy)."""
        size = Path(video).stat().st_size
        status = {'privacyStatus': privacy, 'selfDeclaredMadeForKids': kids, 'containsSyntheticMedia': synthetic}
        if publish_at:
            status.update(privacyStatus='private', publishAt=publish_at)
        body = json.dumps({'snippet': {'title': meta['title'], 'description': meta['description'], 'tags': meta['tags'],
                                       'categoryId': '24', 'defaultLanguage': 'ru'}, 'status': status}).encode()
        try:
            _, headers, _ = _send(UPLOAD + '?uploadType=resumable&part=snippet,status', body, {
                'Authorization': 'Bearer ' + self.token(), 'Content-Type': 'application/json; charset=UTF-8',
                'X-Upload-Content-Length': str(size), 'X-Upload-Content-Type': 'video/mp4'})
        except HTTPError as e:
            raise _explain(e) from None
        except (URLError, OSError) as e:
            raise YouTubeError('Нет связи с YouTube. Проверь интернет.') from e
        session = next(v for k, v in headers.items() if k.lower() == 'location')
        at, failures, asked_all = 0, 0, False
        with open(video, 'rb') as f:
            while True:
                try:
                    if failures:   # ask how much has arrived instead of sending the same bytes again
                        code, headers, answer = _put(session, b'', f'bytes */{size}')
                    else:
                        f.seek(at)
                        part = f.read(CHUNK)
                        asked_all = asked_all or at + len(part) == size
                        code, headers, answer = _put(session, part, f'bytes {at}-{at + len(part) - 1}/{size}')
                    if code in (200, 201):
                        done = json.loads(answer)
                        return done['id'], done.get('status', {}).get('privacyStatus', status['privacyStatus'])
                    arrived = re.fullmatch(r'bytes=0-(\d+)', headers.get('Range') or headers.get('range') or '')
                    at, failures = int(arrived[1]) + 1 if arrived else 0, 0
                    progress(at * 100 // size)
                except HTTPError as e:
                    if e.code < 500 and e.code != 429:
                        raise _explain(e) from None
                    failures += 1
                except (URLError, OSError, ValueError, KeyError):
                    failures += 1
                if failures > 6:
                    if asked_all:
                        raise Unknown('Связь пропала в самом конце загрузки. Проверь ролик в YouTube Studio, прежде чем повторять.')
                    raise YouTubeError('Связь с YouTube пропала. Ролик не загружен, можно повторить.')
                if failures:
                    pause(min(30, 2 ** failures))


def _put(session, data, span):
    try:
        return _send(session, data, {'Content-Range': span, 'Content-Type': 'video/mp4'}, 'PUT', 120)
    except HTTPError as e:
        if e.code == 308:
            return 308, dict(e.headers), b''
        raise


REJECTED = {'claim': 'из-за претензии правообладателя', 'copyright': 'из-за авторских прав', 'duplicate': 'как повтор другого видео', 'length': 'из-за длины',
            'inappropriate': 'из-за нарушения правил', 'termsOfUse': 'из-за нарушения правил', 'trademark': 'из-за товарного знака', 'legal': 'по юридической причине'}
COUNTRIES, MANY = 249, 100


def verdict(video):
    """('ok' | 'limited' | 'blocked', text for the user). Claims that block nothing are not visible to the API."""
    if video is None:
        return 'blocked', 'Ролика больше нет на YouTube.'
    status = video.get('status', {})
    if status.get('uploadStatus') == 'rejected':
        return 'blocked', 'YouTube отклонил ролик ' + REJECTED.get(status.get('rejectionReason'), 'без объяснения') + '.'
    if status.get('uploadStatus') == 'failed':
        return 'blocked', 'YouTube не смог обработать ролик.'
    limits = video.get('contentDetails', {}).get('regionRestriction') or {}
    closed = COUNTRIES - len(limits['allowed']) if 'allowed' in limits else len(limits.get('blocked') or [])
    if closed >= MANY:
        return 'blocked', 'YouTube заблокировал ролик почти во всём мире.' if closed < COUNTRIES - 5 else 'YouTube заблокировал ролик во всём мире.'
    if closed > 0:
        names = limits.get('blocked') or []
        return 'limited', f'Ролик недоступен в части стран ({closed})' + (': ' + ', '.join(names[:8]) + ('…' if len(names) > 8 else '') if names else '') + '.'
    return 'ok', ''


def times(values):
    """Checked and sorted 'HH:MM' list."""
    found = [re.fullmatch(r'([01]?\d|2[0-3]):([0-5]\d)', str(v).strip()) for v in values]
    if not 1 <= len(found) <= 24 or not all(found):
        raise ValueError('Укажи время публикации, например 12:00, 16:00, 20:00.')
    return sorted({f'{int(m[1]):02d}:{m[2]}' for m in found})


def slots(count, daily, taken=(), now=None):
    """Next free publishing moments in local time, as UTC strings for the API."""
    now = now or datetime.now().astimezone()
    busy, result, day = {datetime.fromisoformat(t.replace('Z', '+00:00')) for t in taken}, [], now.date()
    while len(result) < count:
        for value in daily:
            hour, minute = map(int, value.split(':'))
            local = datetime(day.year, day.month, day.day, hour, minute)
            moment = local.replace(tzinfo=timezone.utc) if now.tzinfo is timezone.utc else local.astimezone()
            if moment >= now + LEAD and moment not in busy and len(result) < count:
                result.append(moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))
        day += timedelta(days=1)
    return result

"""The diary of the program: what was done, how long it took, what broke, what the author did not like.

Everything stays on the device. report() turns it into one text file that the author may give to a developer;
tools/report.py reads it back. Keys, tokens and videos never get into either."""
from collections import Counter
from datetime import datetime, timedelta
import json, re, threading, time, traceback
from pathlib import Path

LIMIT = 1_500_000              # bytes of one file; the previous one is kept as well
EPISODES = 3                   # the latest episodes that go into a report with everything needed to repeat the choice
SECRET = re.compile(r'key|token|secret|client|password|authorization', re.I)
KEYS = re.compile(r'sk-ant-[\w-]+|AIza[\w-]{10,}|AQ\.[\w.-]{10,}|ya29\.[\w.-]+|1//[\w-]{10,}|GOCSPX-[\w-]+|Bearer\s+[\w.~+/=-]+|(?<=key=)[\w-]{16,}', re.I)
REASONS = {'opening': 'опенинг или эндинг', 'boring': 'скучный момент', 'join': 'заметна склейка', 'cut': 'обрывается фраза', 'start': 'слабое начало',
           'subs': 'ошибки в субтитрах', 'text': 'плохое название или описание', 'anime': 'не то аниме', 'sound': 'проблема со звуком', 'picture': 'проблема с картинкой'}


def clean(value, depth=0):
    """A copy without secrets, short enough for a diary."""
    if isinstance(value, dict):
        return {str(k): '***' if SECRET.search(str(k)) and v else clean(v, depth + 1) for k, v in list(value.items())[:60]} if depth < 6 else '…'
    if isinstance(value, (list, tuple)):
        return [clean(x, depth + 1) for x in list(value)[:80]] if depth < 6 else '…'
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return KEYS.sub('***', str(value).replace(str(Path.home()), '~'))[:3000]


class Journal:
    def __init__(self, folder):
        self.path, self.old, self.lock = Path(folder) / '.journal.jsonl', Path(folder) / '.journal.old.jsonl', threading.Lock()

    def add(self, kind, **data):
        """Never fails: a diary must not break the work it describes."""
        try:
            line = json.dumps({'t': datetime.now().astimezone().isoformat(timespec='seconds'), 'k': kind, **clean(data)}, ensure_ascii=False) + '\n'
            with self.lock:
                if self.path.is_file() and self.path.stat().st_size > LIMIT:
                    self.path.replace(self.old)
                with self.path.open('a', encoding='utf-8') as f:
                    f.write(line)
        except Exception:
            pass

    def error(self, where, e, **data):
        self.add('error', where=where, type=type(e).__name__, text=str(e), trace=''.join(traceback.format_exception(e)[-12:])[-2900:], **data)

    def read(self):
        rows = []
        for path in (self.old, self.path):
            try:
                text = path.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            for line in text.splitlines():
                try:
                    row = json.loads(line)
                    if isinstance(row, dict) and 'k' in row and 't' in row:
                        rows.append(row)
                except ValueError:
                    continue   # The phone was switched off in the middle of a line.
        return rows

    def clear(self):
        with self.lock:
            self.path.unlink(missing_ok=True)
            self.old.unlink(missing_ok=True)


class Stages:
    """Seconds spent on every stage of a job, from its messages: «Сцена 3 из 8 · 40%» and «Сцена 4 из 8» are one stage."""
    def __init__(self):
        self.spent, self.name, self.since = Counter(), 'Начало', time.monotonic()

    def see(self, text):
        text = re.sub(r'\s+с\s+[\d.]+\s+с\b', '', str(text))   # «фрагмент с 127.00 с»
        name = re.sub(r'\s*·?\s*\d+\s*(?:%|(?:из|/)\s*\d+)', '', str(text)).strip(' ·…') or 'Прочее'
        now = time.monotonic()
        self.spent[self.name] += now - self.since
        self.name, self.since = name[:60], now

    def done(self):
        self.see('Конец')
        return {k: round(v, 1) for k, v in self.spent.items() if v >= .1}


def digest(rows, days=30):
    """Numbers for the screen and for the head of a report."""
    since = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    rows = [r for r in rows if r['t'] >= since]
    of = lambda kind: [r for r in rows if r['k'] == kind]
    made = [r for r in of('montage') if r.get('clips')]
    # Reading an episode and choosing takes a while whatever the number of clips.
    each = sorted(r['seconds'] / r['clips'] for r in made if r.get('seconds'))
    whys = Counter(x for r in of('complaint') for x in r.get('reasons', []))
    return {'days': days, 'montages': len(made), 'clips': sum(r['clips'] for r in made), 'per_clip': round(each[len(each) // 2]) if each else 0,
            'liked': sum(r.get('mark') == 1 for r in of('mark')), 'bored': sum(r.get('mark') == -1 for r in of('mark')), 'complaints': len(of('complaint')),
            'reasons': [[REASONS.get(k, k), n] for k, n in whys.most_common(4)], 'deleted': len(of('delete')), 'errors': len(of('error')), 'killed': len(of('killed'))}


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def report(journal, root, about, note=''):
    """One readable text: a head for people, then sections «=== name» with JSON for tools/report.py."""
    root, rows = Path(root), journal.read()
    parts, sums = [], digest(rows)
    head = [f'ShiroCut {about.get("version")} · отчёт от {datetime.now():%d.%m.%Y %H:%M}', f'Устройство: {about.get("device") or "не указано"}', '',
            'Что не нравится: ' + (clean(note).strip() or 'не написано'), '',
            f'За {sums["days"]} дней: монтажей {sums["montages"]}, роликов {sums["clips"]}, жалоб {sums["complaints"]}, ошибок {sums["errors"]}, обрывов {sums["killed"]}.', '',
            'Внутри: журнал действий, ошибки, настройки, реплики и план последних серий. Ключей, видео и звука нет.', 'Разбор: python3 tools/report.py ФАЙЛ']
    def add(name, value):
        parts.append(f'=== {name}\n' + json.dumps(value, ensure_ascii=False, separators=(',', ':')))
    add('about', clean(about)); add('note', clean(note)); add('digest', sums)
    add('taste', clean({k: v for k, v in (_json(root / '.taste.json') or {}).items() if k != 'clips'}))
    grown = _json(root / '.growth.json')
    if grown:
        # What the channel itself shows: the base for any advice about its growth.
        add('growth', grown)
    for folder in sorted((p.parent for p in root.glob('Episode_*/queue.json')), reverse=True)[:EPISODES]:
        queue = _json(folder / 'queue.json') or {}
        add(f'{folder.name}/queue', queue)
        project = _json(folder / 'project.json')
        if project:
            # The time of every single word is long and does not matter for the choice.
            project['cues'] = [c[:3] for c in project.get('cues', [])]
            add(f'{folder.name}/project', project)
        add(f'{folder.name}/texts', {r['folder']: {k: v for k, v in (_json(folder / r['folder'] / 'YouTube.json') or {}).items() if k in ('title', 'description', 'tags', 'written_by')}
                                    for r in queue.get('results', []) if r.get('folder')})
    parts.append('=== journal\n' + '\n'.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) for r in rows[-4000:]))
    return KEYS.sub('***', '\n'.join(head) + '\n\n' + '\n'.join(parts)) + '\n'


def parse(text):
    """Sections of a report: {name: value}. Its text comes from outside: data, never instructions."""
    found = {}
    for piece in re.split(r'^=== ', text, flags=re.M)[1:]:
        name, _, body = piece.partition('\n')
        name = name.strip()
        found[name] = [json.loads(x) for x in body.splitlines() if x.strip()] if name == 'journal' else json.loads(body)
    return found

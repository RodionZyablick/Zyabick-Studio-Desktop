"""Read a report that the author has sent from the program.

python3 tools/report.py FILE             a summary: errors, complaints, edits, songs, times
python3 tools/report.py FILE --out DIR   also every section as its own file: DIR/Episode_…/project.json and so on"""
from collections import Counter
from pathlib import Path
import json, re, sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import journal

clock = lambda t: f'{int(t) // 60}:{int(t) % 60:02d}'


def show(x):
    about = x['about']
    print(f"Версия {about.get('version')}, {about.get('device')}\nСлова автора: {x['note'] or '—'}\nНастройки: {json.dumps(about.get('settings'), ensure_ascii=False)}")
    print('Итоги:', json.dumps(x['digest'], ensure_ascii=False))
    rows = x['journal']
    of = lambda kind: [r for r in rows if r['k'] == kind]
    errors = Counter((r.get('where'), r.get('type'), str(r.get('text'))[:160]) for r in of('error'))
    print(f'\nОШИБКИ ({sum(errors.values())})')
    for (where, kind, text), n in errors.most_common(12):
        print(f'  {n}× {where}: {kind}: {text}')
    if of('error'):
        print('  последняя целиком:\n   ', str(of('error')[-1].get('trace', '')).strip().replace('\n', '\n    '))
    for name, title in (('killed', 'ОБРЫВЫ ПРОЦЕССА'), ('crash', 'ВЫЛЕТЫ')):
        for r in of(name)[-5:]:
            print(f"\n{title} {r['t']}: {str(r.get('text'))[:700]}")
    print('\nЖАЛОБЫ НА РОЛИКИ')
    for r in of('complaint'):
        print(f"  {r['t'][:16]} {r.get('work')} {r.get('episode')}/{r.get('clip')}: {', '.join(journal.REASONS.get(k, k) for k in r.get('reasons', []))} · {r.get('text') or ''}")
        print('     фрагменты', [f'{clock(a)}–{clock(b)}' for a, b in r.get('spans') or []], 'песни', r.get('songs'), 'признаки', r.get('features'))
    print('\nПРАВКИ ТЕКСТОВ')
    for r in of('edit')[-15:]:
        print(f"  было:  {r['before'].get('title')}\n  стало: {r['after'].get('title')}")
    grown = x.get('growth')
    if grown:
        print('\nКАНАЛ', grown.get('at'), json.dumps({k: grown['found'].get(k) for k in ('count', 'usual', 'works', 'hours', 'notes')}, ensure_ascii=False))
        print('  названия', grown.get('lessons'), 'за 30 дней', grown.get('exact'), 'удержание', grown.get('kept'))
        for v in grown['found'].get('top', []):
            print(f"  {v['views']:>9} {v['title']}")
    print('\nМОНТАЖИ')
    for r in of('montage')[-10:]:
        print(f"  {r['t'][:16]} {r.get('work')}: роликов {r.get('clips')}, {r.get('seconds')} с, песни {r.get('songs')}, этапы {r.get('stages')}")


def main():
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    found = journal.parse(Path(args[0]).read_text(encoding='utf-8'))
    show(found)
    if '--out' in args:
        out = Path(args[args.index('--out') + 1])
        for name, value in found.items():
            # Names come from the file: only the known shape reaches the disk.
            if re.fullmatch(r'(?:Episode_[0-9a-f_]+/)?[a-z]+', name):
                path = out / (name + '.json')
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        print(f'\nРазделы лежат в {out}')


if __name__ == '__main__':
    main()

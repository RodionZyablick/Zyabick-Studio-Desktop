"""Upload selected, reviewed files to PRIVATE on Zyablick, with one OAuth flow."""
from argparse import ArgumentParser
from datetime import datetime, timezone
import hashlib,json,re,sys
from pathlib import Path
from episode import write_json
from upload_private import preflight,selected_channel,payload,SCOPES

def choose(root,indexes):
    manifest=json.loads((root/'queue.json').read_text(encoding='utf-8'))
    if manifest.get('privacy')!='local_only':raise ValueError('Неверный формат queue.json.')
    ready={r['folder'] for r in manifest['results'] if r['state']=='ready_for_review'}
    if not indexes or any(not 1<=n<=20 for n in indexes):raise ValueError('Укажи номера готовых Shorts от 1 до 20.')
    found=[]
    for n in dict.fromkeys(indexes):
        name=f'Short_{n:02d}'; folder=(root/name).resolve()
        if name not in ready or folder.parent!=root:raise ValueError(f'{name} не готов к загрузке.')
        v,m=preflight(folder)
        if (folder/'upload-pending.json').exists() or (folder/'upload-receipt.json').exists():
            raise ValueError(f'{name} уже загружен или результат предыдущей загрузки неясен. Проверь Studio.')
        sha=hashlib.sha256()
        with v.open('rb') as f:
            for b in iter(lambda:f.read(1024*1024),b''):sha.update(b)
        found.append((folder,v,m,sha.hexdigest()))
    prior=[]
    for p in (root/'queue.json').parent.glob('Short_*/upload-*.json'):
        if p.name in ('upload-pending.json','upload-receipt.json'):
            prior.append(json.loads(p.read_text(encoding='utf-8')).get('sha256'))
    digests=[x[-1] for x in found]
    if len(set(digests))!=len(digests) or set(digests)&set(prior):
        raise ValueError('Обнаружены одинаковые видео или файл ранее загружался в этой очереди.')
    return found

def authorize(client,scopes):
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    flow=InstalledAppFlow.from_client_secrets_file(str(client),scopes)
    creds=flow.run_local_server(port=0,timeout_seconds=180,authorization_prompt_message='В браузере выбери именно канал Zyablick.')
    return build('youtube','v3',credentials=creds,cache_discovery=False)

def upload(service,channel,entry,kids,synthetic,media_factory,progress=print):
    folder,video,meta,sha=entry
    pending=folder/'upload-pending.json';receipt=folder/'upload-receipt.json'
    state={'channel_id':channel['id'],'sha256':sha,'created_at':datetime.now(timezone.utc).isoformat()}
    if receipt.exists():raise ValueError('Квитанция загрузки уже есть.')
    with pending.open('x',encoding='utf-8') as f:json.dump(state,f)
    req=service.videos().insert(part='snippet,status',body=payload(meta,kids,synthetic),
        media_body=media_factory(str(video),mimetype='video/mp4',chunksize=8*1024*1024,resumable=True),notifySubscribers=False)
    result=None
    while result is None:
        p,result=req.next_chunk(num_retries=2)
        if p is not None:progress(f'{folder.name}: {p.progress():.0%}')
    state.update(video_id=result['id'],privacy=result.get('status',{}).get('privacyStatus'))
    write_json(receipt,state)
    pending.unlink()
    if state['privacy']!='private':
        raise RuntimeError('Ответ получен, но режим Private не подтверждён. Остальные загрузки остановлены.')
    return state['video_id']

def main():
    p=ArgumentParser(description='Приватно загрузить выбранные и проверенные Shorts из одной очереди.')
    p.add_argument('queue',type=Path);p.add_argument('--only',nargs='+',required=True,type=int)
    p.add_argument('--client',type=Path,required=True);p.add_argument('--channel-id',required=True)
    p.add_argument('--made-for-kids',required=True,choices=('yes','no'));p.add_argument('--synthetic',required=True,choices=('yes','no'))
    a=p.parse_args()
    if not re.fullmatch(r'UC[\w-]{22}',a.channel_id):p.error('Укажи точный идентификатор канала UC…')
    batch=choose(a.queue.resolve(),a.only)
    from googleapiclient.http import MediaFileUpload
    with authorize(a.client,SCOPES) as api:
        channel=selected_channel(api,a.channel_id)
        print(f"Канал: {channel['snippet']['title']} ({channel['id']}). Все загрузки PRIVATE.")
        print(f'Для детей: {a.made_for_kids}. Синтетический материал: {a.synthetic}.')
        for folder,_,m,_ in batch:
            print(f"\n{folder.name} · {m['title']}\n{m['description']}\nТеги: {', '.join(m['tags'])}")
        if input(f'Проверил каждый MP4, права и метаданные? Введи PRIVATE {len(batch)}: ').strip()!=f'PRIVATE {len(batch)}':
            print('Загрузка отменена.');return
        for entry in batch:
            v=upload(api,channel,entry,a.made_for_kids=='yes',a.synthetic=='yes',MediaFileUpload)
            print(f'Приватная загрузка: https://studio.youtube.com/video/{v}/edit')

if __name__=='__main__':
    try:main()
    except Exception as e:
        sys.exit(f'Ошибка YouTube API: HTTP {e.resp.status}. Если есть upload-pending.json, проверь Studio до повтора.' if hasattr(e,'resp') else str(e))

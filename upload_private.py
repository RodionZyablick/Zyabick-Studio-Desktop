"""Explicit private-only YouTube upload. No public publishing or scheduling."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import os

EXPECTED_HANDLE='@zyablick_fynch'
SCOPES=['https://www.googleapis.com/auth/youtube.upload','https://www.googleapis.com/auth/youtube.readonly']

def preflight(folder):
    p=folder/'Short_Final.mp4'
    if not p.is_file() or not p.stat().st_size:
        raise ValueError('Нет готового Short_Final.mp4.')
    if not (folder/'Short.srt').read_text(encoding='utf-8').strip():
        raise ValueError('Нет субтитров.')
    m=json.loads((folder/'YouTube.json').read_text(encoding='utf-8'))
    if not isinstance(m.get('title'),str) or not 1<=len(m['title'])<=100:
        raise ValueError('Заголовок должен содержать 1–100 символов.')
    if not isinstance(m.get('description'),str) or len(m['description'].encode())>5000:
        raise ValueError('Описание превышает ограничение YouTube.')
    if not isinstance(m.get('tags'),list) or any(not isinstance(t,str) or not t.strip() for t in m['tags']):
        raise ValueError('Теги должны быть списком непустых строк.')
    if sum(len(t)+3 for t in m['tags'])>450:
        raise ValueError('Слишком много тегов.')
    return p,m

def selected_channel(service, expected_id):
    response=service.channels().list(part='snippet',mine=True,maxResults=50).execute()
    items=response.get('items',[])
    if len(items)!=1 or response.get('nextPageToken'):
        raise ValueError('Не удалось однозначно определить канал. Повтори вход, выбрав нужный канал.')
    channel=items[0]
    handle=channel['snippet'].get('customUrl','').lower().lstrip('@')
    if channel['id']!=expected_id or (handle and handle!=EXPECTED_HANDLE.lstrip('@')):
        raise ValueError('Вход выполнен в другой канал. Загрузка отменена.')
    return channel

def payload(meta, made_for_kids, synthetic):
    return {'snippet':{'title':meta['title'],'description':meta['description'],'tags':meta['tags'],
                       'categoryId':'24','defaultLanguage':'ru'},
            'status':{'privacyStatus':'private','selfDeclaredMadeForKids':made_for_kids,'containsSyntheticMedia':synthetic}}

def main():
    p=argparse.ArgumentParser(description='Загрузить проверенный Short только как приватное видео.')
    p.add_argument('folder',type=Path)
    p.add_argument('--client',type=Path,required=True,help='OAuth Client JSON (Desktop app)')
    p.add_argument('--channel-id',required=True,help='UC… из настроек твоего канала')
    p.add_argument('--made-for-kids',required=True,choices=('yes','no'))
    p.add_argument('--synthetic',required=True,choices=('yes','no'))
    a=p.parse_args()
    if not a.channel_id.startswith('UC') or len(a.channel_id)!=24:p.error('Нужен точный Channel ID (UC…).')
    folder=a.folder.resolve()
    video,meta=preflight(folder)
    receipt=folder/'upload-receipt.json'; pending=folder/'upload-pending.json'
    if receipt.exists() or pending.exists():
        raise RuntimeError('Уже есть результат или незавершённая загрузка. Не повторяй, пока не проверишь YouTube Studio.')
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    flow=InstalledAppFlow.from_client_secrets_file(str(a.client),SCOPES)
    creds=flow.run_local_server(port=0,authorization_prompt_message='Выбери канал Zyablick в открытом браузере.')
    with build('youtube','v3',credentials=creds,cache_discovery=False) as service:
        channel=selected_channel(service,a.channel_id)
        print(f"Канал: {channel['snippet']['title']} ({channel['id']})")
        print(f"Ролик: {meta['title']}\nОписание: {meta['description']}\nТеги: {', '.join(meta['tags'])}")
        print(f"Аудитория — для детей: {a.made_for_kids}. Синтетический материал: {a.synthetic}. Видимость: PRIVATE.")
        if input('Проверил ролик и права? Для приватной загрузки введи PRIVATE: ').strip()!='PRIVATE':
            print('Загрузка отменена.');return
        with video.open('rb') as f:
            sha=hashlib.sha256()
            for block in iter(lambda:f.read(1024*1024),b''):sha.update(block)
        state={'channel_id':channel['id'],'sha256':sha.hexdigest(),'created_at':datetime.now(timezone.utc).isoformat()}
        with pending.open('x',encoding='utf-8') as f:json.dump(state,f,ensure_ascii=False)
        req=service.videos().insert(part='snippet,status',body=payload(meta,a.made_for_kids=='yes',a.synthetic=='yes'),
                                    media_body=MediaFileUpload(str(video),mimetype='video/mp4',chunksize=8*1024*1024,resumable=True),
                                    notifySubscribers=False)
        result=None
        while result is None:
            progress,result=req.next_chunk(num_retries=2)
            if progress is not None:print(f"Приватная загрузка: {progress.progress():.0%}",flush=True)
        state['video_id']=result['id'];state['privacy']=result.get('status',{}).get('privacyStatus')
        tmp=folder/'upload-receipt.tmp'
        tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
        os.replace(tmp,receipt)
        pending.unlink()
        if state['privacy']!='private':
            raise RuntimeError('Загрузка получена, но приватность не подтверждена. Проверь YouTube Studio.')
        print('Приватное видео загружено. Проверь обработку и ограничения в Studio.')
        print(f"https://studio.youtube.com/video/{state['video_id']}/edit")

if __name__=='__main__':
    try:main()
    except Exception as e:
        # Do not echo Google API payloads which can include upload session URLs.
        if hasattr(e,'resp'):
            raise SystemExit(f'Ошибка YouTube API: HTTP {e.resp.status}. Если есть upload-pending.json, сначала проверь Studio.')
        raise SystemExit(str(e))

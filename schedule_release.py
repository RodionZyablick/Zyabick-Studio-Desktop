"""Only after a human checks the specific private item in Studio."""
from argparse import ArgumentParser
from datetime import datetime,timedelta,timezone
import json,re,sys
from pathlib import Path
from batch_upload import authorize
from upload_private import selected_channel
from episode import write_json

FORCE_SSL=['https://www.googleapis.com/auth/youtube.force-ssl']
WRITABLE=('embeddable','license','publicStatsViewable','selfDeclaredMadeForKids','containsSyntheticMedia')

def utc_date(raw,now=None):
    value=datetime.fromisoformat(raw.replace('Z','+00:00'))
    if value.tzinfo is None:raise ValueError('Укажи смещение часового пояса, например +02:00.')
    value=value.astimezone(timezone.utc)
    if value<(now or datetime.now(timezone.utc))+timedelta(minutes=15):
        raise ValueError('Дата должна быть будущей, минимум через 15 минут.')
    return value.isoformat(timespec='seconds').replace('+00:00','Z')

def candidate(api,video_id,channel_id):
    items=api.videos().list(part='snippet,status,processingDetails',id=video_id).execute().get('items',[])
    if len(items)!=1:raise ValueError('Приватное видео по квитанции не найдено.')
    v=items[0];s=v.get('status',{})
    if v.get('snippet',{}).get('channelId')!=channel_id:raise ValueError('Ролик принадлежит другому каналу.')
    if s.get('privacyStatus')!='private' or s.get('publishAt'):raise ValueError('Ролик уже не приватный либо дата выхода уже задана.')
    if s.get('uploadStatus')!='processed' or v.get('processingDetails',{}).get('processingStatus')!='succeeded':
        raise ValueError('YouTube ещё не закончил успешную обработку; не планирую выход.')
    return v

def set_schedule(api,v,when):
    # Update the status part only. The metadata snippet is not modified.
    status={k:v['status'][k] for k in WRITABLE if k in v['status']}
    status.update(privacyStatus='private',publishAt=when)
    return api.videos().update(part='status',body={'id':v['id'],'status':status}).execute()

def main():
    p=ArgumentParser(description='Запланировать один ранее приватно загруженный Short после проверки в Studio.')
    p.add_argument('folder',type=Path);p.add_argument('--at',required=True);p.add_argument('--client',required=True,type=Path)
    a=p.parse_args();folder=a.folder.resolve();when=utc_date(a.at)
    if (folder/'publish-receipt.json').exists():raise ValueError('Расписание уже сохранено.')
    receipt=json.loads((folder/'upload-receipt.json').read_text(encoding='utf-8'))
    vid=receipt['video_id'];cid=receipt['channel_id']
    if receipt.get('privacy')!='private' or not re.fullmatch(r'[\w-]{11}',vid):raise ValueError('Нужна подтверждённая приватная загрузка.')
    with authorize(a.client,FORCE_SSL) as api:
        ch=selected_channel(api,cid)
        v=candidate(api,vid,cid)
        print(f"{ch['snippet']['title']} · {v['snippet']['title']}\nhttps://studio.youtube.com/video/{vid}/edit")
        print(f'Публичный выход запланируется на {when} UTC, не прямо сейчас. API не подтверждает отсутствие претензий Content ID.')
        if input(f'В Studio проверены права, ограничения и сам ролик? Введи SCHEDULE {vid}: ').strip()!=f'SCHEDULE {vid}':
            print('Расписание не изменено.');return
        # Re-check ownership, processing and date after the interactive pause.
        v=candidate(api,vid,cid);when=utc_date(a.at)
        result=set_schedule(api,v,when).get('status',{})
        if not result.get('publishAt') or datetime.fromisoformat(result['publishAt'].replace('Z','+00:00'))!=datetime.fromisoformat(when.replace('Z','+00:00')):
            raise ValueError('API не подтвердил дату. Проверь Studio перед повтором.')
        if result.get('privacyStatus')!='private':raise ValueError('API не подтвердил приватность до даты. Проверь Studio.')
        write_json(folder/'publish-receipt.json',{'video_id':vid,'publish_at':when})
        print(f'Дата публикации подтверждена: {when}')

if __name__=='__main__':
    try:main()
    except Exception as e:
        sys.exit(f'Ошибка YouTube API: HTTP {e.resp.status}. Проверь Studio перед повтором.' if hasattr(e,'resp') else str(e))

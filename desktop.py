"""Desktop window for the single-user, local Zyabick engine."""
import argparse
import secrets
import sys
from pathlib import Path
import threading
from app import Desk, Server, EXT, adjacent_srt, single_instance

class NativeDialog:
    def __init__(self, desk, engine):
        self._desk, self._engine, self._window = desk, engine, None
        self._picked = None

    def pick_video(self, session):
        # The bridge is callable only by a page that knows this session's token.
        if not isinstance(session,str) or not secrets.compare_digest(session.encode(),self._desk.secret.encode()):
            return None
        dialog=self._engine.FileDialog.OPEN
        items=self._window.create_file_dialog(dialog_type=dialog, allow_multiple=False,
                   file_types=('Видео (*.mp4;*.mkv;*.mov;*.avi;*.webm;*.m4v;*.ts)',))
        if not items:
            return None
        path=Path(items[0]).resolve()
        if not path.is_file() or path.suffix.lower() not in EXT-{'.srt','.json'}:
            raise ValueError('Этот формат не поддерживается.')
        ident=secrets.token_hex(12)
        with self._desk.lock:
            # A native selection references the original. It is never modified or removed.
            if self._picked and not self._desk.active:
                self._desk.inputs.pop(self._picked,None)
                self._desk.native_inputs.discard(self._picked)
            self._picked=ident
            self._desk.inputs[ident]=(path,path.name[:210])
            self._desk.native_inputs.add(ident)
        side=adjacent_srt(path)
        return {'id':ident,'name':path.name,'sidecar':side.name if side else None}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--data',type=Path,default=Path.home()/'Zyabick-Exports')
    a=p.parse_args()
    try:
        import webview
    except ImportError as e:
        raise RuntimeError('Не установлен компонент окна. Запусти SETUP.cmd или установи зависимости.') from e
    with single_instance(a.data), Server(Desk(a.data)) as server:
        background=threading.Thread(target=server.serve_forever,daemon=True)
        background.start()
        server.desk.watch()
        api=NativeDialog(server.desk,webview)
        webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER']=True
        api._window=webview.create_window('ShiroCut',url=f'http://{server.host}/#{server.desk.secret}',
                     js_api=api,width=1300,height=880,min_size=(850,620),background_color='#111019',text_select=True)
        try:
            webview.start(gui='edgechromium' if sys.platform=='win32' else None,private_mode=True,debug=False)
        finally:
            server.shutdown()
if __name__=='__main__':
    try:main()
    except RuntimeError as e:sys.exit(str(e))

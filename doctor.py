"""Read-only local prerequisites report. No tokens or source video paths."""
from importlib.util import find_spec
import platform, sys
from pathlib import Path
import autocut
from windows_setup import verify

def check():
    lines=['Zyabick Studio Desktop 0.5.2','System: '+platform.system()+' '+platform.release(),
           'Architecture: '+platform.machine(), 'Python: '+platform.python_version()]
    for label,package in [('Desktop window','webview'),('Speech','faster_whisper'),('YouTube','googleapiclient')]:
        lines.append(label+': '+('available' if find_spec(package) else 'not installed'))
    try:
        verify([autocut.binary('ffmpeg'),autocut.binary('ffprobe')])
        lines.append('FFmpeg/FFprobe: ready (libx264 + libass)')
    except Exception:
        lines.append('FFmpeg/FFprobe: missing or incompatible. Run START.cmd to install the pinned version.')
    if sys.platform=='win32':
        # Windows check is deliberately read-only; pywebview verifies runtime at launch.
        try:
            import winreg
            guid='{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
            paths=[r'SOFTWARE\Microsoft\EdgeUpdate\Clients'+'\\'+guid,r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients'+'\\'+guid]
            installed=False
            for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
                for p in paths:
                    try:
                        with winreg.OpenKey(hive,p) as h:
                            version,_=winreg.QueryValueEx(h,'pv')
                            if version and version!='0.0.0.0':installed=True
                    except OSError:pass
            lines.append('WebView2: '+('registry entry found' if installed else 'not detected; open Microsoft WebView2 runtime page if the window fails'))
        except Exception:lines.append('WebView2: not confirmed')
    return '\n'.join(lines)+'\n'

if __name__=='__main__':
    report=check()
    (Path(__file__).resolve().parent/'START-CHECK.txt').write_text(report,encoding='utf-8')
    print(report)

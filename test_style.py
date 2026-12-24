import json,os,re,struct,subprocess,tempfile,unittest
from pathlib import Path
import autocut,episode,studio,styles,titles
from studio import Cue

class Captions(unittest.TestCase):
    def ass(self,cues,**kw):
        with tempfile.TemporaryDirectory() as d:
            studio.karaoke_files(Path(d),cues,**kw)
            return (Path(d)/'Short.ass').read_text(encoding='utf-8'),(Path(d)/'Short.srt').read_text(encoding='utf-8')
    def test_words_light_up_one_by_one(self):
        ass,srt=self.ass([Cue(1,4,'Я запущу это, славное кресло!')],accent='#FFF000')
        lines=re.findall(r'Dialogue: 0,([^,]+),([^,]+),.*?,,0,0,0,,(.*)',ass)
        self.assertEqual(len(lines),5)
        self.assertEqual([re.search(r'\\1c&H0000F0FF&\}([^{]+)',x[2])[1] for x in lines],['Я','ЗАПУЩУ','ЭТО','СЛАВНОЕ','КРЕСЛО'])
        self.assertEqual([re.sub(r'\{[^}]*\}','',x[2]) for x in lines],['Я ЗАПУЩУ ЭТО']*3+['СЛАВНОЕ КРЕСЛО']*2)
        self.assertTrue(all(a[1]==b[0] for a,b in zip(lines,lines[1:])))
        self.assertIn('Я запущу это\n',srt)
    def test_never_more_than_three_words_or_ass_commands(self):
        groups=studio.phrases(studio.spoken([Cue(0,9,r'один два три четыре — {\pos(1,1)} пять… телекинезом-то выстрелим сейчас')]))
        self.assertTrue(all(1<=len(g)<=3 for g in groups))
        self.assertFalse(re.search(r'[{}\\—]',''.join(w for g in groups for *_,w in g)))
    def test_cut_keeps_only_heard_words(self):
        cue=Cue(10,14,'раз два три четыре',((10,11,'раз'),(11,12,'два'),(12,13,'три'),(13,14,'четыре')))
        [left]=studio.remap([cue],[(11.9,30)])
        self.assertEqual(left.words,'три четыре')
        self.assertAlmostEqual(left.start,.1)
        self.assertEqual(studio.remap([Cue(10,14,'вся фраза')],[(13,30)])[0].words,'вся фраза')
    def test_reads_font_name(self):
        def name(items):
            text=b''.join(t.encode('utf-16-be') for _,t in items);rec=b'';at=0
            for n,t in items:
                size=len(t)*2;rec+=struct.pack('>6H',3,1,0x409,n,size,at);at+=size
            return struct.pack('>HHH',0,len(items),6+len(rec))+rec+text
        table=name([(1,'Мой Шрифт'),(2,'Bold')])
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'a.ttf').write_bytes(b'broken')
            (Path(d)/'b.ttf').write_bytes(b'\0\1\0\0'+struct.pack('>4H',1,0,0,0)+b'name'+struct.pack('>III',0,28,len(table))+table)
            self.assertEqual(studio.own_font(d)[1],('Мой Шрифт',True))

class Texts(unittest.TestCase):
    cues=[Cue(1,3,'Ну.'),Cue(4,6,'Что ты собираешься сделать?'),Cue(8,9,'Не буди во мне зверя...'),Cue(10,20,'Это очень длинная реплика, которая никак не подойдёт для заголовка ролика')]
    def test_title_follows_the_channel(self):
        meta=titles.compose('Dandadan S02E05',self.cues,1)
        self.assertEqual(meta['title'],'ЧТО ТЫ СОБИРАЕШЬСЯ СДЕЛАТЬ?! 👺 #дандадан #аниме #dandadan #zyablick')
        self.assertTrue(any(x.startswith('НЕ БУДИ ВО МНЕ ЗВЕРЯ...') for x in meta['title_candidates']))
    def test_episode_does_not_repeat_hooks(self):
        used=set()
        a,b=(titles.compose('Дандадан',self.cues,n,used=used)['title'] for n in (1,2))
        self.assertNotEqual(a.split('#')[0][:12],b.split('#')[0][:12])
    def test_parts_and_common_title(self):
        meta=titles.compose('магическая битва',[],2,event='Юки против Кендзяку',part=7)
        self.assertRegex(meta['title'],r'^ЮКИ ПРОТИВ КЕНДЗЯКУ! \S+ ЧАСТЬ 7 \S+ #jujutsukaisen')
    def test_limits_and_no_foreign_titles(self):
        for work in [p['name'] for p in titles.load()['titles']]+['Наруто','X'*120]:
            meta=titles.compose(work,[Cue(0,2,'А'*40+' бб!')],1,part=999)
            self.assertLessEqual(titles._length(meta['title']),100)
            self.assertLessEqual(sum(len(t)+3 for t in meta['tags']),450)
            self.assertLessEqual(len(meta['description'].encode()),5000)
            self.assertNotIn('{',meta['description']+meta['title'])
            self.assertEqual(titles.warnings(meta),[],work)
    def test_warns_about_slips(self):
        meta=titles.compose('Дандадан',self.cues)
        meta.update(title=meta['title']+' #zyablick',description='Как вам [Имя персонажа]?',tags=['jjk'])
        self.assertEqual(len(titles.warnings(meta)),3)

class Timing(unittest.TestCase):
    def test_opens_with_a_line(self):
        [(start,_)]=autocut.continuous_plan(60,32,0,60,[5]*120,[(12,15),(20,24)],lead=True)
        self.assertTrue(any(-.05<=a-start<=1 for a in (12,20)),start)

@unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
class Export(unittest.TestCase):
    def test_square_export(self):
        demo=Path(os.environ['ZYABICK_TEST_FIXTURE'])
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'out'
            self.assertEqual(episode.process(demo/'source.mp4',out,'Дандадан',srt=demo/'source.srt',maximum=1,look='zyablick',part=4,width=720,progress=lambda _:None),1)
            clip=out/'Short_01'
            self.assertAlmostEqual(episode.media_check(clip,32,720,height=720),32,delta=.1)
            rate=subprocess.check_output([autocut.binary('ffprobe'),'-v','error','-select_streams','v','-show_entries','stream=avg_frame_rate','-of','csv=p=0',str(clip/'Short_Final.mp4')])
            self.assertEqual(rate.strip(),b'60/1')
            self.assertIn('ЧАСТЬ 4',json.loads((clip/'YouTube.json').read_text(encoding='utf-8'))['title'])
            self.assertEqual([p.name for p in clip.glob('*.mp4')],['Short_Final.mp4'])
            self.assertFalse((clip/'fonts').exists())

if __name__=='__main__':unittest.main()

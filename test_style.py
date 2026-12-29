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
    def test_every_font_is_usable(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'broken.ttf').write_bytes(b'broken')
            self.assertEqual(studio.fonts(d),{})
        have=studio.fonts();self.assertEqual(next(iter(have)),studio.CAPS);self.assertGreaterEqual(len(have),5)
        for f in have.values():
            for c in 'ЁЖЩЪЯIЇЄ09':self.assertIn(ord(c),f.widths,f.family)
            self.assertLess(abs(f.capital/f.unit-.7),.12,f.family)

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
    def test_name_from_a_site(self):
        for work in ('Киберпанк Бегущие по краю 2 сезо ниме сериал онлайн на русском','Киберпанк Бегущие по краю 2 сезон аниме сериал онлайн на русском.mp4','Смотреть аниме Киберпанк Бегущие по краю смотреть онлайн бесплатно в хорошем качестве'):
            self.assertEqual(titles.plain(work),'Киберпанк Бегущие по краю',work)
            self.assertEqual(titles.find(work)['title_tags'][0],'#киберпанк')
        self.assertEqual(titles.numbers('Киберпанк Бегущие по краю 2 сезо ниме сериал')[0],2)
        self.assertEqual(titles.plain('Смотреть аниме Блич 5 серия онлайн'),'Блич');self.assertEqual(titles.plain('Сериал Онлайн'),'Сериал Онлайн')
    def test_a_foreign_line_is_not_a_title(self):
        cues=[studio.Cue(0,2,"Don't you red for?"),studio.Cue(2,4,'Не тебе его убивать!'),studio.Cue(4,6,'Роман, тебе нормально?')]
        self.assertFalse([x for x in titles.phrases(cues) if 'red' in x])
        self.assertTrue(titles.phrases(cues[:1]))
    def test_name_without_the_episode(self):
        for work,name in (('Неизвестный тайтл 5 серия','Неизвестный тайтл'),('[Rel] Наруто - 05 (1080p) [AB12].mkv','Наруто'),('Solo.Leveling.S02E05.1080p.WEB-DL','Solo Leveling'),
                          ('2 сезон 3 серия Блич','Блич'),('Блич 7-я серия','Блич'),('Re:Zero 3rd season','Re:Zero'),('Моб Психо 100','Моб Психо 100'),('Кайдзю № 8','Кайдзю № 8'),
                          ('86','86'),('Ранма 1/2','Ранма 1/2'),('1080p','1080p')):
            self.assertEqual(titles.plain(work),name,work)
        meta=titles.compose('Неизвестный тайтл 5 серия',self.cues)
        self.assertIn('#неизвестныйтайтл ',meta['title']);self.assertNotRegex(json.dumps(meta['tags'],ensure_ascii=False)+meta['description'],r'5\s*серия')
    def test_few_exact_hashtags(self):
        for work in [p['name'] for p in titles.load()['titles']]+['Наруто 5 серия','X'*120]:
            for n in (1,2):
                tags=titles.compose(work,[Cue(0,2,'Окарун, я убью врага!')],n,entities='Момо Аясэ',trends={'tags':['аниме моменты','окарун']})['description'].split('\n\n')[-1].split()
                self.assertLessEqual(len(tags),5);self.assertEqual(tags[-1],'#shorts');self.assertEqual(len(set(tags)),len(tags));self.assertIn('#момоаясэ',tags);self.assertNotIn('#анимемоменты',tags)
        self.assertEqual(tags[0],'#момоаясэ')
        self.assertEqual(titles.compose('Наруто 5 серия',self.cues)['description'].split('\n\n')[-1].split()[0],'#наруто')
    def test_warns_about_slips(self):
        meta=titles.compose('Дандадан',self.cues)
        meta.update(title=meta['title']+' #zyablick',description='Как вам [Имя персонажа]?',tags=['jjk'])
        self.assertEqual(len(titles.warnings(meta)),3)

class Timing(unittest.TestCase):
    def test_opens_with_a_line(self):
        [(start,_)]=autocut.continuous_plan(60,32,0,60,[5]*120,[(12,15),(20,24)],lead=[(12,0),(20,4)])
        self.assertTrue(-.05<=20-start<=.7,start)

@unittest.skipUnless(os.getenv('ZYABICK_TEST_FIXTURE'),'Set ZYABICK_TEST_FIXTURE to a local fixture folder')
class Export(unittest.TestCase):
    def test_square_export(self):
        demo=Path(os.environ['ZYABICK_TEST_FIXTURE'])
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'out'
            self.assertEqual(episode.process(demo/'source.mp4',out,'Дандадан',srt=demo/'source.srt',maximum=1,look='zyablick',edit_style='continuous',part=4,width=720,progress=lambda _:None),1)
            clip=out/'Short_01'
            self.assertAlmostEqual(episode.media_check(clip,32,720,height=720),32,delta=.1)
            rate=subprocess.check_output([autocut.binary('ffprobe'),'-v','error','-select_streams','v','-show_entries','stream=avg_frame_rate','-of','csv=p=0',str(clip/'Short_Final.mp4')])
            self.assertEqual(rate.strip(),b'60/1')
            self.assertIn('ЧАСТЬ 4',json.loads((clip/'YouTube.json').read_text(encoding='utf-8'))['title'])
            self.assertEqual([p.name for p in clip.glob('*.mp4')],['Short_Final.mp4'])
            self.assertFalse((clip/'fonts').exists())

if __name__=='__main__':unittest.main()

// Run against a temporary store, using only synthetic local fixtures.
// Requires Playwright and Chromium, not application runtime dependencies.
const {chromium}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
const {mkdtempSync,rmSync,readFileSync,readdirSync}=require('node:fs');
const {tmpdir}=require('node:os');
const {join}=require('node:path');
const {createInterface}=require('node:readline');
const assert=require('node:assert/strict');

(async()=>{
 const data=mkdtempSync(join(tmpdir(),'zyabick-browser-'));
 const server=spawn(process.env.PYTHON||'python3',['app.py','--data',data,'--no-browser'],{stdio:['ignore','pipe','inherit']});
 let browser;
 try{
  const url=await new Promise((resolve,reject)=>{
   const timeout=setTimeout(()=>reject(Error('Server did not start')),10000);
   server.once('error',reject);
   server.once('exit',code=>reject(Error('Server exited: '+code)));
   createInterface({input:server.stdout}).on('line',line=>{
    const u=line.match(/http:\/\/127\.0\.0\.1:[0-9]+\/#\S+/);
    if(u){clearTimeout(timeout);resolve(u[0]);}
   });
  });
  browser=await chromium.launch({executablePath:process.env.CHROMIUM||'/usr/bin/chromium',headless:true});
  const page=await browser.newPage();
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto(url);
  await page.locator('#deps').waitFor();
  for(const s of await page.locator('#make details > summary').all())await s.click();
  const video=page.locator('#video'), srt=page.locator('#srt'), make=page.locator('#make [type=submit]');
  await video.setInputFiles({name:'битое.mp4',mimeType:'video/mp4',buffer:Buffer.from('not a video')});
  assert.equal(await page.locator('[name=title]').first().inputValue(),'битое');
  await srt.setInputFiles('demo/source.srt');
  await make.click();
  await page.getByRole('alert').filter({hasText:'Не удалось прочитать видео'}).waitFor();
  assert.equal(await page.locator('#filename').textContent(),'битое.mp4');
  assert.equal(readdirSync(join(data,'.imports')).length,0);
  await video.setInputFiles('demo/source.mp4');
  await srt.setInputFiles({name:'bad.srt',mimeType:'text/plain',buffer:Buffer.from([0xff,0xfe,0x80])});
  await page.locator('#make [name=title]').fill('Проверка монтажа');
  await page.locator('#look').selectOption('classic');
  await page.locator('#make [name=limit]').fill('1');
  assert.equal(await page.locator('#make [name=seconds]').isVisible(),false);
  await page.locator('#edit-style').selectOption('continuous');
  await page.locator('#make [name=seconds]').fill('40');
  await make.click();
  await page.getByRole('alert').filter({hasText:'SRT не в UTF-8'}).waitFor();
  assert.equal(await page.locator('#filename').textContent(),'source.mp4');
  await srt.setInputFiles('demo/source.srt');
  await make.click();
  await page.getByRole('alert').filter({hasText:'Готово: 1 ролик'}).waitFor({timeout:120000});
  assert.equal(await page.locator('[data-view=library]').getAttribute('aria-pressed'),'true');
  const rendered=page.locator('#clips video');
  await rendered.evaluate(async v=>{
   v.muted=true;
   // Bounded by Playwright's page JS timeout (set below by explicit race).
   const timeout=(p)=>Promise.race([p,new Promise((_,r)=>setTimeout(()=>r(Error('Playback timeout')),8000))]);
   await timeout(v.play());
   await timeout(new Promise((resolve,reject)=>{
    v.addEventListener('seeked',resolve,{once:true});
    v.addEventListener('error',()=>reject(Error('Video decode failed')),{once:true});
    v.currentTime=22;
   }));
   if(v.videoWidth!==1080||v.videoHeight!==1920||Math.abs(v.duration-40)>.15) throw Error('Video format');
   if(Math.abs(v.currentTime-22)>.5) throw Error('Seek position');
   v.pause();
  });
  const subtitleHref=await page.getByRole('link',{name:'Субтитры SRT',includeHidden:true}).getAttribute('href');
  const subtitles=await page.evaluate(async href=>await (await fetch(href)).text(),subtitleHref);
  const match=subtitles.match(/(\d\d):(\d\d):(\d\d),(\d{3}) --> /);
  assert.ok(match,'Timed SRT export');
  const t=Number(match[1])*3600+Number(match[2])*60+Number(match[3])+Number(match[4])/1000+.15;
  const season=readdirSync(data).find(n=>n.startsWith('Episode_'));
  const out=join(data,season,'Short_01');
  assert.equal(readFileSync(join(out,'Short.srt'),'utf8').replace(/^\ufeff/,''),subtitles);
  const frame=name=>execFileSync('ffmpeg',['-nostdin','-v','error','-ss',String(t),'-i',join(out,name),'-vf','crop=1080:450:0:1470','-frames:v','1','-pix_fmt','rgb24','-c:v','rawvideo','-threads','1','-f','rawvideo','-'],{maxBuffer:2000000});
  const gold=buf=>{let n=0;for(let i=0;i<buf.length;i+=3)if(buf[i]>200&&buf[i+1]>155&&buf[i+2]<130)n++;return n;};
  assert.ok(gold(frame('Short_Final.mp4'))>gold(frame('Short_Draft.mp4'))+100,'Warm accent visibly burned into the rendered MP4');
  const href=await rendered.getAttribute('src');
  const response=await page.request.get(new URL(href,url).href,{headers:{Range:'bytes=0-511'}});
  assert.equal(response.status(),206);
  assert.deepEqual(await response.body(),readFileSync(join(out,'Short_Final.mp4')).subarray(0,512));
  assert.deepEqual(errors,[]);
  console.log('PASS corrupt input → invalid SRT → valid import → styled burn-in → actual playback and seek → MP4 range export');
 }finally{
  if(browser)await browser.close();
  await new Promise(resolve=>{if(server.exitCode!==null||server.signalCode!==null)return resolve();server.once('exit',resolve);server.kill();});
  rmSync(data,{recursive:true,force:true});
 }
})().catch(e=>{console.error(e.message);process.exitCode=1;});

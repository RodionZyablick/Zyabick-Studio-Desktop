"use strict";
const $=s=>document.querySelector(s);
let key=location.hash.slice(1);
if(key){sessionStorage.setItem("zykey",key);history.replaceState(null,"","/");}
else key=sessionStorage.getItem("zykey")||"";
let selected="",queueData=null,busy=false,dirty=new Set(),localVideo=null,watching=false,nativeVideo=null,phoneSrt=null,app={},automaticTitle="",hide=0;
// Set by the Android app; undefined in the desktop window and in a browser.
const android=window.ZyabickAndroid,androidCalls=new Map();
let androidCall=0;
function onPhone(method,...args){return new Promise((resolve,reject)=>{const id=String(++androidCall);androidCalls.set(id,{resolve,reject});android[method](id,...args);});}
if(android)window.zyabickAndroid={
 reply(id,ok,value){const c=androidCalls.get(id);androidCalls.delete(id);if(c)ok?c.resolve(value):c.reject(Error(value));},
 progress(text){working(text);}
};
// An error of the page goes to the diary: nobody sees a console on a phone.
let noted=0;
function note(text){if(noted++<20)fetch("/api/note",{method:"POST",headers:{"X-Zyabick-Key":key,"Content-Type":"application/json"},body:JSON.stringify({text:String(text).slice(0,3000)})}).catch(()=>{});}
addEventListener("error",e=>{if(e.message)note(e.message+"\n"+(e.error?.stack||""));});
addEventListener("unhandledrejection",e=>note(e.reason?.stack||e.reason));
const uploader=$("#video"),srtInput=$("#srt"),sidecar=$("#sidecar"),stage=$("#pick"),make=$("#make");

function node(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;}
function view(name){
 document.querySelectorAll("[data-screen]").forEach(el=>el.hidden=el.dataset.screen!==name);
 document.querySelectorAll("[data-view]").forEach(el=>el.setAttribute("aria-pressed",String(el.dataset.view===(name==="trends"?"channel":name==="share"?"plan":name))));
 scrollTo(0,0);if(name==="more")numbers();if(name==="share")showShare().catch(e=>status(e.message,true));if(name==="plan")showPlan().catch(e=>status(e.message,true));if(name==="channel")growth().catch(e=>status(e.message,true));
}
document.querySelectorAll("[data-view]").forEach(el=>el.onclick=()=>view(el.dataset.view));
$("#to-create").onclick=()=>view("create");
function toast(){$("#toast").hidden=!$("#progress").textContent&&!$("#notification").textContent;}
function status(text,err=false){
 clearTimeout(hide);const n=$("#notification");n.textContent=text;n.className=err?"warning":"";$("#progress").textContent="";toast();
 if(text&&!err)hide=setTimeout(()=>status(""),5000);
}
$("#toast").onclick=()=>{if(!busy)status("");};
function locks(on){busy=on;document.querySelectorAll("[data-lock]").forEach(e=>e.disabled=on);if(!on)canGo();}

// The stage shows its text the way finished captions look: the active word is yellow.
let word=0;
function caption(text){const c=$("#caption");if(c.dataset.text===text)return;c.dataset.text=text;c.replaceChildren();text.split(" ").forEach((w,i)=>c.append(i?" ":"",node("i",w)));word=0;light();}
function light(){const w=[...$("#caption").children];w.forEach((e,i)=>e.classList.toggle("on",i===word%w.length));word++;}
setInterval(()=>{if(!document.hidden)light();},700);
function working(text){
 const percent=/(\d+)%/.exec(text),meter=$("#meter");
 stage.classList.add("work");meter.hidden=false;meter.classList.toggle("exact",!!percent);meter.firstElementChild.style.width=percent?percent[1]+"%":"";
 left(text);
 caption(text.replace(/[…:·]/g," ").replace(/\s+/g," ").trim());
 $("#notification").textContent="";$("#progress").textContent=$("[data-screen=create]").hidden?text:"";toast();
}
// «Сцена 3 из 8 · 40%»: how long the rest will take, judged by what is done.
let pace=null;
function left(text){
 const m=/^Сцена (\d+) из (\d+)(?:.*?(\d+)%)?/.exec(text),n=$("#work-note");
 if(!m){pace=null;n.textContent=android?"Можно свернуть программу, о готовности придёт уведомление.":"";n.hidden=!n.textContent;return;}
 const done=(+m[1]-1+(+m[3]||0)/100)/+m[2],now=Date.now();
 if(!pace||done<pace.last)pace={at:now,from:done,last:done};pace.last=done;
 const part=done-pace.from,minutes=part>.02?(now-pace.at)/part*(1-done)/60000:0;
 n.hidden=false;n.textContent=(minutes?"Осталось примерно "+(minutes<1.5?"минуту":count(Math.round(minutes),"минуту","минуты","минут"))+". ":"")+(android?"Можно свернуть программу, о готовности придёт уведомление.":"");
}
function rest(){pace=null;$("#work-note").hidden=true;stage.classList.remove("work");$("#meter").hidden=true;$("#progress").textContent="";toast();source();}

async function api(url,body,headers={}){
 const h={"X-Zyabick-Key":key,...headers};
 if(body!==undefined&&!(body instanceof Blob)){h["Content-Type"]="application/json";body=JSON.stringify(body);}
 const r=await fetch(url,{headers:h,method:body===undefined?"GET":"POST",body}),value=await r.json();
 if(!r.ok)throw Error(value.error||`Ошибка ${r.status}`);
 return value;
}
async function send(f){if(!f)return "";working("Копирую "+f.name);return (await api("/api/import",f,{"X-File-Name":encodeURIComponent(f.name)})).id;}
function wrap(fn){return async e=>{e?.preventDefault?.();if(busy)return;locks(true);status("");try{await fn(e);}catch(x){rest();status(x.message,!x.calm);}finally{locks(false);}};}
function unsaved(){if(dirty.size)throw Error("Сначала сохрани правки в ролике.");}

async function refresh(){
 app=await api("/api/state");
 const d=app.dependencies,ok=d.ffmpeg&&d.ffprobe;
 $("#deps").textContent=!ok?(android?"FFmpeg не запускается":"Нужен FFmpeg, см. README"):app.youtube?app.youtube.title:"Готов к монтажу";
 $("#deps").className=ok?"":"warning";
 $("#language-row").hidden=!d.asr||app.speech.ready;
 const q=$("#queues");q.replaceChildren();q.hidden=!app.queues.length;
 if(!app.queues.includes(selected))selected=app.queues[0]||"";
 app.queues.forEach(x=>{const m=/_(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)/.exec(x);q.add(new Option(m?`${m[3]}.${m[2]}, ${m[4]}:${m[5]}`:x,x,x===selected,x===selected));});
 settings();source();
 return app;
}
async function waitJob(id){
 watching=true;try{for(;;){
  const now=await api("/api/state"),j=now.jobs[id];$("#stop").hidden=!now.can_stop;
  if(!j)throw Error("Задача прервана. Запусти её снова.");
  if(j.state==="failed"){if(j.stopped)selected="";await refresh();await showQueue();throw Object.assign(Error(j.message),{calm:j.stopped});}
  if(j.state==="done"){if(j.result?.episode)selected=j.result.episode;await refresh();await showQueue();rest();return j.result||{};}
  working(j.message);await new Promise(r=>setTimeout(r,700));
 }}finally{watching=false;$("#stop").hidden=true;$("#stop").disabled=false;}
}
function count(n,one,few,many){const a=n%10,b=n%100;return n+" "+(a===1&&b!==11?one:a>1&&a<5&&(b<12||b>14)?few:many);}
const clips=n=>count(n,"ролик","ролика","роликов");
function finished(r){
 dirty.clear();view("library");
 if(r.planned!==undefined){status(r.planned?"Отметь моменты, которые смонтировать."+(r.notice?" "+r.notice:""):"Подходящих сцен не нашлось.",!r.planned||!!r.notice);return;}
 const parts=[r.count?"Готово: "+clips(r.count):"Подходящих сцен не нашлось"];
 if(r.partial)parts.push("не собрано "+r.partial);
 if(r.saved)parts.push("в галерее "+r.saved);
 if(r.published)parts.push("отправлено на YouTube "+r.published);
 status(parts.join(", ")+"."+(r.notice?" "+r.notice:""),!!(r.notice||r.partial||!r.count));
}

function when(iso){return new Date(iso).toLocaleString("ru",{day:"numeric",month:"long",hour:"2-digit",minute:"2-digit"});}
function plan(){const s=app.settings||{};return s.mode==="now"?"сразу для всех":s.mode==="private"?"приватно":"по расписанию "+(s.times||[]).join(", ");}
function needChannel(){if(app.youtube&&app.settings.kids!==null&&app.settings.synthetic!==null)return false;view("channel");status(app.youtube?"Ответь на два вопроса YouTube внизу.":"Подключи канал, это нужно один раз.");return true;}
function publish(list,button){button.onclick=()=>{
 if(busy||needChannel())return;
 if(app.settings.mode==="now"&&!confirm(`Опубликовать для всех прямо сейчас: ${clips(list.length)}?`))return;
 wrap(async()=>{unsaved();const r=await waitJob((await api("/api/publish",{episode:selected,clips:list})).job);status(`Отправлено на YouTube: ${r.published}.`);})();
};}
function media(name,clip){return `/media/${encodeURIComponent(selected)}/${encodeURIComponent(clip)}/${name}?key=${encodeURIComponent(key)}`;}
function link(url,text){const a=node("a",text);a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a;}
function field(text,input){const n=node("label",text,"field");n.append(input);return n;}
function btn(text,cls="quiet"){const b=node("button",text,cls);b.type="button";b.dataset.lock="";b.disabled=busy;return b;}
// Fifty clips on one page: a video is opened only when it comes close to the screen.
const near=new IntersectionObserver(list=>list.forEach(x=>{if(x.isIntersecting){x.target.src=x.target.dataset.src;near.unobserve(x.target);}}),{rootMargin:"800px"});
const studio=id=>"https://studio.youtube.com/video/"+encodeURIComponent(id)+"/edit";

// The user's own commentary: the clip plays silently while the microphone records.
let endTake=null;
async function record(video,button){
 if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder)throw Error("Здесь нельзя записать голос. Выбери готовый файл.");
 let mic;
 try{mic=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:true,autoGainControl:true}});}
 catch(e){throw Error(e.name==="NotAllowedError"?"Нет доступа к микрофону. Разреши его в настройках приложения или выбери готовый файл.":"Микрофон не найден или занят другим приложением.");}
 const muted=video.muted,label=button.textContent,parts=[];let tick,away;
 try{
  const type=["audio/webm;codecs=opus","audio/mp4","audio/ogg;codecs=opus"].find(t=>MediaRecorder.isTypeSupported(t)),rec=new MediaRecorder(mic,type?{mimeType:type}:{});
  rec.ondataavailable=e=>{if(e.data.size)parts.push(e.data);};
  video.pause();video.muted=true;video.currentTime=0;
  let broken=false;
  const over=new Promise((done,fail)=>{rec.onstop=done;rec.onerror=()=>fail(Error("Запись прервалась. Попробуй ещё раз."));});
  endTake=()=>{if(rec.state!=="inactive")rec.stop();};
  away=()=>{if(document.hidden){broken=true;endTake();}};document.addEventListener("visibilitychange",away);
  await video.play();rec.start();button.disabled=false;
  const show=()=>{button.textContent=`Закончить · ${clock(Math.max(0,video.duration-video.currentTime))}`;};show();tick=setInterval(show,250);
  video.onended=endTake;await over;
  if(broken)throw Error("Запись прервана: приложение было свёрнуто. Запиши ещё раз.");
  const kind=(rec.mimeType||type||"").includes("mp4")?"m4a":(rec.mimeType||type||"").includes("ogg")?"ogg":"webm";
  return new File(parts,"голос."+kind,{type:rec.mimeType});
 }finally{
  clearInterval(tick);document.removeEventListener("visibilitychange",away);endTake=null;video.onended=null;video.pause();video.muted=muted;
  mic.getTracks().forEach(t=>t.stop());button.textContent=label;button.disabled=busy;
 }
}
async function narrate(clip,file){
 const r=await waitJob((await api("/api/voice",{episode:selected,clip,voice:file?await send(file):""})).job);
 status(r.notice||(file?"Голос наложен. Послушай, что получилось.":"Голос убран."),!!r.notice);
}
function voicePanel(r,video){
 const box=node("details"),row=node("div",null,"row"),rec=btn(r.voiced?"Записать заново":"Записать голос","go"),pick=btn("Выбрать файл");
 box.append(node("summary",r.voiced?"Твоя озвучка наложена":"Озвучить своим голосом"),node("p","Ролик пойдёт без звука, говори поверх. Когда говоришь, звук серии сам станет тише.","fine"),row);
 const go=wrap(async()=>{unsaved();await narrate(r.folder,await record(video,rec));});
 rec.onclick=()=>endTake?endTake():go();
 pick.onclick=()=>{const f=$("#voice-file");f.value="";f.onchange=wrap(async()=>{if(!f.files[0])return;unsaved();await narrate(r.folder,f.files[0]);});f.click();};
 row.append(rec,pick);
 if(r.voiced){const off=btn("Убрать голос");off.onclick=wrap(async()=>{unsaved();await narrate(r.folder,null);});row.append(off);}
 return box;
}
const clock=t=>{t=Math.round(t);return Math.floor(t/60)+":"+String(t%60).padStart(2,"0");};
function pieces(spans){
 if(!spans?.length)return "";
 const parts=spans.map(([a,b])=>clock(a)+"–"+clock(b));
 if(spans.length===1)return "Цельный кусок: "+parts[0];
 return count(spans.length,"фрагмент","фрагмента","фрагментов")+" из серии: "+parts.map((p,i)=>{const gap=i?Math.round(spans[i][0]-spans[i-1][1]):0;return (i?gap>0?`, пропуск ${gap} с, `:", ":"")+p;}).join("");
}
// Moments found but not cut yet: the best are ticked, one press cuts them.
function choice(root,rows){
 const chosen=new Set(rows.filter(r=>r.rank<=(queueData.wanted||rows.length)).map(r=>r.folder)),go=btn("","go"),name=()=>{go.textContent=chosen.size?"Смонтировать "+clips(chosen.size):"Отметь моменты";};
 go.onclick=wrap(async()=>{if(!chosen.size)throw Error("Отметь хотя бы один момент.");unsaved();view("create");finished(await waitJob((await api("/api/render",{episode:selected,clips:[...chosen]})).job));});
 name();root.append(go);
 for(const r of [...rows].sort((a,b)=>a.rank-b.rank)){
  const line=node("label",null,"moment"),img=node("img"),text=node("span"),tick=node("input");
  img.loading="lazy";img.alt="";img.src=`/preview/${encodeURIComponent(selected)}/${encodeURIComponent(r.folder)}?key=${encodeURIComponent(key)}`;
  text.append(node("b",r.why||(r.lines||[]).slice(0,2).join(" ")||"Момент без реплик"));
  if(r.why&&r.lines?.length)text.append(node("small","«"+r.lines.slice(0,2).join(" ")+"»"));
  if(r.sounds?.length)text.append(node("small","Слышно: "+r.sounds.join(", ")));
  if(r.source_spans?.length)text.append(node("small",clock(r.source_spans[0][0])+"–"+clock(r.source_spans.at(-1)[1])));
  tick.type="checkbox";tick.checked=chosen.has(r.folder);tick.onchange=()=>{tick.checked?chosen.add(r.folder):chosen.delete(r.folder);name();};
  line.append(img,text,tick);root.append(line);
 }
}
async function goOn(){unsaved();view("create");finished(await waitJob((await api("/api/render",{episode:selected})).job));}
const strong=r=>!!r.rank&&queueData.results.length>4&&r.rank<=Math.ceil(queueData.results.length/4);
let shownKind="all";
function filters(kinds,cards){
 const root=$("#filters");root.replaceChildren();root.hidden=cards.length<5;if(root.hidden||!kinds[shownKind]||!cards.some(c=>kinds[shownKind][1](c.r)))shownKind="all";
 const apply=()=>{cards.forEach(c=>c.card.hidden=!kinds[shownKind][1](c.r));[...root.children].forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.kind===shownKind)));};
 for(const [k,[name,test]] of Object.entries(kinds)){const n=cards.filter(c=>test(c.r)).length;if(!n||k!=="all"&&n===cards.length)continue;const b=node("button",`${name} ${n}`);b.type="button";b.dataset.kind=k;b.onclick=()=>{shownKind=k;apply();};root.append(b);}
 if(root.children.length<2)root.hidden=true;
 apply();
}
// What is wrong, in one or two touches. It goes to the diary; a dull moment also teaches the choice.
const troubles={opening:"Опенинг",boring:"Скучно",join:"Видна склейка",cut:"Рвёт фразу",start:"Слабое начало",subs:"Субтитры",text:"Название, описание",anime:"Не то аниме",sound:"Звук",picture:"Картинка"};
function complaint(r){
 const box=node("div",null,"trouble"),chips=node("div",null,"filters"),text=node("textarea"),send=btn("Записать"),chosen=new Set(r.complaint?.reasons||[]);box.hidden=true;
 for(const [k,name] of Object.entries(troubles)){const b=node("button",name);b.type="button";b.setAttribute("aria-pressed",String(chosen.has(k)));b.onclick=()=>{chosen.has(k)?chosen.delete(k):chosen.add(k);b.setAttribute("aria-pressed",String(chosen.has(k)));};chips.append(b);}
 text.maxLength=1000;text.placeholder="Своими словами, если хочешь";text.value=r.complaint?.text||"";text.setAttribute("aria-label","Что не так");
 send.onclick=wrap(async()=>{unsaved();await api("/api/complain",{episode:selected,clip:r.folder,reasons:[...chosen],text:text.value.trim()});await showQueue();status("Записал. Попадёт в отчёт на вкладке «Ещё».");});
 box.append(chips,text,send);return box;
}
async function showQueue(){
 const root=$("#clips");root.replaceChildren();$("#empty").hidden=!!selected;$("#bulk").hidden=$("#space").hidden=$("#filters").hidden=true;
 if(!selected)return;
 queueData=await api("/api/queue?episode="+encodeURIComponent(selected));
 const planned=queueData.results.filter(r=>r.state==="planned");
 if(planned.length&&queueData.choosing)choice(root,planned);
 else if(planned.length&&!app.active){const b=btn("Продолжить монтаж, осталось "+planned.length,"go");b.onclick=wrap(goOn);root.append(b);}
 if(queueData.songs?.length)root.append(node("p","Не брал опенинг и эндинг: "+queueData.songs.map(([a,b])=>clock(a)+"–"+clock(b)).join(", ")+". Ошибся? Впиши верное время в «Тонкой настройке».","fine"));
 const live=queueData.privacy==="local_only",ready=queueData.results.filter(r=>r.state==="ready_for_review"&&r.meta),unsent=ready.filter(r=>!r.upload&&!r.pending),fresh=unsent.filter(r=>r.place==="queue"),kept=unsent.length-fresh.length;
 $("#empty").hidden=queueData.results.length>0;space();
 $("#bulk").hidden=!ready.length;
 const all=$("#publish-all");all.hidden=!live||!fresh.length;all.textContent="Опубликовать "+clips(fresh.length);publish(fresh.map(r=>r.folder),all);
 $("#bulk-note").textContent=!live?"Это демо, на канал оно не отправляется.":(fresh.length?"Выйдут "+plan()+".":kept?"":"Все ролики этой серии уже на YouTube.")+(kept?` В архиве ${clips(kept)}, выпустить их можно на вкладке «План».`:"");
 const unsavedClips=ready.filter(r=>!r.saved);$("#reveal").hidden=!!android&&!unsavedClips.length;$("#reveal").textContent=android?"Сохранить в галерею":"Открыть папку";
 const kinds={all:["Все",()=>true],fresh:["Не выложены",r=>!r.upload],strong:["Сильные",strong],liked:["🔥",r=>r.mark===1],trouble:["С проблемой",r=>r.reason||r.check&&r.check.state!=="ok"||r.warnings?.length||r.complaint]},cards=[];
 for(const r of queueData.results.filter(r=>r.state!=="planned")){
  const card=node("article",null,queueData.look==="zyablick"?"clip square":"clip");card.dataset.clip=r.folder;root.append(card);
  if(!r.meta||r.reason){card.append(node("h3",r.folder.replace("Short_0","Ролик ").replace("Short_","Ролик ")),node("p",r.reason||(r.state==="rendering"?"Собирается":"Не готов"),r.reason?"warning":"state"));const x=btn("Убрать");x.onclick=wrap(async()=>{unsaved();await api("/api/delete",{episode:selected,clip:r.folder});await refresh();await showQueue();});const line=node("div",null,"row");line.append(x);card.append(line);continue;}
  const video=node("video");video.controls=true;video.preload="metadata";video.playsInline=true;video.dataset.src=media("Short_Final.mp4",r.folder)+"#t=0.1";near.observe(video);
  const h=node("h3",r.meta.title),state=node("p",r.pending?"Загрузка прервалась в конце. Проверь ролик в Studio.":r.schedule?"Выйдет "+when(r.schedule.publish_at):r.upload?(r.upload.privacy==="public"?"Опубликован":"На канале, приватно"):(r.place==="archive"?"В архиве":"В очереди")+(r.saved?", есть в галерее":""),r.upload?"state good":r.pending?"warning":"state");
  card.append(video,h,state);
  if(r.check){if(r.check.state!=="ok")card.append(node("p",r.check.text,"warning"));else if(r.schedule)state.textContent+=`. Блокировок нет, проверено ${when(r.check.at)}`;}
  for(const w of r.warnings||[])card.append(node("p",w,"warning"));
  if(r.why)card.append(node("p",r.why,"state"));
  for(const t of r.tips||[])card.append(node("p","Совет: "+t,"state"));
  if(strong(r))state.textContent+=" · сильный момент";
  const sent=!!(r.upload||r.pending);
  if(live&&r.features){
   const bar=node("div",null,"react"),panel=complaint(r),marks=[[1,"🔥 Огонь"],[-1,"😴 Скучно"]].map(([v,text])=>{const b=btn(text);b.setAttribute("aria-pressed",String(r.mark===v));
    b.onclick=wrap(async()=>{const now=r.mark===v?0:v;await api("/api/mark",{episode:selected,clip:r.folder,mark:now});r.mark=now;marks.forEach(([x,o])=>o.setAttribute("aria-pressed",String(now===x)));status(now?"Запомнил. Учту при следующем монтаже.":"Оценка снята.");});return [v,b];});
   const wrong=btn("Что не так?");wrong.setAttribute("aria-pressed",String(!!r.complaint));wrong.setAttribute("aria-expanded","false");wrong.onclick=()=>{panel.hidden=!panel.hidden;wrong.setAttribute("aria-expanded",String(!panel.hidden));};
   bar.append(...marks.map(x=>x[1]),wrong);card.append(bar,panel);
  }
  const row=node("div",null,"row");card.append(row);
  if(live&&!sent){const p=btn("Опубликовать","go");publish([r.folder],p);row.append(p);
   const to=r.place==="queue"?"archive":"queue",m=btn(to==="archive"?"В архив":"В очередь");m.onclick=wrap(async()=>{unsaved();await api("/api/shelf",{items:[{episode:selected,clip:r.folder}],place:to});await showQueue();status(to==="archive"?"Убрал в архив. Он на вкладке «План».":"Добавил в очередь.");});row.append(m);}
  if(r.pending){const again=btn("В Studio его нет, повторить");again.onclick=wrap(async()=>{await api("/api/retry",{episode:selected,clip:r.folder});await showQueue();});row.append(again);}
  if(android){
   if(!r.saved){const s=btn("В галерею");s.onclick=wrap(async()=>{await onPhone("saveClip",selected,r.folder);await showQueue();status("Сохранено в Movies/ShiroCut.");});row.append(s);}
   const s=btn("Поделиться");s.onclick=wrap(()=>onPhone("shareClip",selected,r.folder));row.append(s);
  }
  const extra=node("details"),tools=node("div",null,"row"),facts=node("div",null,"facts");extra.append(node("summary","Ещё действия"),facts);
  if(r.sounds?.length)facts.append(node("p","Слышно: "+r.sounds.join(", "),"state"));
  if(r.source_spans)facts.append(node("p",pieces(r.source_spans),"state"));
  if(!sent){
   if(queueData.remix){const v=btn("Другой вариант");v.onclick=wrap(async()=>{unsaved();const x=await waitJob((await api("/api/remix",{episode:selected,clip:r.folder})).job);status(x.notice||"Готов другой вариант. Прежний можно вернуть.",!!x.notice);});tools.append(v);}
   if(r.previous){const v=btn("Вернуть прежний");v.onclick=wrap(async()=>{unsaved();await api("/api/swap",{episode:selected,clip:r.folder});await showQueue();});tools.append(v);}
  }
  extra.append(tools);
  if(live&&!sent)extra.append(voicePanel(r,video));
  card.append(extra);cards.push({r,card});
  const more=node("details"),form=node("form");more.append(node("summary",sent?"Подробности":"Изменить текст"),form);card.append(more);
  const title=node("input"),desc=node("textarea"),tags=node("input"),variants=node("select");
  title.value=r.meta.title;title.maxLength=100;title.required=true;title.spellcheck=true;desc.value=r.meta.description;desc.maxLength=5000;tags.value=(r.meta.tags||[]).join(", ");
  variants.add(new Option("Другие варианты",""));(r.meta.title_candidates||[]).forEach(x=>variants.add(new Option(x,x)));
  variants.onchange=()=>{if(variants.value){title.value=variants.value;dirty.add(r.folder);}};
  if(!r.upload){
   // A manual upload to YouTube needs the texts by hand.
      for(const [label,input,done] of [["Скопировать название",title,"Название скопировано."],["Скопировать описание",desc,"Описание скопировано."]]){const c=btn(label);c.onclick=wrap(async()=>{await copy(input.value);status(done);});tools.append(c);}
  }
  form.append(field("Название",title));if(variants.length>2)form.append(variants);form.append(field("Описание",desc),field("Теги",tags));
  if(sent)[title,desc,tags,variants].forEach(x=>x.disabled=true);
  else{
   const s=btn("Сохранить текст");s.type="submit";const f=btn(app.writer||app.gemini?"Переписать с ИИ":"Обновить по трендам");
   f.onclick=wrap(async()=>{unsaved();const x=await waitJob((await api("/api/rewrite",{episode:selected,clip:r.folder})).job);status(x.written?"Описание и теги переписаны, новые названия — в «Других вариантах».":x.sources.length?"Описание и теги обновлены. Источники: "+x.sources.join(", ")+".":"Тренды сейчас недоступны, текст собран по сцене.");});
   const pair=node("div",null,"row");pair.append(s,f);form.append(pair);
   form.oninput=e=>{if([title,desc,tags].includes(e.target))dirty.add(r.folder);};
   form.onsubmit=wrap(async()=>{await api("/api/edit",{episode:selected,clip:r.folder,title:title.value,description:desc.value,tags:tags.value.split(",").map(x=>x.trim()).filter(Boolean)});dirty.delete(r.folder);if(!dirty.size)await showQueue();else h.textContent=title.value;status("Текст сохранён.");});
  }
  const links=node("div",null,"links");links.append(link(media("Short.srt",r.folder),"Субтитры SRT"),link(media("YouTube.json",r.folder),"Тексты JSON"));
  if(r.upload&&/^[\w-]{11}$/.test(r.upload.video_id))links.prepend(link(studio(r.upload.video_id),"Открыть в Studio"));
  form.append(links);
  const gone=btn("Удалить ролик","quiet bad");gone.onclick=wrap(async()=>{dirty.delete(r.folder);unsaved();await remove("Удалить ролик из программы? Копии в галерее и на YouTube останутся, но проверять его на блокировку программа перестанет.","/api/delete",{episode:selected,clip:r.folder});});extra.append(gone);
 }
 filters(kinds,cards);
}

async function copy(text){
 if(android?.copyText)return onPhone("copyText",text);
 try{await navigator.clipboard.writeText(text);}catch{throw Error("Не удалось скопировать. Выдели текст в «Изменить текст».");}
}
const size=n=>n>=1e9?(n/1e9).toFixed(1).replace(".",",")+" ГБ":Math.max(1,Math.round(n/1e6))+" МБ";
function space(){
 $("#space").hidden=!queueData.results.length;$("#drop-source").hidden=!queueData.source_bytes;
 $("#space-note").textContent=`Серия занимает ${size(queueData.bytes)}.`+(queueData.source_bytes?` Ещё ${size(queueData.source_bytes)} — исходник: он нужен для «Другого варианта» и сам удалится при следующем монтаже.`:"");
}
async function remove(text,url,body){if(!confirm(text))return;await api(url,body);await refresh();await showQueue();}
$("#drop-source").onclick=wrap(async()=>{unsaved();await remove("Удалить исходник? Пересобрать ролики этой серии уже не получится, готовые останутся.","/api/forget-source",{});});
$("#drop-episode").onclick=wrap(async()=>{dirty.clear();await remove("Удалить всю серию из программы? То, что уже в галерее и на YouTube, останется, но проверять эти ролики на блокировку программа перестанет.","/api/delete",{episode:selected});});
$("#stop").onclick=async()=>{$("#stop").disabled=true;try{await api("/api/stop",{});working("Останавливаю");}catch(x){status(x.message,true);}};
function subtitles(){return srtInput.files[0]?.name||phoneSrt?.name||(nativeVideo?.sidecar&&sidecar.checked?nativeVideo.sidecar:"");}
function canGo(){$("#go").disabled=busy||!(nativeVideo||localVideo)||!(subtitles()||app.dependencies?.asr||app.speech?.possible);}
function source(){
 const video=nativeVideo||localVideo,srt=subtitles(),asr=!!app.dependencies?.asr;
 $("#files").hidden=!video&&!srt;$("#filename").textContent=video?.name||"не выбрано";
 $("#subtitle-status").textContent=srt||(asr||app.speech?.possible?"распознаю речь":"нужен файл SRT");
 $("#add-srt").hidden=!!srt||!video;$("#sidecar-row").hidden=!nativeVideo?.sidecar||!!srtInput.files[0];
 stage.classList.toggle("full",!!video);
 if(!stage.classList.contains("work"))caption(video?make.elements.title.value.trim()||"ГОТОВО К МОНТАЖУ":srt?"ТЕПЕРЬ ВЫБЕРИ ВИДЕО":"ВЫБЕРИ ВИДЕО");
 const s=app.settings||{};
 $("#plan-note").textContent=[android&&s.save?"сохраню в галерею":"",s.auto&&app.youtube?"опубликую "+plan():""].filter(Boolean).join(", ").replace(/^./,c=>"После монтажа "+c);
 canGo();
}
function titled(name){
 const title=make.elements.title;
 if(name&&(!title.value.trim()||title.value===automaticTitle)){automaticTitle=name.replace(/\.[^.]+$/,"").replace(/[._]+/g," ").trim().slice(0,120);title.value=automaticTitle;}
}
// A known anime gets its usual name; season and episode come from the name of the file.
async function recognize(name){
 const {title,season,episode}=make.elements;season.value=episode.value="";if(!name)return;
 try{
  const g=await api("/api/guess?name="+encodeURIComponent(name));if((nativeVideo||localVideo)?.name!==name)return;
  if(g.title&&title.value===automaticTitle)title.value=automaticTitle=g.title;
  season.value=g.season||"";episode.value=g.episode||"";source();
 }catch{}
}
function picked(video,native){
 nativeVideo=native?video:null;localVideo=native?null:video;srtInput.value="";phoneSrt=null;sidecar.checked=!!nativeVideo?.sidecar;titled(video?.name);source();recognize(video?.name);
}
async function pickOnPhone(){
 const p=await onPhone("pickVideo");
 if(p?.video){picked(p.video,true);phoneSrt=p.srt;}else if(p?.srt){phoneSrt=p.srt;srtInput.value="";}
 rest();
}
stage.onclick=async()=>{
 if(busy)return;
 if(android)return wrap(async()=>{try{await pickOnPhone();}catch(e){picked(null,true);throw e;}})();
 try{
  if(!window.pywebview?.api?.pick_video){uploader.click();return;}
  const p=await window.pywebview.api.pick_video(key);if(p)picked(p,true);
 }catch(e){status(e.message||String(e),true);}
};
uploader.onchange=()=>{if(uploader.files[0])picked(uploader.files[0],false);uploader.value="";};
$("#add-srt").onclick=()=>android?stage.onclick():srtInput.click();
srtInput.onchange=source;sidecar.onchange=source;make.elements.title.oninput=source;
stage.ondragover=e=>e.preventDefault();
stage.ondrop=e=>{e.preventDefault();if(busy)return;const f=[...e.dataTransfer.files],v=f.find(x=>!/\.srt$/i.test(x.name)),s=f.find(x=>/\.srt$/i.test(x.name));if(v)picked(v,false);if(s){const d=new DataTransfer();d.items.add(s);srtInput.files=d.files;source();}};
function shape(){
 const square=$("#look").value==="zyablick",whole=$("#edit-style").value==="continuous",seconds=make.elements.seconds;
 $("#crop-row").hidden=square;$("#energy-row").hidden=!square;$("#takes-row").hidden=$("#skip-row").hidden=$("#review-row").hidden=whole;$("#seconds-row").hidden=!whole;seconds.disabled=!whole;
 $("#stage-top").textContent=(square?"1:1 · 60 к/с · ":"9:16 · 30 к/с · ")+(whole?seconds.value+" с":"фрагменты, 32 с");
}
$("#look").onchange=e=>{make.elements.seconds.value=e.target.value==="zyablick"?32:44;shape();};
$("#edit-style").onchange=make.elements.seconds.oninput=shape;
make.onsubmit=wrap(async()=>{
 unsaved();view("create");
 if(!subtitles()&&!app.dependencies.asr){
  if(!confirm(`Чтобы распознавать речь без SRT, нужно один раз скачать ${app.speech.size} МБ. Дальше всё работает без интернета. Скачать сейчас?`)){status("Можно добавить готовый файл SRT.");return;}
  await waitJob((await api("/api/speech",{})).job);
 }
 const form=new FormData(make),srt=srtInput.files[0],useSidecar=!!(nativeVideo?.sidecar&&sidecar.checked&&!srt);
 const videoId=nativeVideo?.id||await send(localVideo),srtId=srt?await send(srt):phoneSrt?.id||"";
 const r=await waitJob((await api("/api/process",{...Object.fromEntries(form),video:videoId,srt:srtId,sidecar:useSidecar,rights:true,mute:form.has("mute"),crop:form.has("crop"),fresh:form.has("fresh"),review:$("#review").checked,title_auto:!!automaticTitle&&make.elements.title.value===automaticTitle})).job);
 picked(null,true);make.elements.cut.value="";make.elements.title.value="";source();finished(r);
});
$("#demo").onclick=wrap(async()=>{unsaved();scrollTo(0,0);finished(await waitJob((await api("/api/demo",{})).job));});
$("#reveal").onclick=wrap(async()=>{
 if(!android){await api("/api/reveal",{episode:selected});return;}
 const list=queueData.results.filter(r=>r.state==="ready_for_review"&&!r.saved);
 for(const [i,r] of list.entries()){working(`Сохраняю ${i+1} из ${list.length}`);await onPhone("saveClip",selected,r.folder);}
 rest();await showQueue();status(`Сохранено в Movies/ShiroCut: ${clips(list.length)}.`);
});
$("#queues").onchange=wrap(async e=>{const next=e.target.value;if(dirty.size){e.target.value=selected;unsaved();}selected=next;await showQueue();});

// The usual numbers in one touch.
for(const n of [5,10,20,30]){const b=node("button",String(n));b.type="button";b.dataset.lock="";b.onclick=()=>{make.elements.limit.value=n;make.elements.limit.dispatchEvent(new Event("change"));};$("#amounts").append(b);}
function amounts(){[...$("#amounts").children].forEach(b=>b.setAttribute("aria-pressed",String(b.textContent===make.elements.limit.value)));}
make.elements.limit.addEventListener("input",amounts);make.elements.limit.addEventListener("change",amounts);
async function numbers(){
 try{
  const d=await api("/api/digest"),root=$("#numbers");root.replaceChildren();
  for(const [n,name] of [[d.clips,"роликов"],[d.montages,"монтажей"],[d.liked,"огонь"],[d.bored,"скучно"],[d.complaints,"жалоб"],[d.errors+d.killed,"ошибок"]]){const x=node("div");x.append(node("b",String(n)),node("small",name));root.append(x);}
  $("#numbers-note").textContent=[d.per_clip?`На один ролик уходит примерно ${d.per_clip<90?d.per_clip+" с":Math.round(d.per_clip/60)+" мин"}.`:"",d.reasons.length?"Чаще всего не нравится: "+d.reasons.map(x=>x[0]).join(", ")+".":""].filter(Boolean).join(" ");
  $("#version").textContent="ShiroCut "+d.version;
 }catch(e){status(e.message,true);}
}
$("#feedback").onsubmit=wrap(async()=>{
 const r=(await api("/api/report",{note:$("#feedback-text").value.trim()})).job;
 if(android)await onPhone("saveReport");else{const a=node("a");a.href="/report?key="+encodeURIComponent(key);a.download=r.name;document.body.append(a);a.click();a.remove();}
 $("#feedback-text").value="";status(`Отчёт ${android?"в папке Download/ShiroCut":"скачан"}: ${r.name}`);
});
const auto=$("#auto"),field$=n=>auto.querySelector(`[name=${n}]`);
const fontNames={"ZyablickCaps.ttf":"Как на канале"};
async function useFont(name){
 try{const f=new FontFace("Pick",`url("/font/${encodeURIComponent(name)}")`);await f.load();document.fonts.forEach(x=>{if(x.family.replace(/"/g,"")==="Pick")document.fonts.delete(x);});document.fonts.add(f);document.documentElement.style.setProperty("--captions","Pick");}catch{}
}
$("#opening").onchange=e=>save({opening:e.target.value});$("#headline").onchange=e=>save({headline:e.target.checked});$("#energy").onchange=e=>save({energy:e.target.value});$("#review").onchange=e=>save({review:e.target.checked});$("#banner-on").onchange=e=>save({banner:e.target.checked});
make.elements.limit.onchange=e=>{if(e.target.reportValidity()&&e.target.value)save({limit:+e.target.value});};
$("#banner-pick").onclick=()=>{$("#banner-file").value="";$("#banner-file").click();};
$("#banner-file").onchange=wrap(async()=>{const f=$("#banner-file").files[0];if(!f)return;await waitJob((await api("/api/banner",{file:await send(f)})).job);status("Баннер будет в следующих роликах.");});
$("#banner-drop").onclick=wrap(async()=>{await api("/api/banner",{});await refresh();});
async function save(change){try{await api("/api/settings",change);Object.assign(app.settings,change);}catch(x){status(x.message,true);settings();}}
$("#font").onchange=async e=>{try{await api("/api/settings",{font:e.target.value});await useFont(e.target.value);app.settings.font=e.target.value;scrollTo({top:0,behavior:"smooth"});}catch(x){status(x.message,true);}};
function settings(){
 const list=$("#font");
 if(!list.options.length){Object.entries(app.fonts).forEach(([k,v])=>list.add(new Option(fontNames[k]||v,k)));useFont(app.settings.font);}
 list.value=app.settings.font;$("#opening").value=app.settings.opening;$("#headline").checked=app.settings.headline;
 $("#energy").value=app.settings.energy;if(document.activeElement!==make.elements.limit)make.elements.limit.value=app.settings.limit;amounts();
 const picture=$("#banner-view");picture.hidden=$("#banner-drop").hidden=$("#banner-row").hidden=!app.banner;$("#banner-on").checked=app.settings.banner;$("#banner-pick").textContent=app.banner?"Заменить":"Выбрать картинку";
 if(app.banner&&picture.dataset.at!==String(app.banner)){picture.dataset.at=app.banner;picture.src=`/banner.png?key=${encodeURIComponent(key)}&at=${app.banner}`;}
 $("#banner-note").textContent=app.banner?"Появится один раз на 5 секунд, где меньше всего мешает. Только для своего: за чужую рекламу YouTube может удалить ролик.":"Например, ссылка на твой Telegram. Место и момент программа найдёт сама.";
 $("#review").checked=app.settings.review;$("#stats-box").hidden=!app.youtube;
 $("#gemini-note").textContent=app.gemini?"Подключён. Смотрит серию: узнаёт аниме, находит опенинг и лучшие моменты"+(app.writer?".":", пишет заголовки, описание и теги."):"Посмотрит серию, узнает аниме, найдёт опенинг и лучшие моменты, напишет заголовки, описание и теги. Есть бесплатный тариф.";
 $("#gemini-steps").hidden=$("#gemini-field").hidden=app.gemini;$("#gemini-go").textContent=app.gemini?"Отключить":"Подключить";$("#gemini-go").className=app.gemini?"quiet":"go";$("#gemini-state").textContent=app.gemini?"подключён":"";
 background();
 $("#claude-note").textContent=app.writer?"Подключены. Claude Haiku 5.5 пишет заголовки, описание и теги под каждую сцену.":"Claude придумает заголовки, описание и теги под каждую сцену. Без ключа тексты собираются по шаблонам.";
 $("#claude-steps").hidden=$("#claude-field").hidden=app.writer;$("#claude-go").textContent=app.writer?"Отключить":"Подключить";$("#claude-go").className=app.writer?"quiet":"go";
 $("#vidiq-note").textContent=app.vidiq?"Подключён. Один поиск по тайтлу стоит до 15 кредитов и хранится сутки.":"Добавит к тегам частоту поиска и конкуренцию, а к трендам — самые быстрые Shorts.";
 $("#vidiq-steps").hidden=$("#vidiq-field").hidden=app.vidiq;$("#vidiq-go").textContent=app.vidiq?"Отключить":"Подключить";$("#vidiq-go").className=app.vidiq?"quiet":"go";
 $("#claude-state").textContent=app.writer?"подключены":"";$("#vidiq-state").textContent=app.vidiq?"подключён":"";
 $("#publishing").hidden=!app.youtube;auto.hidden=!android&&!app.youtube;$("#demo").hidden=!!android;
 const s=app.settings;$("#auto-row").hidden=!app.youtube;$("#auto-now").checked=s.auto;$("#auto-note").textContent=plan().replace(/^./,c=>c.toUpperCase());
 $("#linked").hidden=!app.youtube;$("#manage-note").hidden=!app.youtube||app.manage;$("#hide-country").hidden=!app.youtube;$("#connect").hidden=!!app.youtube;$("#channel-name").textContent=app.youtube?.title||"";
 $("#save-row").hidden=!android;field$("save").checked=s.save;field$("auto").checked=s.auto;field$("probe").checked=s.probe;
 auto.querySelector(`[value=${s.mode}]`).checked=true;$("#times-row").hidden=s.mode!=="schedule";
 if(document.activeElement!==field$("times"))field$("times").value=s.times.join(", ");
 for(const k of ["kids","synthetic"])field$(k).value=s[k]===null?"":s[k]?"yes":"no";
 $("#mode-note").textContent={schedule:"Ролики сразу загрузятся приватно и выйдут по одному в каждое время. До выхода YouTube успеет проверить авторские права, а ты — посмотреть ролик в Studio.",now:"Ролики станут видны всем сразу после загрузки.",private:"Ролики загрузятся, но увидишь их только ты."}[s.mode];
}
$("#auto-now").onchange=async e=>{
 const on=e.target.checked;
 if(on&&needChannel()){e.target.checked=false;return;}
 if(on&&app.settings.mode==="now"&&!confirm("Каждый собранный ролик сразу увидят все. Включить?")){e.target.checked=false;return;}
 await save({auto:on});settings();source();
};
auto.onchange=async e=>{
 const n=e.target.name,v=e.target.type==="checkbox"?e.target.checked:n==="times"?e.target.value.split(/[,;\s]+/).filter(Boolean):n==="mode"?e.target.value:e.target.value===""?null:e.target.value==="yes";
 try{
  if(n==="auto"&&v&&app.settings.mode==="now"&&!confirm("Каждый собранный ролик сразу увидят все. Включить?"))throw null;
  if(v!==null){await api("/api/settings",{[n]:v});document.activeElement.blur?.();}
 }catch(x){if(x)status(x.message,true);}
 await refresh();if(selected&&!dirty.size)await showQueue();
};
$("#claude").onsubmit=wrap(async()=>{
 const key=app.writer?"":$("#claude-key").value.trim();if(!app.writer&&!key)throw Error("Вставь ключ Claude.");
 $("#claude-go").textContent="Проверяю";
 try{await api("/api/claude",{key});$("#claude-key").value="";}finally{await refresh();}
 status(key?"ИИ-тексты подключены.":"ИИ-тексты отключены.");
});
$("#gemini").onsubmit=wrap(async()=>{
 const key=app.gemini?"":$("#gemini-key").value.trim();if(!app.gemini&&!key)throw Error("Вставь ключ Gemini.");
 $("#gemini-go").textContent="Проверяю";
 try{await api("/api/gemini",{key});$("#gemini-key").value="";}finally{await refresh();}
 status(key?"Gemini подключён.":"Gemini отключён.");
});
function background(){$("#background").hidden=!android?.backgroundAllowed||android.backgroundAllowed();}
$("#background-go").onclick=()=>android.allowBackground();
document.addEventListener("visibilitychange",()=>{if(!document.hidden)background();});
$("#stats-go").onclick=wrap(async()=>{await waitJob((await api("/api/stats",{})).job);view("channel");status("Канал разобран. Названия и моменты теперь подбираю с учётом этих цифр.");});
$("#goal").onchange=wrap(async()=>{await api("/api/settings",{goal:Number($("#goal").value.replace(/\D/g,""))});await refresh();await growth();});
const big=n=>Math.round(n).toLocaleString("ru");
async function growth(){
 if(!app.youtube)return;
 const s=await api("/api/growth"),root=$("#stats");root.replaceChildren();$("#goal").value=big(s.goal);$("#stats-go").textContent=s.month?"Обновить":"Разобрать канал";
 if(!s.month){root.append(node("p","Посмотрю последние 200 роликов: какие тайтлы, названия и часы набирают больше, сколько роликов нужно до цели.","fine"));return;}
 const m=s.month,line=(name,note)=>{const n=node("p",name);n.append(node("small",note));root.append(n);},bar=node("div",null,"goal"),fill=node("span");
 fill.style.width=Math.min(100,m.views/m.goal*100)+"%";bar.append(fill);
 const head=node("p",null,"month");head.append(node("b",short(m.views)),node("small",` из ${short(m.goal)} за 30 дней, ${Math.floor(m.views/m.goal*100)}%`));root.append(head,bar);
 root.append(node("p",`Считаю ${m.source}. Вышло ${clips(m.clips)}`+(m.each?`, в среднем ${short(m.each)} на ролик.`:"."),"fine"));
 if(s.advice?.length){root.append(node("h2","Что делать"));for(const x of s.advice){const n=node("div",null,"advice");n.append(node("b",x.text),node("small",x.why));
  if(x.daily&&x.daily!==app.settings.times.length){const b=btn("Поставить "+x.daily+" в день");b.onclick=wrap(async()=>{await api("/api/settings",{daily:x.daily});await refresh();status("Готово. Проверь время ниже.");});n.append(b);}
  if(x.view){const b=btn("Открыть архив");b.onclick=()=>{shelf="archive";view("plan");};n.append(b);}root.append(n);}}
 if(!s.usual){root.append(node("p","Пока мало роликов старше двух дней, чтобы сравнивать.","fine"));return;}
 const more=node("details");more.append(node("summary","Все цифры"));const put=root.append.bind(root);root.append=(...x)=>more.append(...x);
 root.append(node("p",`Обычно ролик набирает ${short(s.usual)} просмотров. Сравнил ${clips(s.count)}.`));
 if(s.works.length){root.append(node("h2","По тайтлам"));s.works.forEach(x=>line(x.name,`${short(x.views)} обычно, ${clips(x.count)}`));}
 if(s.hours.length){root.append(node("h2","Время выхода"));s.hours.forEach(x=>line(x.name+" ч",`${short(x.views)} обычно, ${clips(x.count)}`));}
 if(s.kept){root.append(node("h2","Удержание"),node("p",`Обычно досматривают ${s.kept.usual}%, лучшие ролики — ${s.kept.best[0].kept}%.`));}
 else if(s.kept_problem)root.append(node("h2","Удержание"),node("p",s.kept_problem,"fine"));
 root.append(node("h2","Самые популярные"));s.top.slice(0,5).forEach(v=>{const a=link("https://www.youtube.com/shorts/"+encodeURIComponent(v.id),v.title);a.className="rival";a.append(node("small",short(v.views)+" просмотров"));root.append(a);});
 root.append(node("p",s.learned?`Учёл просмотры при выборе моментов: ${clips(s.learned)}.`:"Моменты начну подбирать по просмотрам, когда наберут их ролики, отправленные из программы.","fine"));
 root.append=put;root.append(more);
}

// The plan: what comes out and what waits, over all episodes.
let shelf="queue",board=null;
const ref=x=>({episode:x.episode,clip:x.clip});
async function showPlan(){
 board=await api("/api/plan");const works=[...new Set([...board.queue,...board.archive,...board.out].map(x=>x.work).filter(Boolean))].sort(),pick=$("#plan-work"),was=pick.value;
 pick.replaceChildren(new Option("Все аниме",""));works.forEach(w=>pick.add(new Option(w,w)));pick.value=works.includes(was)?was:"";pick.hidden=works.length<2;pick.onchange=drawPlan;
 const week=$("#week");week.replaceChildren();
 for(const d of board.week){const day=new Date(d.day+"T12:00"),x=node("div",null,d.taken&&!d.free?"day full":d.taken?"day part":"day");x.append(node("small",day.toLocaleDateString("ru",{weekday:"short"})),node("b",String(day.getDate())),node("small",`${d.taken}/${Math.max(board.daily,d.taken)}`));x.title=`Занято ${d.taken}, свободно ${d.free}`;week.append(x);}
 const per=$("#per-day");per.replaceChildren();
 for(const n of [3,5,10,15]){const b=btn(String(n),"");b.setAttribute("aria-pressed",String(n===board.daily));b.onclick=wrap(async()=>{await api("/api/settings",{daily:n});await refresh();await showPlan();status("Время выхода: "+app.settings.times.join(", ")+". Поменять можно на вкладке «Канал».");});per.append(b);}
 drawPlan();
}
function drawPlan(){
 const work=$("#plan-work").value,mine=k=>board[k].filter(x=>!work||x.work===work),names={queue:"Выйдут",archive:"Архив",out:"На YouTube"},tabs=$("#shelves"),root=$("#plan-list"),acts=$("#plan-actions");
 tabs.replaceChildren();for(const [k,name] of Object.entries(names)){const b=node("button",`${name} ${mine(k).length}`);b.type="button";b.setAttribute("role","tab");b.setAttribute("aria-selected",String(k===shelf));b.onclick=()=>{shelf=k;drawPlan();};tabs.append(b);}
 root.replaceChildren();acts.replaceChildren();const rows=mine(shelf),free=n=>board.week.slice(0,n).reduce((a,x)=>a+x.free,0);
 const move=(list,place,text)=>wrap(async()=>{await api("/api/shelf",{items:list.map(ref),place});await showPlan();status(text);});
 if(shelf==="queue"){
  const send=rows.filter(x=>!x.pending);
  if(send.length){
   const go=btn((app.settings.mode==="schedule"?"Поставить в расписание ":"Опубликовать ")+clips(send.length),"go");
   go.onclick=()=>{if(busy||needChannel())return;if(app.settings.mode==="now"&&!confirm(`Опубликовать для всех прямо сейчас: ${clips(send.length)}?`))return;wrap(async()=>{unsaved();const r=await waitJob((await api("/api/release",{items:send.map(ref)})).job);view("plan");status(`Отправлено на YouTube: ${r.published}.`);})();};
   acts.append(go);
   if(app.settings.mode==="now"&&send.length>2){const b=btn("Включить расписание");b.onclick=wrap(async()=>{await api("/api/settings",{mode:"schedule"});await refresh();await showPlan();status("Теперь ролики выйдут по одному: "+app.settings.times.join(", ")+".");});acts.append(node("p","Сейчас они выйдут все разом. По расписанию каждый получит своё время, а YouTube успеет проверить права.","fine"),b);}
  }
  const need=free(7)-board.queue.length;
  if(board.archive.length&&need>0){const line=node("div",null,"row");for(const [n,name] of [[1,"на сегодня"],[3,"на 3 дня"],[7,"на неделю"]]){if(free(n)-board.queue.length<=0)continue;const b=btn("Добрать "+name);b.onclick=wrap(async()=>{const r=(await api("/api/fill",{days:n})).job;await showPlan();status(r.moved<r.need?`Добрал ${r.moved} из ${r.need}: больше подходящих в архиве нет.`:`Добрал из архива: ${clips(r.moved)}. Проверь и отправляй.`);});line.append(b);}acts.append(line);}
  if(!rows.length)root.append(node("p",board.archive.length?"Очередь пуста. Добери лучшие ролики из архива.":"Пока пусто. Лучшие ролики после монтажа появятся здесь, остальные лягут в архив.","fine"));
 }else if(shelf==="archive"){
  if(rows.length)acts.append(node("p","Здесь ролики, которые ждут своего дня. Повторы вышедших помечены и сами в очередь не попадут.","fine"));
  else root.append(node("p","Архив пуст.","fine"));
 }else if(!rows.length)root.append(node("p","Отсюда ещё ничего не отправляли.","fine"));
 rows.forEach((x,n)=>{
  const line=node("div",null,"slot"),img=node("img"),open=node("button",null,"open"),text=node("span"),info=[x.work];
  img.loading="lazy";img.alt="";img.src=`/cover/${encodeURIComponent(x.episode)}/${encodeURIComponent(x.clip)}?key=${encodeURIComponent(key)}`;
  const name=node("b",x.title.replace(/\s*#\S+/g,""));if(x.top)name.prepend(node("i",x.mark===1?"🔥 ":"★ "));
  if(shelf==="out"){info.push(x.private?"приватно":(new Date(x.at)>new Date()?"выйдет ":"")+when(x.at));if(x.views!=null)info.push(short(x.views)+" просм.");}
  text.append(name,node("small",info.filter(Boolean).join(" · ")));
  if(x.repeat)text.append(node("small","Повтор: этот момент уже вышел","bad"));
  if(x.pending)text.append(node("small","Загрузка прервалась. Проверь ролик в Studio","bad"));
  if(x.check&&x.check.state!=="ok")text.append(node("small",x.check.text,"bad"));
  open.type="button";open.append(img,text);open.onclick=wrap(async()=>{unsaved();selected=x.episode;shownKind="all";await refresh();view("library");await showQueue();document.querySelector(`[data-clip="${x.clip}"]`)?.scrollIntoView();});
  line.append(open);
  if(shelf!=="out"&&!x.pending){const to=shelf==="queue"?"archive":"queue",b=btn(to==="archive"?"В архив":"Выпустить");b.onclick=move([x],to,to==="archive"?"Убрал в архив.":"Добавил в очередь.");line.append(b);}
  root.append(line);
 });
}
// Other platforms: every account gets its own clips, the app opens with the clip, the text is copied.
const places={tiktok:"TikTok",instagram:"Instagram"},moods={fight:"Драки",laugh:"Смешное",sad:"Грустное",love:"Романтика",mystery:"Загадки"};
const opened=new Set();
async function showShare(){
 const s=await api("/api/share"),list=$("#share-list"),theme=$("#acc-theme"),was=theme.value,none=!s.accounts.length;
 $("#share-hint").textContent=none?"Добавь аккаунты, и программа каждый день подберёт каждому свои ролики. Один момент не выйдет на площадке дважды.":s.accounts.every(a=>!a.clips.length)?"":"Где выкладываешь сам: переключись в приложении на нужный аккаунт и жми «Открыть». Текст уже будет скопирован.";
 autoShare(s);
 $("#each-box").hidden=none;$("#add-account").open=none;
 theme.replaceChildren(new Option("Всё подряд",""));
 for(const m of Object.keys(moods))theme.add(new Option(moods[m],"mood:"+m));for(const w of s.works)theme.add(new Option("Только «"+w+"»","work:"+w));
 if([...theme.options].some(o=>o.value===was))theme.value=was;
 const each=$("#each");each.replaceChildren();
 for(const n of [1,3,5,10]){const b=btn(String(n),"");b.setAttribute("aria-pressed",String(n===s.each));b.onclick=wrap(async()=>{await api("/api/settings",{each:n});await showShare();});each.append(b);}
 list.replaceChildren();
 for(const a of s.accounts){
  const box=node("div",null,"account"),head=node("div",null,"account-head"),name=node("div"),gone=btn("Убрать");
  name.append(node("b","@"+a.name),node("small",[places[a.place],a.about||"всё подряд",`сегодня ${a.today} из ${s.each}`].join(" · ")));
  if(a.views!=null)name.append(node("small",`${short(a.views)} просмотров за 30 дней`+(a.money!=null?` · примерно $${a.money}, если засчитают все`:"")));
  gone.onclick=wrap(async()=>{if(!confirm(`Убрать @${a.name} из программы? Сам аккаунт и отметки о вышедших роликах останутся.`))return;await api("/api/account/forget",{id:a.id});await showShare();});
  head.append(name,gone);box.append(head);tune(box,a,s);
  if(!a.holds)box.append(node("p","Выходит сам, по расписанию выше.","fine"));
  else if(s.zernio&&a.link)box.append(node("p",a.holds,"fine"));
  if(!a.clips.length&&a.link&&s.zernio&&!(a.ad&&a.place==="tiktok"));
  else if(!a.clips.length)box.append(node("p",a.today>=s.each?"На сегодня всё.":"Подходящих роликов нет: собери новую серию или смени тему.","fine"));
  for(const x of a.clips){
   const line=node("div",null,"slot give"),img=node("img"),text=node("span"),acts=node("div",null,"row"),id=a.id+x.episode+x.clip;
   const mark=(what,said)=>wrap(async()=>{await api("/api/hand",{...ref(x),account:a.id,what});opened.delete(id);await showShare();status(said);});
   img.loading="lazy";img.alt="";img.src=`/cover/${encodeURIComponent(x.episode)}/${encodeURIComponent(x.clip)}?key=${encodeURIComponent(key)}`;
   text.append(node("b",x.title.replace(/\s*#\S+/g,"")),node("small",x.work));
   if(x.banner&&a.place==="tiktok")text.append(node("small","С баннером: собран до появления чистых версий. В TikTok лучше без него","bad"));
   const top=node("div",null,"open");top.append(img,text);line.append(top);
   const go=btn(android?.sendTo?"Открыть в "+places[a.place]:"Скопировать текст",opened.has(id)?"quiet":"go"),done=btn("Выложил",opened.has(id)?"go":"quiet"),skip=btn("Не сюда");
   if(a.ad&&!x.ad){go.textContent="Поставить рекламу";go.className="go";done.disabled=true;go.onclick=wrap(async()=>{if(!a.picture)throw Error("Сначала добавь заказ в разделе «Реклама» ниже.");await waitJob((await api("/api/ad",{...ref(x),account:a.id})).job);await showShare();status("Готово, теперь открывай.");});}
   else go.onclick=wrap(async()=>{await copy((a.ad?"Реклама\n":"")+x.text);if(android?.sendTo)await onPhone("sendTo",x.episode,x.clip,a.ad?"ad:"+a.place:a.place);opened.add(id);await showShare();status(a.ad?"Текст скопирован. Перед публикацией включи отметку о рекламе.":"Текст скопирован, вставь его в описание.");});
   done.onclick=mark("out",a.ad&&a.order?"Отметил. Теперь сдай ссылку на площадке, кнопка в разделе «Реклама».":`Отметил: вышел в @${a.name}.`);skip.onclick=mark("skip","Подобрал другой.");
   acts.append(go,done,skip);line.append(acts);box.append(line);
  }
  list.append(box);
 }
 const past=$("#share-recent");past.replaceChildren();$("#share-done").hidden=!s.recent.length;
 for(const x of s.recent){const line=node("div",null,"slot"),text=node("span"),b=btn("Вернуть");text.append(node("b",x.title.replace(/\s*#\S+/g,"")),node("small",`${places[x.place]} · @${x.name} · ${new Date(x.day+"T12:00").toLocaleDateString("ru",{day:"numeric",month:"short"})}`));
  if(x.state==="failed"){text.append(node("small","Не вышел: "+(x.text||"площадка не назвала причину"),"bad"));b.textContent="Повторить";}
  if(x.state==="published"){line.append(text);if(x.url){const go=node("a","Открыть");go.href=x.url;go.target="_blank";go.rel="noopener noreferrer";line.append(go);}past.append(line);continue;}
  b.onclick=wrap(async()=>{await api("/api/hand",{...ref(x),account:x.account,what:"undo"});await showShare();status("Отметку снял.");});line.append(text,b);past.append(line);}
}
// Publishing through the service: one timetable for all accounts, looked through and sent with one button.
let table=[];const levels={PUBLIC_TO_EVERYONE:"Все",MUTUAL_FOLLOW_FRIENDS:"Друзья",FOLLOWER_OF_CREATOR:"Подписчики",SELF_ONLY:"Только я"};
const at=t=>new Date(t).toLocaleString("ru",{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
function autoShare(s){
 const byself=s.accounts.filter(a=>!a.holds),who=Object.fromEntries(s.accounts.map(a=>[a.id,a])),ahead=$("#ahead"),list=$("#table"),wait=$("#waiting");table=s.timetable;
 $("#auto-share").hidden=!byself.length&&!s.waiting.length;$("#sync").hidden=!s.zernio;showAds(s);
 ahead.replaceChildren();for(const n of [1,3,7]){const b=btn(String(n),"");b.setAttribute("aria-pressed",String(n===s.ahead));b.onclick=wrap(async()=>{await api("/api/settings",{ahead:n});await showShare();});ahead.append(b);}
 list.replaceChildren();$("#table-box").hidden=$("#consent").hidden=$("#spread").hidden=!table.length;
 $("#table-head").textContent=`Посмотреть: ${clips(table.length)}`;$("#spread").textContent=`Запланировать ${clips(table.length)}`;
 for(const x of table){
  const a=who[x.account],line=node("div",null,"slot give"),img=node("img"),text=node("span"),top=node("div",null,"open"),acts=node("div",null,"row"),play=btn("Посмотреть"),skip=btn("Не сюда");
  img.loading="lazy";img.alt="";img.src=`/cover/${encodeURIComponent(x.episode)}/${encodeURIComponent(x.clip)}?key=${encodeURIComponent(key)}`;
  text.append(node("b",x.title.replace(/\s*#\S+/g,"")),node("small",`${at(x.when)} · ${places[a.place]} @${a.name}`+(a.ad?" · с рекламой":"")));top.append(img,text);
  play.onclick=()=>{const old=line.querySelector("video");if(old){old.remove();return;}const v=node("video");v.controls=v.playsInline=v.autoplay=true;v.src=`/media/${encodeURIComponent(x.episode)}/${encodeURIComponent(x.clip)}/${x.file}?key=${encodeURIComponent(key)}`;line.append(v);};
  skip.onclick=wrap(async()=>{await api("/api/hand",{...ref(x),account:a.id,what:"skip"});await showShare();status("Подобрал другой.");});
  acts.append(play,skip);line.append(top,acts);list.append(line);
 }
 wait.replaceChildren();$("#waiting-box").hidden=!s.waiting.length;$("#waiting-head").textContent=`Уже в расписании: ${s.waiting.length}`;
 for(const x of s.waiting){const line=node("div",null,"slot"),text=node("span"),b=btn("Снять");text.append(node("b",x.title.replace(/\s*#\S+/g,"")),node("small",`${at(x.when)} · ${places[x.place]} @${x.name}`+(x.state==="sending"?" · проверяю, принят ли":"")));
  b.onclick=wrap(async()=>{await api("/api/hand",{...ref(x),account:x.account,what:"undo"});await showShare();status("Снял с расписания.");});line.append(text,b);wait.append(line);}
 $("#zernio-state").textContent=s.zernio?"подключена":"";$("#zernio-steps").hidden=$("#zernio-field").hidden=s.zernio;$("#zernio-go").textContent=s.zernio?"Отключить":"Подключить";$("#zernio-go").className=s.zernio?"quiet":"go";
 $("#zernio-note").textContent=s.zernio?"Подключена. Ролики выходят сами, даже когда телефон выключен."+(s.views_problem?" "+s.views_problem:""):"Ролики будут выходить сами в TikTok и Instagram по расписанию, на все аккаунты сразу.";
 const view=$("#ad-view");view.hidden=$("#ad-drop").hidden=!app.ad;$("#ad-pick").textContent=app.ad?"Заменить":"Выбрать картинку";if(app.ad)view.src=`/ad.png?key=${encodeURIComponent(key)}&at=${app.ad}`;
}
// Paid orders: where to take them, what the program thinks of each and which clips did best.
const away=(label,url,cls="quiet")=>{const a=node("a",label,cls);a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a;},cash=n=>"$"+(Number.isInteger(n)?n:n.toFixed(2));
function showAds(s){
 const d=s.ads,list=$("#order-list"),sites=$("#order-sites"),file=$("#ad-file-links"),now=d.orders.filter(o=>o.now),some=s.accounts.some(a=>a.ad),act=(o,what,more={})=>wrap(async()=>{await api("/api/order",{what,id:o.id,...more});await showShare();});
 $("#ad-state").textContent=d.file.length?`сдай ссылок: ${d.file.length}`:now.length?now.map(o=>o.name).join(", "):"";
 $("#ad-hint").textContent=!some?"Включи «Под рекламу» в настройках аккаунта выше. Туда пойдут ролики с логотипом, остальные аккаунты останутся чистыми.":!d.orders.length?"Добавь заказ. Программа проверит условия и сама поставит логотип.":now.length?"":"Подходящего заказа сейчас нет.";
 sites.replaceChildren();for(const x of d.sites){const row=node("div",null,"site");row.append(away(x.name,x.url),node("small",x.about));sites.append(row);}
 file.replaceChildren();if(d.file.length)file.append(node("h3","Сдай ссылки"));
 for(const x of d.file){
  const line=node("div",null,"slot give"),text=node("span"),acts=node("div",null,"row"),late=x.order.minutes?` · за ${x.order.minutes>=120?Math.round(x.order.minutes/60)+" ч":x.order.minutes+" мин"} после выхода`:"";
  text.append(node("b",x.title.replace(/\s*#\S+/g,"")),node("small",`${x.order.name} · @${x.name}${late}`));
  if(x.url){const c=btn("Копировать");c.onclick=wrap(async()=>{await copy(x.url);status("Ссылка скопирована.");});acts.append(c);}
  if(x.order.url)acts.append(away("Открыть заказ",x.order.url));
  const done=btn("Сдал","go");done.onclick=wrap(async()=>{await api("/api/hand",{...ref(x),account:x.account,what:"filed"});await showShare();});acts.append(done);line.append(text,acts);file.append(line);
 }
 list.replaceChildren();
 for(const o of d.orders){
  const box=node("div",null,"account order"),head=node("div",null,"account-head"),name=node("div"),acts=node("div",null,"row"),facts=[o.rate?`${cash(o.rate)} за 1000`:"ставка не указана",o.cap?`до ${cash(o.cap)} за ролик`:"",o.minimum?`от ${short(o.minimum)} просмотров`:"",o.until?"до "+new Date(o.until+"T12:00").toLocaleDateString("ru",{day:"numeric",month:"short"}):""];
  name.append(node("b",o.name),node("small",facts.filter(Boolean).join(" · ")),node("small",o.now?"Стоит в новых роликах":o.off?"На паузе":o.verdict==="no"?"Не беру":o.verdict==="ask"&&!o.fine?"Проверь условия":"Подходит, но есть выгоднее или нет аккаунта",o.verdict==="no"?"bad":""));
  if(o.logo){const img=node("img");img.alt="";img.src=`/order/${o.id}.png?key=${encodeURIComponent(key)}&at=${o.logo}`;head.append(img);}
  head.append(name);box.append(head);if(o.summary)box.append(node("p",o.summary,"fine"));
  if(!(o.verdict==="ask"&&o.fine))for(const w of o.why)box.append(node("p",w,"fine"));
  if(o.verdict==="ask"&&!o.fine){const ok=btn("Подходит","go");ok.onclick=wrap(async()=>{let more={};if(!o.rate){const v=prompt("Сколько долларов платят за 1000 просмотров?");if(v==null)return;more={rate:Number(v.replace(",","."))};}await api("/api/order",{what:"fine",id:o.id,...more});await showShare();});acts.append(ok);}
  else if(o.verdict!=="no"){const pause=btn(o.off?"Включить":"Пауза"),first=btn(o.first?"Пусть решает программа":"Ставить этот");pause.onclick=act(o,"pause");first.onclick=act(o,"first");if(!o.off&&(o.first||!o.now))acts.append(first);acts.append(pause);}
  if(o.url)acts.append(away("Открыть",o.url));
  const drop=btn("Удалить");drop.onclick=()=>{if(confirm(`Удалить заказ «${o.name}»?`))act(o,"drop")();};acts.append(drop);box.append(acts);list.append(box);
 }
 $("#contest-box").hidden=!s.ads.file.length&&!d.rows.length&&!d.orders.length;const rows=$("#contest");rows.replaceChildren();
 $("#contest-note").textContent=!d.rows.length?(s.zernio?s.views_problem||"Просмотров пока нет. Нажми «Обновить аккаунты и просмотры».":"Просмотры видны, когда подключена автопубликация Zernio."):(d.ad!=null&&d.plain!=null?`Обычный ролик с рекламой набирает ${short(d.ad)}, без неё ${short(d.plain)}`.replace(/\.?$/,". "):"Сравню с рекламой и без, когда наберётся по 5 роликов. ")+(d.money?`По условиям заказов выходит ${cash(d.money)}, если засчитают все просмотры.`:"");
 d.rows.forEach((x,n)=>{const line=node("div",null,"slot"),text=node("span");text.append(node("b",`${n+1}. ${x.title.replace(/\s*#\S+/g,"")}`),node("small",[`${short(x.views)} просмотров`,x.ad?x.order?.name||"с рекламой":"без рекламы","@"+x.name,x.money?cash(x.money):""].filter(Boolean).join(" · ")));line.append(text);if(x.url)line.append(away("Открыть",x.url,""));rows.append(line);});
}
$("#order").onsubmit=wrap(async()=>{
 const f=$("#order-logo").files[0],text=$("#order-text").value.trim();if(!text)throw Error("Вставь условия заказа.");if(!f)throw Error("Приложи логотип.");
 const r=await waitJob((await api("/api/order",{text,url:$("#order-url").value.trim(),file:await send(f)})).job);
 $("#order").reset();$("#order-box").open=false;await refresh();await showShare();
 status(r.verdict==="no"?`«${r.name}» не беру. ${r.why[0]}`:r.verdict==="ask"?`«${r.name}»: проверь условия.`:`«${r.name}» подходит.`,r.verdict==="no");
});
// The choices of one account. TikTok forbids choosing for the author, so nothing is marked in advance.
function tune(box,a,s){
 const more=node("details"),form=node("div",null,"grid"),set=change=>wrap(async()=>{await api("/api/account/set",{id:a.id,...change()});await showShare();});
 const flag=(label,on,change)=>{const l=node("label",null,"switch wide"),i=node("input");i.type="checkbox";i.checked=!!on;l.append(node("span",label),i);i.onchange=change(i);form.append(l);return i;};
 more.append(node("summary","Настройки"),form);
 if(a.place==="tiktok"&&a.link&&s.zernio&&!a.ad){
  const label=node("label","Кто увидит","field wide"),pick=node("select"),now=a.tik||{};pick.add(new Option("Выбери",""));for(const l of a.levels||[])pick.add(new Option(levels[l]||l,l));pick.value=now.privacy||"";label.append(pick);form.append(label);
  const names={comment:"Разрешить комментарии",duet:"Разрешить дуэты",stitch:"Разрешить склейки"},boxes={},send=()=>set(()=>({privacy:pick.value,...Object.fromEntries(Object.entries(boxes).map(([k,i])=>[k,i.checked]))}));
  for(const k of a.may||[])boxes[k]=flag(names[k],now[k],()=>e=>{if(pick.value)send()(e);});
  pick.onchange=e=>{if(pick.value)send()(e);};more.open=!now.privacy;
 }
 flag("Под рекламу",a.ad,i=>set(()=>({ad:i.checked})));
 if(a.ad&&a.order)form.append(node("p",`Сейчас ставлю «${a.order}».`,"fine wide"));
 if(a.ad&&!a.order){const label=node("label","Платят за 1000 просмотров, $","field wide"),i=node("input");i.inputMode="decimal";i.maxLength=7;i.value=a.rate||"";i.placeholder="0.3";label.append(i);form.append(label);i.onchange=set(()=>({rate:Number(i.value.replace(",","."))||0}));}
 box.append(more);
}
$("#spread").onclick=wrap(async()=>{const r=await waitJob((await api("/api/spread",{seen:true,items:table.map(({account,episode,clip,when})=>({account,episode,clip,when}))})).job).finally(()=>showShare());status(r.notice||`В расписании ${clips(r.spread)}.`,!!r.notice);});
$("#sync").onclick=wrap(async()=>{await waitJob((await api("/api/accounts",{})).job);await showShare();status("Обновил.");});
$("#zernio").onsubmit=wrap(async()=>{
 const key=app.zernio?"":$("#zernio-key").value.trim();if(!app.zernio&&!key)throw Error("Вставь ключ Zernio.");
 $("#zernio-go").textContent="Проверяю";
 try{await api("/api/zernio",{key});$("#zernio-key").value="";}finally{await refresh();await showShare();}
 status(key?"Автопубликация подключена.":"Отключил. Что уже стоит в расписании Zernio, выйдет.");
});
$("#ad-pick").onclick=()=>{$("#ad-file").value="";$("#ad-file").click();};
$("#ad-file").onchange=wrap(async()=>{const f=$("#ad-file").files[0];if(!f)return;await waitJob((await api("/api/banner",{ad:true,file:await send(f)})).job);await showShare();status("Рекламный баннер сохранён.");});
$("#ad-drop").onclick=wrap(async()=>{await api("/api/banner",{ad:true});await refresh();await showShare();});
$("#account").onsubmit=wrap(async()=>{
 const t=$("#acc-theme"),first=!app.settings.accounts.some(a=>a.place==="tiktok");await api("/api/account",{place:$("#acc-place").value,name:$("#acc-name").value,theme:t.value,about:t.value?t.selectedOptions[0].text:""});
 const tik=$("#acc-place").value==="tiktok";$("#acc-name").value="";await refresh();await showShare();status(tik&&first&&app.banner?"Добавил. Новые ролики буду собирать ещё и без баннера, это немного дольше.":"Аккаунт добавлен.");
});
$("#vidiq").onsubmit=wrap(async()=>{
 const key=app.vidiq?"":$("#vidiq-key").value.trim();if(!app.vidiq&&!key)throw Error("Вставь ключ vidIQ.");
 $("#vidiq-go").textContent="Проверяю";
 try{await api("/api/vidiq",{key});$("#vidiq-key").value="";}finally{await refresh();}
 status(key?"vidIQ подключён.":"vidIQ отключён.");
});
const short=n=>n>=1e6?(n/1e6).toFixed(1).replace(".0","").replace(".",",")+" млн":n>=1e3?Math.round(n/1e3)+" тыс.":String(n);
function showTrends(t){
 const root=$("#trend-result");root.replaceChildren();$("#trend-empty").hidden=true;
 const part=(name,...items)=>root.append(node("h2",name),...items);
 root.append(node("p",t.sources.length?"Источники: "+t.sources.join(", ")+".":"Источники сейчас не отвечают.","fine"));
 for(const p of t.problems)root.append(node("p",p,"warning"));
 if(t.insights.length){part("Общее у популярных");for(const x of t.insights)root.append(node("p",x[0].toUpperCase()+x.slice(1)+"."));}
 if(t.words.length||t.searches.length){
  const c=node("div",null,"chips");
  if(t.words.length)t.words.forEach(w=>{const s=node("span",w.text);if(w.score)s.append(node("b",String(Math.round(w.score))));c.append(s);});else t.searches.forEach(x=>c.append(node("span",x)));
  part("Что ищут",c);if(t.words.length)root.append(node("p","Число — оценка vidIQ: чем выше, тем больше спрос и меньше конкуренция.","fine"));
 }
 if(t.tags.length){const c=node("div",null,"chips");t.tags.slice(0,18).forEach(x=>c.append(node("span",x)));part("Теги для роликов",c);}
 if(t.videos.length){part("Сейчас набирают просмотры");for(const v of t.videos){const a=link("https://www.youtube.com/shorts/"+encodeURIComponent(v.id),v.title);a.className="rival";a.append(node("small",`${v.channel}, ${short(v.views)} просмотров, ${short(v.vph)} в час`));root.append(a);}}
 else if(!app.vidiq&&!app.youtube)root.append(node("p","Чтобы видеть ролики конкурентов, подключи YouTube или vidIQ на вкладке «Канал».","fine"));
}
$("#trend-form").onsubmit=wrap(async()=>{const title=$("#trend-title").value.trim();if(!title)throw Error("Введи тайтл или тему.");document.activeElement.blur?.();showTrends((await waitJob((await api("/api/trends",{title})).job)).trends);});
$("#client-pick").onclick=()=>$("#client").click();
$("#client").onchange=e=>{$("#client-pick").textContent=e.target.files[0]?.name||"Выбрать скачанный JSON";};
$("#connect").onsubmit=wrap(async()=>{
 const f=$("#client").files[0];if(!f)throw Error("Сначала выбери скачанный JSON.");
 const r=await waitJob((await api("/api/youtube",{client:await send(f)})).job);$("#client").value="";$("#client-pick").textContent="Выбрать скачанный JSON";status("Канал подключён: "+r.channel);
});
$("#check-now").onclick=wrap(async()=>{const r=await waitJob((await api("/api/check",{})).job);status(!r.checked?"Свежих роликов на YouTube нет, проверять нечего.":r.problems?"Есть проблема, смотри вкладку «Ролики».":`Проверено: ${clips(r.checked)}. Новых блокировок нет.`,!!r.problems);});
let told=0;
function alerts(){const all=app.alerts||[];if(all.length>told)status(all[all.length-1],true);told=all.length;}
setInterval(async()=>{if(busy||document.hidden||dirty.size||!app.youtube)return;try{const n=(await api("/api/state")).alerts;if(n.length!==told&&!busy){await refresh();if(document.querySelector(".clip details[open]")===null)await showQueue();alerts();}}catch{}},120000);
$("#hide-country").onclick=wrap(async()=>{if(!confirm("Убрать страну из «О канале»? Описание и ключевые слова останутся. Для монетизации YouTube может попросить выбрать страну снова, это делается в Studio."))return;const r=await waitJob((await api("/api/country",{})).job);status(r.hidden?"Страну убрал. В «О канале» может обновиться не сразу.":"Страна и так не указана.");});
$("#forget").onclick=wrap(async()=>{if(!confirm("Отключить канал? Уже загруженные ролики останутся на YouTube."))return;await api("/api/youtube/forget",{});await refresh();});

(async()=>{try{await refresh();if(app.active&&!watching){locks(true);try{const r=await waitJob(app.active);if(r.count!==undefined||r.planned!==undefined)finished(r);}finally{locks(false);}}
 else if(app.unfinished){selected=app.unfinished;locks(true);try{await refresh();selected=app.unfinished;await goOn();}finally{locks(false);}}
 else await showQueue();alerts();}catch(x){rest();status(x.message,true);}})();

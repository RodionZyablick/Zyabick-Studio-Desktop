"use strict";
const $=s=>document.querySelector(s);
let key=location.hash.slice(1);
if(key){sessionStorage.setItem("zykey",key);history.replaceState(null,"","/");}
else key=sessionStorage.getItem("zykey")||"";
let selected="",queueData=null,busy=false,chosen=new Set(),dirty=new Set(),localVideo=null,watching=false,canSchedule=false,nativeVideo=null;
// Set by the Android app; undefined in the desktop window and in a browser.
const android=window.ZyabickAndroid,androidCalls=new Map();
let androidCall=0;
function onPhone(method,...args){return new Promise((resolve,reject)=>{const id=String(++androidCall);androidCalls.set(id,{resolve,reject});android[method](id,...args);});}
if(android){
 window.zyabickAndroid={
  reply(id,ok,value){const c=androidCalls.get(id);androidCalls.delete(id);if(c)ok?c.resolve(value):c.reject(Error(value));},
  progress(text){$("#progress").textContent=text;}
 };
 document.documentElement.classList.add("android");
 $("#filename").textContent="Выбери видео и SRT";
 $("#drop small").textContent="Отметь оба файла сразу: удержи первый, затем нажми второй";
 $("#reveal").classList.add("primary");
 $("#reveal").textContent="Сохранить все в галерею";
}
const tabNames={create:"МОНТАЖ",library:"РОЛИКИ",channel:"КАНАЛ"};
function view(name){
 if(!(name in tabNames))return;
 document.querySelectorAll("[data-screen]").forEach(el=>el.hidden=el.dataset.screen!==name);
 document.querySelectorAll("[data-view]").forEach(el=>{const on=el.dataset.view===name;el.classList.toggle("current",on);el.setAttribute("aria-pressed",String(on));});
 $("#crumb").textContent=tabNames[name];
 window.scrollTo({top:0});
}
document.querySelectorAll("[data-view]").forEach(el=>el.onclick=()=>view(el.dataset.view));
const okText={ready_for_review:"Готов к просмотру",rendering:"Обрабатывается",failed:"Ошибка монтажа",needs_subtitles:"Нужны субтитры"};
function node(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;}
function status(s,err=false){const n=$("#notification");n.textContent=s;n.className=err?"warning":"okay";}
function locks(on){busy=on;document.querySelectorAll("[data-lock]").forEach(e=>{e.disabled=on;});}
async function api(url,body,headers={}){
 const h={"X-Zyabick-Key":key,...headers};
 if(body!==undefined && !(body instanceof Blob)){h["Content-Type"]="application/json";body=JSON.stringify(body);}
 const r=await fetch(url,{headers:h,method:body===undefined?"GET":"POST",body});
 const value=await r.json();
 if(!r.ok)throw Error(value.error||`Ошибка ${r.status}`);
 return value;
}
async function pickFile(f){if(!f)return "";$("#progress").textContent="Копирую на этот компьютер: "+f.name;return (await api("/api/import",f,{"X-File-Name":encodeURIComponent(f.name)})).id;}
async function refresh(){
 const data=await api("/api/state");
 const d=data.dependencies, missing=[];
 if(!d.ffmpeg||!d.ffprobe)missing.push("FFmpeg / FFprobe");
 if(!d.asr)missing.push("распознавание речи — можно использовать SRT");
 if(!d.youtube)missing.push("Google API — нужен только для загрузки");
 if(android)$("#deps").textContent=d.ffmpeg&&d.ffprobe?"✓ Монтаж готов · субтитры из файла SRT":"FFmpeg не запускается на этом телефоне";
 else $("#deps").textContent=missing.length?"Не установлено: "+missing.join(" · "):"✓ Монтаж, распознавание и YouTube готовы к подключению";
 $("#deps").className=(android?!d.ffmpeg||!d.ffprobe:missing.length)?"warning":"okay";
 $("#channel-status").textContent=data.channel?`✓ Подключён: ${data.channel.title}`:"Канал не подключён. Монтаж работает без входа.";
 canSchedule=!!data.channel?.can_schedule;
 $("#mode").textContent=data.channel?"● Канал подключён":"● Локальный режим";
 const q=$("#queues");q.replaceChildren();$("#reveal").hidden=!data.queues.length;
 if(!data.queues.length){q.add(new Option("Пока нет серий",""));return data;}
 if(!data.queues.includes(selected))selected=data.queues[0];
 data.queues.forEach(x=>q.add(new Option(x.replace("Episode_","Серия · "),x,x===selected,x===selected)));
 q.value=selected;
 return data;
}
async function waitJob(id,selectResult=true){
 watching=true;try{
  for(;;){
    const data=await api("/api/state"),j=data.jobs[id];
    if(!j)throw Error("Не найдена задача. Перезапусти программу.");
    $("#progress").textContent=j.message;
    if(j.state==="failed"){await refresh();if(selected)await showQueue();throw Error(j.message);}
    if(j.state==="done"){
      if(selectResult&&j.result?.episode){selected=j.result.episode;chosen.clear();dirty.clear();view("library");}
      await refresh();if(selected)await showQueue();
      const completed=j.result?.count!==undefined?`Готово роликов: ${j.result.count}`:j.result?.publish_at?`Дата выхода: ${j.result.publish_at}`:"Готово.";
      const partial=j.result?.partial||0, text=partial?completed+` · не удалось собрать: ${partial}. Причины в списке.`:completed;
      status(text,!!partial);$("#progress").textContent=completed;
      return j.result;
    }
    await new Promise(r=>setTimeout(r,700));
  }
 }finally{watching=false;}
}
function wrap(fn){return async e=>{e.preventDefault();if(busy)return;locks(true);status("");try{await fn(e);}catch(x){status(x.message,true);$("#progress").textContent="Проверь сообщение об ошибке.";}finally{locks(false);}};}
function media(name,clip){return `/media/${encodeURIComponent(selected)}/${encodeURIComponent(clip)}/${name}?key=${encodeURIComponent(key)}`;}
function link(url,label){const a=node("a",label);a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a;}
function label(text,field){const n=node("label",text);n.append(field);return n;}
function btn(text){const b=node("button",text);b.type="button";b.dataset.lock="";b.disabled=busy;return b;}
function scheduleActions(r){
 const wrapEl=node("div",null,"actions");
 if(!r.upload)return wrapEl;
 const vid=r.upload.video_id;
 if(!/^[A-Za-z0-9_-]{11}$/.test(vid))return wrapEl;
 wrapEl.append(link("https://studio.youtube.com/video/"+vid+"/edit","Проверить в Studio ↗"));
 if(r.schedule){wrapEl.append(node("span","Запланировано: "+new Date(r.schedule.publish_at).toLocaleString(),"okay"));return wrapEl;}
 if(r.upload.privacy!=="private"||!canSchedule)return wrapEl;
 const dt=node("input");dt.type="datetime-local";dt.setAttribute("aria-label","Местные дата и время выхода");
 const b=btn("Запланировать выход");
 b.onclick=wrap(async()=>{
  if(dirty.size)throw Error("Сначала сохрани правки.");
  if(!dt.value)throw Error("Выбери будущую дату и время.");
  const date=new Date(dt.value);
  if(!confirm(`Публичный выход ${date.toLocaleString()}. Ты проверил именно этот ролик, права и ограничения в Studio?`))return;
  const v=await api("/api/schedule",{episode:selected,clip:r.folder,date:date.toISOString(),reviewed:true});
  await waitJob(v.job);
 });
 wrapEl.append(dt,b);return wrapEl;
}
function timestamp(t){
 const seconds=Math.floor(t);
 return Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0");
}
async function showQueue(){
 queueData=await api("/api/queue?episode="+encodeURIComponent(selected));
 const root=$("#clips");root.replaceChildren();
 $("#empty").hidden=queueData.results.length>0;
 $("#empty").textContent="Нет подходящих сцен. Можно проверить субтитры или выбрать более широкий отбор.";
 const sources={selected:"SRT вручную",adjacent:"SRT рядом с видео",speech:"распознавание речи"};
 $("#count").textContent=(queueData.results.length?"· "+queueData.results.length:"")+(sources[queueData.subtitle_source]?" · "+sources[queueData.subtitle_source]:"");
 const live=queueData.privacy==="local_only";
 $("#send").hidden=!!android||!live||!queueData.results.some(x=>x.state==="ready_for_review"&&!x.upload&&!x.pending);
 for(const r of queueData.results){
  const card=node("article",null,queueData.look==="zyablick"?"clip square":"clip"),top=node("div",null,"top");
  top.append(node("h3",r.meta?.title||r.folder),node("span",r.pending?"Нужно сверить Studio":r.upload?"Приватная загрузка":okText[r.state]||r.state,"chip"));card.append(top);
  if(r.reason){card.append(node("p",r.reason,"warning"));root.append(card);continue;}
  if(!r.meta){root.append(card);continue;}
  if(r.source_spans?.length)card.append(node("p","Из исходника: "+r.source_spans.map(([a,b])=>timestamp(a)+"–"+timestamp(b)).join(" · ")));
  for(const w of r.warnings||[])card.append(node("p","Проверь: "+w,"warning"));
  const grid=node("div",null,"body"),video=node("video");
  video.controls=true;video.preload="none";video.playsInline=true;video.src=media("Short_Final.mp4",r.folder);
  const form=node("form");
  const title=node("input");title.value=r.meta.title;title.maxLength=100;title.required=true;title.spellcheck=true;
  const desc=node("textarea");desc.value=r.meta.description;desc.maxLength=5000;
  const tags=node("input");tags.value=(r.meta.tags||[]).join(", ");
  const variants=node("select");variants.add(new Option("Выбрать другой заголовок",""));(r.meta.title_candidates||[]).forEach(x=>variants.add(new Option(x,x)));
  variants.onchange=()=>{if(variants.value){title.value=variants.value;dirty.add(r.folder);}};
  const actions=node("div",null,"actions");
  actions.append(link(media("Short.srt",r.folder),"Субтитры SRT ↗"),link(media("YouTube.json",r.folder),"Метаданные JSON ↗"));
  if(android){
    const save=btn("Сохранить в галерею"),share=btn("Поделиться");
    save.onclick=wrap(async()=>{await onPhone("saveClip",selected,r.folder);status("Сохранено в галерею: Movies/Zyabick.");});
    share.onclick=wrap(()=>onPhone("shareClip",selected,r.folder));
    actions.prepend(save,share);
  }
  if(!r.pending&&!r.upload){
    const save=btn("Сохранить правки");save.type="submit";actions.prepend(save);
    const check=node("input");check.type="checkbox";check.checked=chosen.has(r.folder);
    check.onchange=()=>{if(check.checked)chosen.add(r.folder);else chosen.delete(r.folder);};
    const c=label("Выбрать для приватной загрузки",check);c.className="check";if(live&&!android)actions.append(c);
    form.oninput=e=>{if([title,desc,tags].includes(e.target))dirty.add(r.folder);};
    form.onsubmit=wrap(async()=>{
      await api("/api/edit",{episode:selected,clip:r.folder,title:title.value,description:desc.value,tags:tags.value.split(",").map(x=>x.trim()).filter(Boolean)});
      dirty.delete(r.folder);top.querySelector("h3").textContent=title.value;if(!dirty.size)await showQueue();status("Правки сохранены.");
    });
  }else{[title,desc,tags,variants].forEach(x=>x.disabled=true);}
  form.append(label("Название",title),variants,label("Описание и хэштеги",desc),label("Теги через запятую",tags),actions,scheduleActions(r));
  grid.append(video,form);card.append(grid);root.append(card);
 }
}
const uploader=$("#video"),drop=$("#drop");
let automaticTitle="",phoneSrt=null;
const srtInput=$("#srt"),sidecar=$("#sidecar");
function subtitleStatus(){
 const file=srtInput.files[0];
 $("#sidecar-row").hidden=!nativeVideo?.sidecar||!!file;
 $("#add-srt").hidden=!(nativeVideo||localVideo)||!!file||!!phoneSrt||!!(nativeVideo?.sidecar&&sidecar.checked);
 $("#subtitle-status").textContent=file?"Субтитры: "+file.name+" (вручную)"
    :phoneSrt?"✓ Субтитры: "+phoneSrt.name
    :nativeVideo?.sidecar&&sidecar.checked?"Субтитры рядом с видео: "+nativeVideo.sidecar
    :nativeVideo||localVideo?(android?"Добавь SRT к этому видео.":"Субтитры: распознавание речи или SRT вручную.")
    :"Субтитры: выбери видео.";
}
function changeSource(clear){
 if(clear)srtInput.value="";
 sidecar.checked=!!nativeVideo?.sidecar;
 subtitleStatus();
}
srtInput.onchange=subtitleStatus;
$("#add-srt").onclick=()=>android?pickOnPhone():srtInput.click();
sidecar.onchange=subtitleStatus;

function setFilename(fileName){
 $("#filename").textContent=fileName||(android?"Выбери видео и SRT":"Выбери видео");
 const title=$("#make").elements.title;
 if(fileName&&(!title.value.trim()||title.value===automaticTitle)){
  automaticTitle=fileName.replace(/\.[^.]+$/,"").slice(0,120);
  title.value=automaticTitle;
 }
}
function name(){const f=uploader.files[0], hadSource=!!(nativeVideo||localVideo);nativeVideo=null;phoneSrt=null;localVideo=f||null;setFilename(f?.name);changeSource(hadSource);}

$("#pick").onclick=async()=>{
 if(android)return pickOnPhone();
 try{
  if(!window.pywebview?.api?.pick_video){uploader.click();return;}
  const pick=await window.pywebview.api.pick_video(key);
  if(pick){const hadSource=!!(nativeVideo||localVideo);nativeVideo=pick;localVideo=null;uploader.value="";setFilename(pick.name);changeSource(hadSource);}
 }catch(e){status(e.message||String(e),true);}
};
async function pickOnPhone(){
 if(busy)return;
 locks(true);status("");
 try{
  const pick=await onPhone("pickVideo");
  if(pick?.video){const old=!!nativeVideo;nativeVideo=pick.video;phoneSrt=pick.srt;setFilename(nativeVideo.name);changeSource(old);}
  else if(pick?.srt){phoneSrt=pick.srt;srtInput.value="";subtitleStatus();}
  if(pick)$("#progress").textContent=nativeVideo?(phoneSrt?"Всё готово: нажми «Собрать Shorts»":"Видео готово, добавь SRT"):"Теперь выбери видео";
 }catch(e){
  // The previous copy is dropped when a new one starts.
  nativeVideo=null;phoneSrt=null;setFilename("");changeSource(false);
  status(e.message,true);$("#progress").textContent="Проверь сообщение об ошибке.";
 }finally{locks(false);}
}
uploader.onchange=name;
$("#look").onchange=e=>{
 const square=e.target.value==="zyablick";
 $("#make").elements.seconds.value=square?32:44;
 $("#crop-row").hidden=square;
};
drop.ondragover=e=>{e.preventDefault();drop.classList.add("over");};
drop.ondragleave=()=>drop.classList.remove("over");
drop.ondrop=e=>{e.preventDefault();drop.classList.remove("over");if(!busy&&e.dataTransfer.files.length){uploader.files=e.dataTransfer.files;name();}};
$("#reveal").onclick=wrap(async()=>{
 if(android){
  const ready=queueData.results.filter(x=>x.state==="ready_for_review");
  if(!ready.length)throw Error("В этой серии нет готовых роликов.");
  for(const [i,r] of ready.entries()){$("#progress").textContent=`Сохраняю ${i+1} из ${ready.length}`;await onPhone("saveClip",selected,r.folder);}
  $("#progress").textContent="Готов к работе";status(`Сохранено в галерею: ${ready.length}. Папка Movies/Zyabick.`);return;
 }
 await api("/api/reveal",{episode:selected});status("Папка открывается.");});
$("#demo").onclick=wrap(async()=>{
 if(dirty.size)throw Error("Сначала сохрани правки.");
 const r=await api("/api/demo",{});await waitJob(r.job);
});
$("#make").onsubmit=wrap(async e=>{
 const form=new FormData(e.target),file=localVideo||uploader.files[0],srt=srtInput.files[0],useSidecar=!!(nativeVideo?.sidecar&&sidecar.checked&&!srt);
 if(!file&&!nativeVideo)throw Error("Укажи видео.");
 const d=await api("/api/state");if(!d.dependencies.ffmpeg||!d.dependencies.ffprobe)throw Error("Сначала установи FFmpeg / FFprobe. Инструкция в README.");
 if(!srt&&!phoneSrt&&!useSidecar&&!d.dependencies.asr)throw Error(android?"Выбери файл SRT с субтитрами: распознавания речи в версии для Android нет.":"Нужен SRT или автоматическое распознавание. Для распознавания запусти ENABLE-EXTRAS.cmd.");
 if(form.has("mute")&&!srt&&!phoneSrt&&!useSidecar)throw Error("При отключении звука приложи SRT.");
 if(dirty.size)throw Error("Сначала сохрани правки в открытой очереди.");
 const videoId=nativeVideo?.id||await pickFile(file),srtId=srt?await pickFile(srt):phoneSrt?.id||"";
 const r=await api("/api/process",{...Object.fromEntries(form),video:videoId,srt:srtId,sidecar:useSidecar,rights:true,mute:form.has("mute"),crop:form.has("crop")});
 await waitJob(r.job);
 uploader.value="";name();
});
$("#queues").onchange=async e=>{if(busy||dirty.size){e.target.value=selected;if(dirty.size)status("Сначала сохрани изменения в открытой очереди.",true);return;}selected=e.target.value;chosen.clear();try{if(selected)await showQueue();}catch(x){status(x.message,true);}};
$("#connect").onsubmit=wrap(async e=>{
 const f=new FormData(e.target);
 if(dirty.size)throw Error("Сначала сохрани правки.");
 if(!/^[A-Za-z0-9_-]{24}$/.test(f.get("channel_id"))||!f.get("channel_id").startsWith("UC"))throw Error("Введи Channel ID, который начинается с UC.");
 const d=await api("/api/state");if(!d.dependencies.youtube)throw Error("Для поддержки YouTube запусти ENABLE-EXTRAS.cmd.");
 const client=await pickFile($("#client").files[0]);
 const r=await api("/api/connect",{client,channel_id:f.get("channel_id"),schedule_access:f.has("schedule_access")});
 await waitJob(r.job,false);
});
$("#send").onsubmit=wrap(async e=>{
 if(!chosen.size)throw Error("Отметь хотя бы один ролик.");
 if(dirty.size)throw Error("Сначала сохрани правки.");
 const form=new FormData(e.target),list=[...chosen].map(x=>Number(x.substring(6))).sort((a,b)=>a-b);
 if(!["yes","no"].includes(form.get("kids"))||!["yes","no"].includes(form.get("synthetic")))throw Error("Укажи аудиторию и наличие синтетических материалов.");
 if(!confirm(`Загрузить приватно на Zyablick: ${list.join(", ")}? Я проверил ролики, права и метаданные.`))return;
 const r=await api("/api/upload",{episode:selected,indexes:list,reviewed:true,kids:form.get("kids")==="yes",synthetic:form.get("synthetic")==="yes"});
 await waitJob(r.job);
});
(async()=>{try{const d=await refresh();if(d.active&&!watching){locks(true);try{await waitJob(d.active);}finally{locks(false);}}else if(selected)await showQueue();}catch(x){status(x.message,true);}})();

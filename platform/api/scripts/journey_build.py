"""Builds the self-contained Journey.html product-story page.

Inputs (all under /root/journey):
  chapters.json  narrative: acts, scenes, captions, auto-task chips, stats
  shots/*.png    desktop screenshots captured by shoot.py
  ticker.json    real automated-task rows pulled from the demo org
Output:
  /var/www/bidar/Journey.html  (images embedded as JPEG base64 → single file)
"""

from __future__ import annotations

import base64
import io
import json
import pathlib

from PIL import Image

ROOT = pathlib.Path("/root/journey")
SHOTS = ROOT / "shots"
DEST = pathlib.Path("/var/www/bidar/Journey.html")
IMG_W = 1500
IMG_Q = 82
FONT = pathlib.Path("/var/www/bidar/platform/web/node_modules/vazirmatn/fonts/webfonts/Vazirmatn[wght].woff2")


def font_css() -> str:
    """The page ships as one offline file, and a CDN font is exactly what breaks on a
    slow or filtered connection — so the variable face is embedded instead of linked."""
    if not FONT.exists():
        return ""
    b64 = base64.b64encode(FONT.read_bytes()).decode()
    return (f"@font-face{{font-family:Vazirmatn;font-style:normal;font-weight:100 900;"
            f"font-display:swap;src:url(data:font/woff2;base64,{b64}) format('woff2')}}")


def embed(name: str) -> str:
    src = SHOTS / f"{name}.png"
    if not src.exists():
        return ""
    im = Image.open(src).convert("RGB")
    if im.width > IMG_W:
        im = im.resize((IMG_W, round(im.height * IMG_W / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=IMG_Q, optimize=True, progressive=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


CSS = r"""
:root{
  --bg:#f7f6fb; --bg-2:#ffffff; --panel:#ffffff; --ink:#171326; --ink-2:#4f4a63; --ink-3:#9d97b0;
  --line:#e0dceb; --line-2:#e6e3f0; --violet:#6d28d9; --violet-2:#5b21b6; --violet-soft:rgba(109,40,217,.09);
  --fuchsia:#c026d3; --amber:#b45309; --emerald:#047857; --rose:#be123c; --teal:#0d9488;
  --shadow:0 1px 2px rgba(23,19,38,.05),0 12px 34px rgba(23,19,38,.08);
  --shadow-lg:0 30px 90px rgba(38,26,80,.22);
  --radius:22px;
}
html[data-mode="dark"]{
  --bg:#0b0912; --bg-2:#131022; --panel:#161127; --ink:#ece9f6; --ink-2:#a9a3c2; --ink-3:#6b6486;
  --line:#2c2549; --line-2:#262040; --violet:#a78bfa; --violet-2:#c4b5fd; --violet-soft:rgba(167,139,250,.14);
  --fuchsia:#e879f9; --amber:#fbbf24; --emerald:#34d399; --rose:#fb7185; --teal:#2dd4bf;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 14px 40px rgba(0,0,0,.45);
  --shadow-lg:0 40px 120px rgba(0,0,0,.6);
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);direction:rtl;
  font:400 17px/1.85 Vazirmatn,Tahoma,"Segoe UI",sans-serif;
  -webkit-font-smoothing:antialiased;overflow-x:hidden}
body::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
  background:
    radial-gradient(60rem 34rem at 92% -6%, var(--violet-soft), transparent 62%),
    radial-gradient(46rem 30rem at 4% 104%, rgba(192,38,211,.07), transparent 60%)}
a{color:inherit}
h1,h2,h3,h4{margin:0;font-weight:800;letter-spacing:-.01em;line-height:1.3}
.wrap{position:relative;z-index:1;max-width:1240px;margin:0 auto;padding:0 30px}

/* ── top bar ── */
.bar{position:fixed;top:0;right:0;left:0;z-index:60;display:flex;align-items:center;gap:16px;
  padding:13px 26px;background:color-mix(in srgb,var(--bg) 82%,transparent);
  backdrop-filter:saturate(1.6) blur(16px);border-bottom:1px solid var(--line-2)}
.bar .logo{display:flex;align-items:center;gap:10px;font-weight:800;font-size:15px}
.bar .dot{width:11px;height:11px;border-radius:50%;background:linear-gradient(135deg,var(--violet),var(--fuchsia))}
.bar .crumb{color:var(--ink-3);font-size:13.5px}
.bar .sp{flex:1}
.btn{display:inline-flex;align-items:center;gap:8px;border:1px solid var(--line);background:var(--panel);
  color:var(--ink);border-radius:999px;padding:9px 16px;font:600 14px/1 inherit;cursor:pointer;
  transition:.18s ease}
.btn:hover{border-color:var(--violet);color:var(--violet);transform:translateY(-1px)}
.btn.primary{background:var(--violet);border-color:var(--violet);color:#fff;box-shadow:0 10px 26px rgba(109,40,217,.32)}
.btn.primary:hover{background:var(--violet-2);color:#fff}
.prog{position:fixed;top:0;right:0;height:3px;background:linear-gradient(90deg,var(--violet),var(--fuchsia));
  width:0;z-index:70;transition:width .2s linear}

/* ── hero ── */
.hero{padding:150px 0 78px;text-align:center}
.kicker{display:inline-flex;gap:9px;align-items:center;border:1px solid var(--line);border-radius:999px;
  padding:7px 15px;color:var(--ink-2);font-size:13.5px;background:var(--panel)}
.kicker b{color:var(--violet)}
.hero h1{font-size:clamp(34px,5.4vw,64px);margin:22px auto 16px;max-width:16ch;line-height:1.22}
.hero h1 em{font-style:normal;background:linear-gradient(120deg,var(--violet),var(--fuchsia));
  -webkit-background-clip:text;background-clip:text;color:transparent}
.hero p{max-width:60ch;margin:0 auto;color:var(--ink-2);font-size:18.5px}
.hero .biz{margin-top:26px;font-size:14.5px;color:var(--ink-3)}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:46px auto 0;max-width:960px}
.stat{background:var(--panel);border:1px solid var(--line-2);border-radius:18px;padding:20px 16px;text-align:center;
  box-shadow:var(--shadow)}
.stat .n{display:block;font-size:32px;font-weight:800;color:var(--violet);letter-spacing:-.02em;
  font-variant-numeric:tabular-nums}
.stat .l{font-size:13.5px;color:var(--ink-2)}
.scroll-cue{margin-top:44px;color:var(--ink-3);font-size:13px;animation:bob 2.4s ease-in-out infinite}
@keyframes bob{50%{transform:translateY(7px)}}

/* ── acts ── */
.act{margin:74px 0 22px;display:flex;align-items:flex-end;gap:18px;padding-bottom:16px;
  border-bottom:1px solid var(--line-2)}
.act .no{font-size:56px;font-weight:800;line-height:.9;color:transparent;
  -webkit-text-stroke:1.5px var(--violet);opacity:.9}
.act h2{font-size:27px}
.act .mood{color:var(--ink-2);font-size:15.5px;margin-top:3px}
.scene{margin:56px 0;display:grid;grid-template-columns:1.55fr .95fr;gap:34px;align-items:start}
.scene.rev{grid-template-columns:.95fr 1.55fr}
.scene.rev .shot{order:2}
.scene.rev .side{order:1}
.frame{margin:0;border-radius:var(--radius);overflow:hidden;background:var(--panel);
  border:1px solid var(--line);box-shadow:var(--shadow);cursor:zoom-in;transition:.28s ease}
.frame:hover{transform:translateY(-4px);box-shadow:var(--shadow-lg)}
.chrome{display:flex;align-items:center;gap:10px;padding:11px 15px;background:var(--bg-2);
  border-bottom:1px solid var(--line-2)}
.chrome i{width:10px;height:10px;border-radius:50%;background:var(--line);display:block}
.chrome i:first-child{background:#f0a9a3}.chrome i:nth-child(2){background:#f0d08a}.chrome i:nth-child(3){background:#9fd8b6}
.chrome .url{flex:1;font-size:12.5px;color:var(--ink-3);background:var(--bg);border:1px solid var(--line-2);
  border-radius:8px;padding:4px 11px;font-family:ui-monospace,monospace;direction:ltr;text-align:left}
.frame img{display:block;width:100%}
.cap{padding:13px 18px;font-size:14px;color:var(--ink-2);border-top:1px solid var(--line-2);background:var(--bg-2)}
.side .no2{font:700 13px/1 inherit;color:var(--violet);letter-spacing:.12em}
.side h3{font-size:23px;margin:9px 0 10px}
.side p{margin:0 0 16px;color:var(--ink-2);font-size:16.5px}
.auto{background:var(--panel);border:1px solid var(--line-2);border-radius:16px;padding:15px 16px;box-shadow:var(--shadow)}
.auto h4{font-size:13px;color:var(--ink-3);letter-spacing:.08em;margin-bottom:10px;font-weight:700}
.auto ul{list-style:none;margin:0;padding:0;display:grid;gap:9px}
.auto li{display:flex;gap:9px;align-items:flex-start;font-size:14.8px;color:var(--ink)}
.auto li::before{content:"";flex:0 0 auto;width:17px;height:17px;margin-top:5px;border-radius:50%;
  background:conic-gradient(var(--emerald) 0 var(--p,100%),var(--line) 0)}
.auto li small{display:block;color:var(--ink-3);font-size:12.5px}
.chips{display:flex;flex-wrap:wrap;gap:7px;margin-top:14px}
.chip{font-size:12.5px;border:1px solid var(--line);background:var(--bg-2);color:var(--ink-2);
  border-radius:999px;padding:5px 11px}
.chip.hot{border-color:var(--violet);color:var(--violet);background:var(--violet-soft)}
.quote{margin-top:16px;border-right:3px solid var(--violet);padding:4px 14px;color:var(--ink-2);
  font-size:15px;background:var(--violet-soft);border-radius:0 12px 12px 0}
.mini{display:grid;grid-template-columns:repeat(3,1fr);gap:9px;margin-top:16px}
.mini div{background:var(--bg-2);border:1px solid var(--line-2);border-radius:12px;padding:10px;text-align:center}
.mini b{display:block;font-size:19px;color:var(--ink);font-variant-numeric:tabular-nums}
.mini span{font-size:11.5px;color:var(--ink-3)}

/* ── compare ── */
.compare{position:relative;border-radius:var(--radius);overflow:hidden;border:1px solid var(--line);
  box-shadow:var(--shadow);user-select:none;margin:14px 0}
.compare img{display:block;width:100%}
.compare .after{position:absolute;inset:0;clip-path:inset(0 0 0 var(--cut,50%))}
.compare .grip::before{content:"";position:absolute;top:0;bottom:0;left:50%;width:2px;background:var(--violet);
  transform:translateX(-50%)}
.compare .tag{position:absolute;top:12px;font:700 12px/1 inherit;color:#fff;background:rgba(23,19,38,.72);
  padding:7px 12px;border-radius:999px;z-index:3}
.compare .tag.a{right:12px;background:var(--violet)}.compare .tag.b{left:12px}
.compare .grip{position:absolute;top:0;bottom:0;left:50%;width:34px;transform:translateX(50%);display:grid;
  place-items:center;cursor:ew-resize;z-index:4}
.compare .grip span{width:34px;height:34px;border-radius:50%;background:var(--violet);color:#fff;display:grid;
  place-items:center;font-size:15px;box-shadow:0 8px 22px rgba(109,40,217,.5)}

/* ── band of numbers ── */
.band{margin:70px 0;padding:34px;border-radius:var(--radius);color:#fff;
  background:linear-gradient(120deg,#4c1d95,#6d28d9 46%,#a21caf);box-shadow:var(--shadow-lg)}
.band h3{font-size:24px;margin-bottom:6px}
.band p{margin:0 0 24px;opacity:.86;font-size:15.5px}
.band .grid{display:grid;grid-template-columns:repeat(4,1fr);gap:20px}
.band .grid b{display:block;font-size:36px;font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.band .grid span{font-size:13.5px;opacity:.86}

/* ── ticker dock ── */
.dock{position:fixed;bottom:20px;left:20px;z-index:65;width:326px;background:color-mix(in srgb,var(--panel) 92%,transparent);
  backdrop-filter:blur(14px);border:1px solid var(--line);border-radius:18px;box-shadow:var(--shadow-lg);
  padding:13px 15px;font-size:13px;transition:.3s ease}
.dock.min{transform:translateY(calc(100% - 46px))}
.dock header{display:flex;align-items:center;gap:9px;font-weight:700;font-size:13.5px;margin-bottom:10px}
.dock .live{width:8px;height:8px;border-radius:50%;background:var(--emerald);box-shadow:0 0 0 0 rgba(4,120,87,.5);
  animation:pulse 1.9s infinite}
@keyframes pulse{70%{box-shadow:0 0 0 10px transparent}100%{box-shadow:0 0 0 0 transparent}}
.dock .cnt{margin-inline-start:auto;color:var(--violet);font-variant-numeric:tabular-nums}
.dock .rows{display:grid;gap:7px;height:150px;overflow:hidden;position:relative}
.dock .row{display:flex;gap:9px;align-items:baseline;animation:rise .5s ease}
.dock .row time{color:var(--ink-3);font-size:11.5px;font-variant-numeric:tabular-nums;flex:0 0 46px}
.dock .row s{text-decoration:none;color:var(--ink);font-size:12.8px}
.dock .row i{width:6px;height:6px;border-radius:50%;background:var(--violet);flex:0 0 auto;align-self:center}
@keyframes rise{from{opacity:0;transform:translateY(9px)}}
.dock .toggle{position:absolute;top:11px;left:12px;border:none;background:transparent;color:var(--ink-3);
  cursor:pointer;font-size:15px}

/* ── finale ── */
.finale{text-align:center;padding:80px 0 40px}
.finale h2{font-size:clamp(28px,4vw,44px);margin-bottom:16px}
.finale p{max-width:62ch;margin:0 auto;color:var(--ink-2)}
.foot{padding:34px 0 90px;color:var(--ink-3);font-size:13px;text-align:center}
.reveal{opacity:0;transform:translateY(26px);transition:.8s cubic-bezier(.2,.7,.2,1)}
.reveal.in{opacity:1;transform:none}

/* ── lightbox ── */
.lb{position:fixed;inset:0;z-index:90;background:rgba(11,9,18,.86);display:none;place-items:center;padding:34px}
.lb.on{display:grid}
.lb img{max-width:100%;max-height:100%;border-radius:14px;box-shadow:0 40px 120px rgba(0,0,0,.6)}
.lb .x{position:absolute;top:22px;left:26px;color:#fff;font-size:26px;cursor:pointer;background:none;border:none}

@media (max-width:1024px){
  .scene,.scene.rev{grid-template-columns:1fr}
  .scene.rev .shot{order:1}.scene.rev .side{order:2}
  .stats,.band .grid{grid-template-columns:repeat(2,1fr)}
  .dock{display:none}
}
@media print{.bar,.dock,.prog{display:none}.frame{break-inside:avoid}}
"""

JS = r"""
const FA='۰۱۲۳۴۵۶۷۸۹';
const fa=n=>String(n).replace(/\d/g,d=>FA[d]);
const bar=document.querySelector('.prog');
const add=()=>{const h=document.documentElement;bar.style.width=(h.scrollTop/(h.scrollHeight-h.clientHeight)*100)+'%'};
addEventListener('scroll',add,{passive:true});add();

/* reveal on scroll */
const io=new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target)}}),{threshold:.14});
document.querySelectorAll('.reveal').forEach(el=>io.observe(el));

/* count-up numbers */
const cu=new IntersectionObserver(es=>es.forEach(e=>{
  if(!e.isIntersecting)return;cu.unobserve(e.target);
  const el=e.target,to=+el.dataset.count,dur=1100,t0=performance.now();
  const step=t=>{const p=Math.min(1,(t-t0)/dur),v=Math.round(to*(1-Math.pow(1-p,3)));
    el.textContent=(el.dataset.pre||'')+fa(v)+(el.dataset.suf||'');if(p<1)requestAnimationFrame(step)};
  requestAnimationFrame(step);
}),{threshold:.5});
document.querySelectorAll('[data-count]').forEach(el=>cu.observe(el));

/* dark mode */
const root=document.documentElement;
if(localStorage.getItem('journey-mode'))root.dataset.mode=localStorage.getItem('journey-mode');
else if(matchMedia('(prefers-color-scheme:dark)').matches)root.dataset.mode='dark';
document.querySelector('#mode').onclick=()=>{
  root.dataset.mode=root.dataset.mode==='dark'?'light':'dark';
  localStorage.setItem('journey-mode',root.dataset.mode)};

/* lightbox */
const lb=document.querySelector('.lb');
document.querySelectorAll('.frame img,.compare img').forEach(im=>im.closest('.frame')?.addEventListener('click',()=>{
  lb.querySelector('img').src=im.src;lb.classList.add('on')}));
lb.addEventListener('click',()=>lb.classList.remove('on'));
addEventListener('keydown',e=>{if(e.key==='Escape')lb.classList.remove('on')});

/* before/after compare */
document.querySelectorAll('.compare').forEach(cp=>{
  const after=cp.querySelector('.after'),grip=cp.querySelector('.grip');
  const set=x=>{const r=cp.getBoundingClientRect();let f=(x-r.left)/r.width;f=Math.max(.04,Math.min(.96,f));
    cp.style.setProperty('--cut',(f*100)+'%');grip.style.left=(f*100)+'%';grip.style.transform='translateX(-50%)'};
  let drag=false;
  cp.addEventListener('pointerdown',e=>{drag=true;cp.setPointerCapture(e.pointerId);set(e.clientX)});
  cp.addEventListener('pointermove',e=>{if(drag)set(e.clientX)});
  cp.addEventListener('pointerup',()=>drag=false);
  set(cp.getBoundingClientRect().left+cp.clientWidth/2);
});

/* agent ticker — the system keeps working while you read */
const rowsEl=document.querySelector('.rows'),cntEl=document.querySelector('.cnt');
const EVENTS=__EVENTS__;
let ei=0,total=__TOTAL__;
function push(){
  const ev=EVENTS[ei%EVENTS.length];ei++;
  const r=document.createElement('div');r.className='row';
  r.innerHTML=`<time>${fa(ev.t)}</time><i></i><s>${ev.txt}</s>`;
  rowsEl.prepend(r);
  while(rowsEl.children.length>7)rowsEl.lastChild.remove();
  if(ei%EVENTS.length===0){/* keep counting on loop */}
  total++;cntEl.textContent=fa(total)+' کار';
}
if(rowsEl){for(let i=0;i<6;i++)push();setInterval(push,2600);}
document.querySelector('.dock .toggle').onclick=()=>document.querySelector('.dock').classList.toggle('min');

/* autoplay walkthrough */
const scenes=[...document.querySelectorAll('.scene')];
let playing=false,timer=null,idx=0;
const pb=document.querySelector('#play');
function stop(){playing=false;clearTimeout(timer);pb.querySelector('span').textContent='پخش خودکار سفر';
  pb.classList.remove('primary')}
function step(){
  if(!playing)return;
  const s=scenes[idx%scenes.length];
  s.scrollIntoView({behavior:'smooth',block:'center'});
  idx++;timer=setTimeout(step,+ (s.dataset.dwell||4200));
}
pb.onclick=()=>{
  if(playing){stop();return}
  playing=true;pb.classList.add('primary');pb.querySelector('span').textContent='توقف';
  idx=0;step();
};
addEventListener('keydown',e=>{
  if(e.key==='p'||e.key==='P'){pb.click()}
  if(e.key==='ArrowDown'){scrollBy({top:innerHeight*.8,behavior:'smooth'})}
  if(e.key==='ArrowUp'){scrollBy({top:-innerHeight*.8,behavior:'smooth'})}
});
"""

SHELL = """<!doctype html>
<html lang="fa" dir="rtl" data-mode="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>سفر نیلوفر — از ۳۱ پیام بی‌پاسخ تا فروش خودکار | بیدار</title>
<meta name="description" content="دموی محصول بیدار در قالب روایت یک کسب‌وکار واقعی: از هرج‌ومرج پیام‌های واتساپ تا فروش سازمان‌یافته.">
<style>__CSS__</style>
</head>
<body>
<div class="prog"></div>
<div class="bar">
  <div class="logo"><span class="dot"></span>بیدار<span style="color:var(--ink-3);font-weight:600">·سفر محصول</span></div>
  <div class="crumb">گل‌وگیاه نیلوفر — ۴۰ روز با یک سیستم عاملِ فروش</div>
  <div class="sp"></div>
  <button class="btn" id="mode">🌗 <span>حالت</span></button>
  <button class="btn" id="play">▶ <span>پخش خودکار سفر</span></button>
</div>

<header class="wrap hero">
  <span class="kicker">دموی زندهٔ پنل — تمام تصاویر از <b>محیط واقعی سیستم</b> گرفته شده‌اند</span>
  <h1>از <em>۳۱ پیام بی‌پاسخ</em> تا فروشی که خودش جلو می‌رود</h1>
  <p>«گل‌وگیاه نیلوفر» یک فروشگاه کوچک گل و گیاه در تهران است: سه نفر، صد‌ها گفتگوی پراکنده در واتساپ،
     لیست قیمت روی اکسل و سه پاسخ متفاوت به یک سوال. این روایت، چهل روز زندگی آن‌ها با بیدار است —
     نه به‌عنوان یک نرم‌افزار که داده واردش می‌کنند، به‌عنوان سیستمی که کارها را <b>خودش</b> انجام می‌دهد.</p>
  <div class="biz">صحنه‌ها به ترتیب واقعی اجرا و ضبط شده‌اند · نسخه دسکتاپ · دسامبر ۱۴۰۵</div>
  <div class="stats">__HERO_STATS__</div>
  <div class="scroll-cue">▼ اسکرول کنید، یا <b>P</b> را بزنید تا خودش پخش شود</div>
</header>

<main class="wrap">
__BODY__
</main>

<section class="wrap finale reveal">
  <h2>سیستم خاموش نشد؛ فقط سنگین‌تر شد</h2>
  <p>هیچ‌کدام از این کارها با دست انجام نشد: بازیابی دانش از اکسل و سایت، پاسخ در دقیقه، ساخت تسک،
     گرم‌کردن دوبارهٔ سرنخ‌های سرد، همگام‌سازی قیمت‌ها و گزارشِ هر تصمیم. تیم نیلوفر فقط جایی که لازم بود
     وارد شد — و فروش، همان‌جایی که باید، رشد کرد.</p>
</section>

<footer class="foot wrap">
  ساخته‌شده در بیدار · همه صحنه‌ها از پنل واقعی و با داده دموی «گل‌وگیاه نیلوفر» ضبط شده‌اند · برای اندازه کامل روی هر تصویر کلیک کنید
</footer>

<div class="dock" id="dock">
  <header><span class="live"></span>سیستم، همین حالا<span class="cnt">۰ کار</span></header>
  <button class="toggle" title="جمع کردن">−</button>
  <div class="rows"></div>
</div>

<div class="lb"><button class="x">×</button><img alt="نمای کامل"></div>
<script>__JS__</script>
</body>
</html>
"""


def fa(n) -> str:
    digits = "۰۱۲۳۴۵۶۷۸۹"
    return "".join(digits[int(d)] if d.isdigit() else d for d in str(n))


def scene_html(sc: dict) -> str:
    img = embed(sc["shot"])
    if not img:
        return f"<!-- missing shot {sc['shot']} -->"
    auto = "".join(
        f"<li>{a['t']}<small>{a.get('d','')}</small></li>" for a in sc.get("auto", [])
    )
    chips = "".join(
        f"<span class='chip{' hot' if c.startswith('!') else ''}'>{c.lstrip('!')}</span>"
        for c in sc.get("chips", [])
    )
    mini = "".join(
        f"<div><b>{m['n']}</b><span>{m['l']}</span></div>" for m in sc.get("mini", [])
    )
    quote = f"<div class='quote'>{sc['quote']}</div>" if sc.get("quote") else ""
    rev = " rev" if sc.get("flip") else ""
    title = f"<div class='cap'>{sc['cap']}</div>" if sc.get("cap") else ""
    return f"""
<section class="scene{rev} reveal" data-dwell="{sc.get('dwell', 4200)}">
  <div class="shot">
    <figure class="frame">
      <div class="chrome"><i></i><i></i><i></i><span class="url">{sc.get('url','bidar-app.ir')}</span></div>
      <img src="{img}" alt="{sc.get('alt','')}" loading="lazy">
      {title}
    </figure>
  </div>
  <aside class="side">
    <div class="no2">صحنه {fa(sc['no'])}</div>
    <h3>{sc['title']}</h3>
    <p>{sc['body']}</p>
    {f"<div class='auto'><h4>کاری که سیستم خودش کرد</h4><ul>{auto}</ul></div>" if auto else ""}
    {f"<div class='chips'>{chips}</div>" if chips else ""}
    {f"<div class='mini'>{mini}</div>" if mini else ""}
    {quote}
  </aside>
</section>"""


def compare_html(cmp: dict) -> str:
    a, b = embed(cmp["before"]), embed(cmp["after"])
    if not a or not b:
        return ""
    return f"""
<section class="reveal" style="margin:64px 0">
  <h3 style="font-size:23px;margin-bottom:8px">{cmp['title']}</h3>
  <p style="color:var(--ink-2);margin:0 0 14px">{cmp['body']}</p>
  <div class="compare">
    <img src="{b}" alt="بعد">
    <div class="after"><img src="{a}" alt="قبل"></div>
    <span class="tag b">{cmp.get('after_label','بعد')}</span>
    <span class="tag a">{cmp.get('before_label','قبل')}</span>
    <div class="grip"><span>⇄</span></div>
  </div>
</section>"""


def band_html(band: dict) -> str:
    cells = "".join(
        f"<div><b>{c['n']}</b><span>{c['l']}</span></div>" for c in band["items"]
    )
    return f"""
<section class="band reveal">
  <h3>{band['title']}</h3><p>{band['body']}</p>
  <div class="grid">{cells}</div>
</section>"""


def build() -> str:
    story = json.loads((ROOT / "chapters.json").read_text(encoding="utf-8"))
    ticker = json.loads((ROOT / "ticker.json").read_text(encoding="utf-8"))
    body, no = [], 0
    for act in story["acts"]:
        body.append(
            f"""<section class="act reveal"><div class="no">{fa(act['no'])}</div>
            <div><h2>{act['title']}</h2><div class="mood">{act['mood']}</div></div></section>"""
        )
        for item in act["items"]:
            if "shot" in item:
                no += 1
                item["no"] = no
                body.append(scene_html(item))
            elif "before" in item:
                body.append(compare_html(item))
            elif "items" in item:
                body.append(band_html(item))
            if item.get("band"):
                body.append(band_html(item["band"]))
    hero = "".join(
        f"<div class='stat'><span class='n' data-count='{s['raw']}' "
        f"data-pre='{s.get('pre','')}' data-suf='{s.get('suf','')}'>{'0'}</span>"
        f"<span class='l'>{s['label']}</span></div>"
        for s in story["hero_stats"]
    )
    js = JS.replace("__EVENTS__", json.dumps(ticker["events"], ensure_ascii=False)).replace(
        "__TOTAL__", str(ticker["total"])
    )
    html = (
        SHELL.replace("__CSS__", font_css() + CSS)
        .replace("__JS__", js)
        .replace("__BODY__", "\n".join(body))
        .replace("__HERO_STATS__", hero)
    )
    DEST.write_text(html, encoding="utf-8")
    kb = DEST.stat().st_size / 1024 / 1024
    print(f"wrote {DEST} — {no} scenes, {kb:.1f} MB")


if __name__ == "__main__":
    build()

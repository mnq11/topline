import asyncio, json, sys, time
from playwright.async_api import async_playwright
import os
B=os.environ.get('UX_BASE','http://127.0.0.1:8099')
OUT=os.environ.get('UX_OUT','/tmp/ux'); os.makedirs(OUT,exist_ok=True)
CHROME=os.environ.get('UX_CHROME','/usr/bin/google-chrome')
LANG=sys.argv[1]
ROLES=[('admin','admin@topline.test','Admin123!'),('dist1','dist1@topline.test','Dist123!'),('cust1','cust1@topline.test','Cust123!'),('wh1','wh1@topline.test','Wh123!'),('acc1','acc1@topline.test','Acc123!'),('drv1','drv1@topline.test','Drv123!')]
VPS=[('mobile',390,800),('tablet',768,1024),('desktop',1280,900)]
CHECK=r"""
() => {
  const out={}; const vis=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none'};
  const de=document.documentElement;
  out.overflow=de.scrollWidth>de.clientWidth+2;
  out.overflowBy=de.scrollWidth-de.clientWidth;
  out.lang=de.lang; out.dir=de.dir; out.title=document.title;
  const view=document.querySelector('#view'); const vt=view?view.innerText:'';
  out.empty=!vt.trim();
  out.rawKey=(vt.match(/\b(nav|err|cf|wa|int|crm|pos|sup|hr|pr|dash|common|ord|cat|inv|stmt|rs|login|user|role|acct|wh|q|fleet|mnt|pur|prod)\.[a-zA-Z_]{3,}\b/g)||[]).slice(0,3);
  out.brokenImgs=[...document.images].filter(i=>i.complete&&i.naturalWidth===0&&vis(i)).map(i=>i.getAttribute('src')).slice(0,3);
  const name=e=>(e.getAttribute('aria-label')||e.getAttribute('title')||e.innerText||e.textContent||'').trim()||(e.querySelector('img[alt]')?.alt||'');
  out.noNameBtn=[...document.querySelectorAll('button,a[href],[role=button]')].filter(e=>vis(e)&&!name(e)).map(e=>e.outerHTML.slice(0,90)).slice(0,4);
  const labelled=e=>{ if(e.getAttribute('aria-label')||e.getAttribute('aria-labelledby')||e.getAttribute('title')) return true; if(e.closest('label')) return true; if(e.id&&document.querySelector('label[for="'+CSS.escape(e.id)+'"]')) return true; return false};
  out.noLabelInput=[...document.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]),select,textarea')].filter(e=>vis(e)&&!labelled(e)).map(e=>(e.tagName+'['+(e.type||'')+'] ph='+(e.placeholder||'')).slice(0,60)).slice(0,4);
  out.noLabelCheck=[...document.querySelectorAll('input[type=checkbox],input[type=radio]')].filter(e=>vis(e)&&!labelled(e)).length;
  out.small=[...document.querySelectorAll('button,a[href],input:not([type=hidden]),select,textarea,[role=button]')].filter(e=>vis(e)).filter(e=>{const r=e.getBoundingClientRect();return r.height<32||r.width<32}).filter(e=>!(e.tagName==='A'&&getComputedStyle(e).display==='inline')).length;
  out.tiny=[...document.querySelectorAll('button,a[href],input:not([type=hidden]),select,[role=button]')].filter(e=>vis(e)).filter(e=>{const r=e.getBoundingClientRect();return (r.height<24||r.width<24)}).filter(e=>!(e.tagName==='A'&&getComputedStyle(e).display==='inline')).length;
  out.h1=document.querySelectorAll('h1').length;
  out.imgNoAlt=[...document.images].filter(i=>vis(i)&&!i.hasAttribute('alt')).length;
  out.clippedText=[...document.querySelectorAll('#view *')].filter(e=>vis(e)&&e.children.length===0&&e.scrollWidth>e.clientWidth+2&&['hidden','clip'].includes(getComputedStyle(e).overflowX)&&getComputedStyle(e).textOverflow!=='ellipsis').length;
  out.textLen=vt.length;
  out.badText=(document.body.innerText.match(/\b(null|undefined|NaN|\[object Object\]|Invalid Date)\b/g)||[]).slice(0,3);
  return out;
}
"""
async def run():
    res=[]; errs=[]
    async with async_playwright() as p:
        br=await p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None,args=['--no-sandbox'])
        for vname,w,h in VPS:
            for role,em,pw in ROLES:
                ctx=await br.new_context(viewport={'width':w,'height':h}); pg=await ctx.new_page()
                cur={'page':'login'}
                pg.on('pageerror',lambda e:errs.append((role,vname,cur['page'],'JS',str(e)[:150])))
                pg.on('console',lambda m:errs.append((role,vname,cur['page'],'console',m.text[:150])) if m.type=='error' and 'google' not in m.text and 'status of 40' not in m.text and 'status of 409' not in m.text else None)
                pg.on('response',lambda r:errs.append((role,vname,cur['page'],'HTTP',r.status,r.url[:100])) if r.status>=500 and 'google' not in r.url else None)
                pg.on('requestfailed',lambda r:errs.append((role,vname,cur['page'],'reqfailed',r.url[:100])) if 'google' not in r.url else None)
                await pg.add_init_script("localStorage.setItem('topline.lang','%s')"%LANG)
                await pg.goto(B+'/app'); await pg.fill('input[type=email]',em); await pg.fill('input[type=password]',pw); await pg.click('button[type=submit]'); await pg.wait_for_selector('#nav',state='attached'); await pg.wait_for_timeout(500)
                hrefs=await pg.evaluate("[...document.querySelectorAll('#nav a, #tabbar a')].map(a=>a.getAttribute('href'))")
                for hr in hrefs:
                    cur['page']=hr; t=time.time()
                    await pg.goto(B+'/app'+hr); 
                    try: await pg.wait_for_selector('#view',timeout=5000)
                    except Exception: pass
                    await pg.wait_for_timeout(450); dt=time.time()-t
                    r=await pg.evaluate(CHECK); r.update(role=role,vp=vname,page=hr,lang=LANG,secs=round(dt,2)); res.append(r)
                    if hr.endswith('dashboard') or hr.endswith('catalog'):
                        await pg.screenshot(path=f'{OUT}/{LANG}_{role}_{vname}_{hr.split("/")[-1]}.png')
                await ctx.close()
        await br.close()
    json.dump({'res':res,'errs':errs},open(f'{OUT}/matrix_{LANG}.json','w'))
    print('done',len(res),'pages',len(errs),'errs')
asyncio.run(run())

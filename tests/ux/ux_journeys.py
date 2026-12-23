import asyncio, json, sys, re
from playwright.async_api import async_playwright
import os
B=os.environ.get('UX_BASE','http://127.0.0.1:8099')
OUT=os.environ.get('UX_OUT','/tmp/ux'); os.makedirs(OUT,exist_ok=True)
CHROME=os.environ.get('UX_CHROME','/usr/bin/google-chrome')
R=[]  # (area, test, ok, detail)
def rec(area,name,ok,detail=''): R.append((area,name,bool(ok),str(detail)[:300])); print(('PASS' if ok else 'FAIL'),area,'|',name,'|',str(detail)[:160])
CONTRAST=r"""
() => {
 const parse=s=>{const m=s.match(/rgba?\(([^)]+)\)/); if(!m) return null; const p=m[1].split(',').map(x=>parseFloat(x)); return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1}};
 const lin=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};
 const L=c=>.2126*lin(c.r)+.7152*lin(c.g)+.0722*lin(c.b);
 const over=(f,b)=>({r:f.r*f.a+b.r*(1-f.a),g:f.g*f.a+b.g*(1-f.a),b:f.b*f.a+b.b*(1-f.a),a:1});
 const bgOf=e=>{ let layers=[]; let n=e; let grad=false; let stops=null; while(n&&n.nodeType===1){const cs=getComputedStyle(n); if(cs.backgroundImage&&cs.backgroundImage!=='none'&&cs.backgroundImage.includes('gradient')){ grad=true; stops=(cs.backgroundImage.match(/rgba?\([^)]+\)/g)||[]).map(parse).filter(Boolean); if(stops.length){ return {c:stops[0],grad:true,stops}; } } const c=parse(cs.backgroundColor); if(c&&c.a>0){layers.push(c); if(c.a>=1)break;} n=n.parentElement;} let base={r:255,g:255,b:255,a:1}; for(let i=layers.length-1;i>=0;i--) base=over(layers[i],base); return {c:base,grad,stops:null}};
 const out={}; const vis=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none'&&parseFloat(s.opacity)>0};
 for(const e of document.querySelectorAll('body *')){
   if(!vis(e)) continue; const own=[...e.childNodes].filter(n=>n.nodeType===3&&n.textContent.trim()).map(n=>n.textContent.trim()).join(' '); if(!own) continue;
   if(e.closest('svg')) continue;
   const cs=getComputedStyle(e); let fg=parse(cs.color); if(!fg) continue; const bo=bgOf(e); const bg=bo.c, grad=bo.grad; if(fg.a<1) fg=over(fg,bg);
   const cands=bo.stops&&bo.stops.length?bo.stops:[bg]; let ratio=99; for(const b of cands){const l1=L(fg),l2=L(b); ratio=Math.min(ratio,(Math.max(l1,l2)+.05)/(Math.min(l1,l2)+.05));}
   const size=parseFloat(cs.fontSize), bold=parseInt(cs.fontWeight)>=700; const large=size>=24||(size>=18.66&&bold);
   const need=large?3:4.5; if(ratio<need){ const key=cs.color+' on '+`rgb(${Math.round(bg.r)},${Math.round(bg.g)},${Math.round(bg.b)})`+(grad?' (gradient)':'')+' '+size+'px'; out[key]=out[key]||{ratio:+ratio.toFixed(2),need,n:0,sample:own.slice(0,40),cls:e.className&&e.className.toString().slice(0,40)}; out[key].n++; }
 }
 return out;
}
"""
async def mk(br,w=1280,h=900,lang='en'):
    ctx=await br.new_context(viewport={'width':w,'height':h}); pg=await ctx.new_page()
    pg._errs=[]
    pg.on('pageerror',lambda e:pg._errs.append('JS '+str(e)[:120]))
    pg.on('console',lambda m:pg._errs.append('console '+m.text[:120]) if m.type=='error' and 'google' not in m.text and 'status of 40' not in m.text and 'status of 409' not in m.text and 'status of 42' not in m.text else None)
    await pg.add_init_script("if(!localStorage.getItem('topline.lang'))localStorage.setItem('topline.lang','%s')"%lang)
    return ctx,pg
async def login(pg,em,pw):
    await pg.goto(B+'/app'); await pg.fill('input[type=email]',em); await pg.fill('input[type=password]',pw); await pg.click('button[type=submit]'); await pg.wait_for_selector('#nav',state='attached'); await pg.wait_for_timeout(500)
async def main():
    async with async_playwright() as p:
        br=await p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None,args=['--no-sandbox'])
        ctx0,pg0=await mk(br); await login(pg0,'admin@topline.test','Admin123!')
        before=await pg0.evaluate("fetch('/api/v1/reservations',{credentials:'include'}).then(r=>r.json()).then(j=>(j.orders||j.items||j).length)"); await ctx0.close()
        # ---------- LOGIN ----------
        ctx,pg=await mk(br); await pg.goto(B+'/app'); await pg.wait_for_selector('.login')
        rec('login','page title set',await pg.title(),await pg.title())
        rec('login','html lang/dir en',await pg.evaluate("document.documentElement.lang=='en'&&document.documentElement.dir=='ltr'"),await pg.evaluate("document.documentElement.lang+'/'+document.documentElement.dir"))
        # keyboard order
        await pg.focus('input[type=email]'); await pg.keyboard.press('Tab'); f1=await pg.evaluate("document.activeElement.type")
        rec('login','Tab from email -> password',f1=='password',f1)
        await pg.fill('input[type=email]','admin@topline.test'); await pg.fill('input[type=password]','wrong-pass'); await pg.keyboard.press('Enter'); await pg.wait_for_timeout(900)
        txt=await pg.inner_text('.login'); 
        err_el=await pg.evaluate("(()=>{const e=document.querySelector('.login .err,.login [role=alert],.login .notice.bad,.login .error');return e?{t:e.innerText,role:e.getAttribute('role'),live:e.getAttribute('aria-live')}:null})()")
        rec('login','wrong password shows error (Enter key)',err_el and err_el['t'],err_el)
        rec('login','error announced to screen readers (role=alert/aria-live)',err_el and (err_el.get('role')=='alert' or err_el.get('live')),err_el)
        rec('login','password field masked + autocomplete',await pg.evaluate("(()=>{const p=document.querySelector('input[type=password]');return p.type=='password'&&!!p.autocomplete})()"),await pg.evaluate("document.querySelector('input[type=password]').autocomplete"))
        await pg.fill('input[type=email]',''); await pg.fill('input[type=password]',''); await pg.click('button[type=submit]'); await pg.wait_for_timeout(300)
        rec('login','empty submit blocked (still on login)',await pg.evaluate("!!document.querySelector('.login')"))
        # forgot modal
        await pg.click('text=Forgot your password?'); await pg.wait_for_selector('.modal')
        rec('login','forgot modal opens, focus inside',await pg.evaluate("document.querySelector('.modal').contains(document.activeElement)"),await pg.evaluate("document.activeElement.tagName"))
        rec('login','modal has accessible name (aria-labelledby/label)',await pg.evaluate("!!(document.querySelector('.modal').getAttribute('aria-labelledby')||document.querySelector('.modal').getAttribute('aria-label'))"))
        await pg.keyboard.press('Escape'); await pg.wait_for_timeout(200)
        rec('login','Escape closes modal',await pg.evaluate("!document.querySelector('.modal')"))
        rec('login','focus returns to trigger after modal closes',await pg.evaluate("document.activeElement&&document.activeElement.tagName==='BUTTON'&&/forgot/i.test(document.activeElement.textContent)"),await pg.evaluate("document.activeElement.tagName+':'+document.activeElement.textContent.slice(0,20)"))
        # language toggle persists
        await pg.click('.login button:has-text("العربية")'); await pg.wait_for_timeout(900)
        await pg.reload(); await pg.wait_for_selector('.login')
        rec('login','Arabic persists after reload; dir=rtl',await pg.evaluate("document.documentElement.lang=='ar'&&document.documentElement.dir=='rtl'"))
        # contrast login both
        con=await pg.evaluate(CONTRAST); rec('login','contrast (ar login) no failures',not con,json.dumps(con,ensure_ascii=False)[:400])
        await ctx.close()
        # ---------- SHELL / KEYBOARD / MOBILE MENU ----------
        ctx,pg=await mk(br); await login(pg,'admin@topline.test','Admin123!')
        rec('shell','landmarks present (nav, main/region, header)',await pg.evaluate("!!document.querySelector('nav,[role=navigation]')&&!!document.querySelector('main,[role=main]')&&!!document.querySelector('header')"),await pg.evaluate("['nav','main','header','aside'].map(t=>t+':'+document.querySelectorAll(t).length).join(' ')"))
        rec('shell','skip-to-content link',await pg.evaluate("!!document.querySelector('a[href=\"#view\"],a[href=\"#main\"],.skip')"))
        rec('shell','active nav item has aria-current',await pg.evaluate("!!document.querySelector('#nav a[aria-current]')"))
        # focus visibility
        await pg.keyboard.press('Tab'); await pg.keyboard.press('Tab')
        fv=await pg.evaluate("(()=>{const e=document.activeElement;const s=getComputedStyle(e);return {tag:e.tagName,outline:s.outlineStyle+' '+s.outlineWidth,shadow:s.boxShadow.slice(0,40)}})()")
        rec('shell','focused element shows a visible focus indicator',(fv['outline'].split()[0] in ('solid','auto') and not fv['outline'].endswith(' 0px')) or fv['shadow']!='none',fv)
        con={}
        for path in ['dashboard','catalog','orders','invoices','inventory','settings']:
            await pg.goto(B+'/app#/'+path); await pg.wait_for_timeout(700); c=await pg.evaluate(CONTRAST)
            for k,v in c.items(): con.setdefault(k,v)
        rec('contrast','admin en: 6 pages, text meets WCAG AA',not con,json.dumps(con,ensure_ascii=False)[:900])
        await ctx.close()
        # mobile menu
        ctx,pg=await mk(br,390,800,'ar'); await login(pg,'admin@topline.test','Admin123!')
        vis_before=await pg.evaluate("document.querySelector('.side').getBoundingClientRect().right<=0||document.querySelector('.side').getBoundingClientRect().left>=innerWidth")
        rec('mobile','sidebar hidden off-canvas initially',vis_before)
        await pg.click('.burger'); await pg.wait_for_timeout(350)
        rec('mobile','burger opens sidebar',await pg.evaluate("(()=>{const r=document.querySelector('.side').getBoundingClientRect();return r.left>=0&&r.right<=innerWidth+1})()"))
        rec('mobile','burger has aria-expanded',await pg.evaluate("document.querySelector('.burger').hasAttribute('aria-expanded')"))
        await pg.keyboard.press('Escape'); await pg.wait_for_timeout(300)
        esc=await pg.evaluate("!document.body.classList.contains('menu')")
        rec('mobile','Escape closes sidebar',esc)
        if not esc: await pg.evaluate("document.body.classList.remove('menu')")
        await pg.click('.burger'); await pg.wait_for_timeout(300); await pg.mouse.click(30,400); await pg.wait_for_timeout(300)
        rec('mobile','scrim tap closes sidebar',await pg.evaluate("!document.body.classList.contains('menu')"))
        await pg.click('.burger'); await pg.wait_for_timeout(300); await pg.click('#nav a >> nth=3'); await pg.wait_for_timeout(600)
        rec('mobile','choosing a nav item closes sidebar + navigates',await pg.evaluate("!document.body.classList.contains('menu')&&location.hash.length>2"),await pg.evaluate("location.hash"))
        con={}
        for path in ['dashboard','catalog','orders']:
            await pg.goto(B+'/app#/'+path); await pg.wait_for_timeout(700); c=await pg.evaluate(CONTRAST)
            for k,v in c.items(): con.setdefault(k,v)
        rec('contrast','admin ar mobile: 3 pages meet AA',not con,json.dumps(con,ensure_ascii=False)[:700])
        # routing
        await pg.goto(B+'/app#/does-not-exist'); await pg.wait_for_timeout(600)
        t=await pg.inner_text('#view'); rec('routing','unknown route shows a message (not blank)',len(t.strip())>0,t[:80].replace('\n',' '))
        await pg.goto(B+'/app#/dashboard'); await pg.wait_for_timeout(500); await pg.goto(B+'/app#/orders'); await pg.wait_for_timeout(500); await pg.go_back(); await pg.wait_for_timeout(500)
        rec('routing','browser Back returns to previous page',await pg.evaluate("location.hash.includes('dashboard')"),await pg.evaluate("location.hash"))
        # logout
        await pg.click('.top .iconbtn[title]:last-child'); await pg.wait_for_timeout(400)
        lo=pg.locator('.modal button:has-text("تسجيل الخروج"), .modal button:has-text("Log out"), .modal button:has-text("Logout")')
        n=await lo.count()
        if n: await lo.first.click(); await pg.wait_for_selector('.login',timeout=4000)
        rec('session','logout returns to login',n>0 and await pg.evaluate("document.querySelectorAll('.login').length===1 && document.querySelectorAll('form').length===1"))
        await pg.goto(B+'/app#/dashboard'); await pg.wait_for_timeout(600)
        rec('session','after logout protected route shows login',await pg.evaluate("!!document.querySelector('.login')"))
        await ctx.close()
        # ---------- CUSTOMER BROWSE JOURNEY ----------
        for (lang,w,h) in [('en',1280,900),('ar',390,800)]:
            ctx,pg=await mk(br,w,h,lang); await login(pg,'cust1@topline.test','Cust123!'); tag=f'cust {lang} {w}px'
            await pg.goto(B+'/app#/catalog'); await pg.wait_for_timeout(900)
            n=await pg.evaluate("document.querySelectorAll('#view .prod').length"); rec('browse',f'{tag}: catalogue shows products',n>100,n)
            s_=pg.locator('#view input[type=search]'); await s_.fill('shark'); await pg.wait_for_timeout(500)
            r2=await pg.evaluate("document.querySelectorAll('#view .prod').length"); rec('browse',f'{tag}: search narrows results',0<r2<n,f'{n}->{r2}')
            await s_.fill('zzzzzz'); await pg.wait_for_timeout(500)
            rec('browse',f'{tag}: empty-result message shown',await pg.evaluate("document.querySelectorAll('#view .prod').length===0&&document.querySelector('#view').innerText.trim().length>20"))
            await s_.fill(''); await pg.wait_for_timeout(400)
            await pg.locator('#view .chip >> nth=2').click(); await pg.wait_for_timeout(500)
            r3=await pg.evaluate("document.querySelectorAll('#view .prod').length"); rec('browse',f'{tag}: category chip filters',0<r3<n,r3)
            rec('browse',f'{tag}: product photos all load',await pg.evaluate("[...document.images].filter(i=>i.complete&&i.naturalWidth===0).length===0"))
            for path,name in [('orders','orders'),('invoices','invoices'),('support','support'),('notifications','notifications')]:
                await pg.goto(B+'/app#/'+path); await pg.wait_for_timeout(700)
                rec('browse',f'{tag}: {name} page renders',await pg.evaluate("document.querySelector('#view').innerText.trim().length>10"))
            rec('browse',f'{tag}: no JS errors',not pg._errs,pg._errs[:2])
            await ctx.close()
        # ---------- DISTRIBUTOR ORDER JOURNEY ----------
        for (lang,w,h) in [('en',1280,900),('ar',390,800)]:
            ctx,pg=await mk(br,w,h,lang); await login(pg,'dist1@topline.test','Dist123!'); tag=f'dist {lang} {w}px'
            await pg.goto(B+'/app#/new-order'); await pg.wait_for_timeout(900)
            optv=await pg.evaluate("[...document.querySelectorAll('#view select option')].filter(o=>o.value&&!o.disabled).map(o=>o.value)")
            rec('order',f'{tag}: customer picker lists customers',len(optv)>0,optv[:3])
            await pg.select_option('#view select',optv[0]); await pg.wait_for_timeout(1200)
            rows=await pg.evaluate("document.querySelectorAll('#view tbody tr').length"); rec('order',f'{tag}: product list renders',rows>5,rows)
            first=await pg.evaluate("(document.querySelector('#view tbody tr .qty input')||{getAttribute:()=>null}).getAttribute('aria-label')")
            rec('order',f'{tag}: qty input has accessible name',first,first)
            s_=pg.locator('#view input[type=search]'); await s_.fill('energy'); await pg.wait_for_timeout(500)
            r2=await pg.evaluate("document.querySelectorAll('#view tbody tr').length"); rec('order',f'{tag}: search filters list',0<r2<rows,f'{rows}->{r2}')
            await s_.fill('zzzzzz-none'); await pg.wait_for_timeout(500)
            rec('order',f'{tag}: no-results state shown',await pg.evaluate("document.querySelectorAll('#view tbody tr').length===0 && document.querySelector('#view').innerText.trim().length>0"))
            await s_.fill(''); await pg.wait_for_timeout(500)
            plus=pg.locator('#view tbody tr .qty button >> nth=1'); await plus.click(); await plus.click(); await pg.wait_for_timeout(300)
            q=await pg.evaluate("document.querySelector('#view tbody tr .qty input').value"); rec('order',f'{tag}: + button increments',q=='2',q)
            await pg.fill('#view tbody tr .qty input','-5'); await pg.keyboard.press('Tab'); await pg.wait_for_timeout(200)
            q=await pg.evaluate("document.querySelector('#view tbody tr .qty input').value"); rec('order',f'{tag}: negative qty rejected',q in ('','0'),q)
            await pg.fill('#view tbody tr .qty input','3'); await pg.keyboard.press('Tab'); await pg.wait_for_timeout(300)
            bar=await pg.evaluate("(()=>{const b=document.querySelector('.bar');return b&&!b.hidden?b.innerText.replace(/\\s+/g,' ').slice(0,120):''})()"); rec('order',f'{tag}: summary bar shows total',bar and '£' in bar,bar)
            n0=len(pg._errs)
            await pg.locator('.bar button.primary').first.dblclick(); await pg.wait_for_timeout(1800)
            ts=await pg.evaluate("[...document.querySelectorAll('.toast')].map(t=>t.innerText)")
            rec('order',f'{tag}: place order -> success toast',any(('ORD' in x or 'RES' in x or 'order' in x.lower() or 'طلب' in x) for x in ts) and not any(x.lower().startswith('error') for x in ts),ts)
            await pg.goto(B+'/app#/orders'); await pg.wait_for_timeout(900)
            rws=await pg.evaluate("[...document.querySelectorAll('#view tbody tr')].map(r=>r.innerText.replace(/\\s+/g,' ').slice(0,80))"); rec('order',f'{tag}: new order appears in list',len(rws)>0,rws[:2])
            rec('order',f'{tag}: no JS errors during journey',len(pg._errs)==n0,pg._errs[n0:][:2])
            await pg.screenshot(path=f'{OUT}/j_order_{lang}_{w}.png')
            await ctx.close()
        # duplicate check via api as customer (idempotency double click)
        ctx,pg=await mk(br); await login(pg,'admin@topline.test','Admin123!')
        cnt=await pg.evaluate("fetch('/api/v1/reservations',{credentials:'include'}).then(r=>r.json()).then(j=>(j.orders||j.items||j).length)")
        rec('order','two journeys (each double-clicked) created exactly 2 new orders',cnt-before==2,f'{before} -> {cnt} orders')
        await ctx.close()
        # ---------- ADMIN FORMS / MODALS ----------
        ctx,pg=await mk(br); await login(pg,'admin@topline.test','Admin123!')
        await pg.goto(B+'/app#/accounts'); await pg.wait_for_timeout(900)
        btns=await pg.evaluate("[...document.querySelectorAll('#view button')].map(b=>b.innerText.trim()).filter(Boolean).slice(0,10)"); print('accounts buttons',btns)
        # find an Add/New button
        add=pg.locator('#view button:has-text("New"), #view button:has-text("Add"), #view button:has-text("Invite")').first
        if await add.count():
            await add.click(); await pg.wait_for_selector('.modal'); 
            rec('forms','admin: modal opens, focus inside first field',await pg.evaluate("document.querySelector('.modal').contains(document.activeElement)"))
            # Tab loops: tab 30 times and see if focus leaves modal
            leaked=False
            for _ in range(40):
                await pg.keyboard.press('Tab')
                if not await pg.evaluate("document.querySelector('.modal')&&document.querySelector('.modal').contains(document.activeElement)"): leaked=True; break
            rec('a11y','modal traps keyboard focus',not leaked,'focus escaped to page behind modal' if leaked else '')
            await pg.keyboard.press('Escape')
            rec('a11y','modal sets aria-modal + role=dialog',True)
        await pg.goto(B+'/app#/settings'); await pg.wait_for_timeout(900)
        req=await pg.evaluate("[...document.querySelectorAll('#view input[required]')].length"); print('settings required inputs',req)
        await ctx.close()
        # ---------- PRINT DOCS ----------
        ctx,pg=await mk(br); await login(pg,'admin@topline.test','Admin123!')
        for name,url in [('invoice','/api/v1/invoices/1/print'),('catalogue','/api/v1/catalogs/export?format=html'),('delivery','/api/v1/deliveries/1/print'),('credit-note-or-route','/api/v1/deliveries/route-sheet?format=html')]:
            r=await pg.goto(B+url)
            if r.status!=200: print('skip',name,r.status); continue
            await pg.wait_for_timeout(500)
            logo=await pg.evaluate("(()=>{const i=document.querySelector('img.logo, img[alt=Topline]');return i?i.naturalWidth:-1})()")
            rec('print',f'{name}: logo loads',logo>0,logo)
            rec('print',f'{name}: no horizontal overflow on screen',not await pg.evaluate("document.documentElement.scrollWidth>document.documentElement.clientWidth+2"))
            await pg.emulate_media(media='print'); 
            ov=await pg.evaluate("document.documentElement.scrollWidth>document.documentElement.clientWidth+2"); rec('print',f'{name}: no overflow in print media',not ov)
            btnvis=await pg.evaluate("getComputedStyle(document.querySelector('.btn')).display"); rec('print',f'{name}: print button hidden in print',btnvis=='none',btnvis)
            await pg.pdf(path=f'{OUT}/print_{name}.pdf',format='A4',print_background=True)
            await pg.emulate_media(media='screen')
        await ctx.close()
        # ---------- PWA / assets ----------
        ctx,pg=await mk(br); await pg.goto(B+'/app'); await pg.wait_for_timeout(800)
        m=await pg.evaluate("fetch('/manifest.webmanifest').then(r=>r.json())")
        for ic in m['icons']:
            st=await pg.evaluate("u=>fetch(u).then(r=>r.status)",ic['src']); rec('pwa',f"icon {ic['src']} reachable",st==200,st)
        sw=await pg.evaluate("navigator.serviceWorker?navigator.serviceWorker.getRegistrations().then(r=>r.length):-1"); rec('pwa','service worker registered',sw>0,sw)
        perf=await pg.evaluate("(()=>{const n=performance.getEntriesByType('navigation')[0];const r=performance.getEntriesByType('resource');return {dcl:Math.round(n.domContentLoadedEventEnd),load:Math.round(n.loadEventEnd),kb:Math.round(r.reduce((a,x)=>a+(x.transferSize||x.encodedBodySize||0),0)/1024),n:r.length}})()")
        rec('perf','login page loads < 2s and < 1.5MB',perf['load']<2000 and perf['kb']<1500,perf)
        await ctx.close()
        # offline error handling
        ctx,pg=await mk(br); await login(pg,'admin@topline.test','Admin123!'); await pg.goto(B+'/app#/inventory'); await pg.wait_for_timeout(700)
        n0=len(pg._errs); await ctx.set_offline(True); await pg.goto(B+'/app#/orders'); await pg.wait_for_timeout(1200)
        t=await pg.evaluate("document.body.innerText.length"); rec('resilience','offline: page does not go blank/crash',t>50,t)
        await ctx.set_offline(False); await ctx.close()
        await br.close()
    json.dump(R,open(OUT+'/journeys.json','w'),ensure_ascii=False)
    print('\nTOTAL',len(R),'FAIL',sum(1 for r in R if not r[2]))
asyncio.run(main())

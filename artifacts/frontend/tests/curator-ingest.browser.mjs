// UI integration fixtures are browser-local; production and preview APIs are
// unchanged. Backend semantics are tested separately against isolated mocks.
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { browser } from "./browser-cdp.mjs";

const b = await browser();
await b.send("Page.enable");
await b.send("Runtime.enable");
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
 const originalFetch = window.fetch.bind(window);
 window.__curatorTest = { folders:0, pause:0, resume:0, retry:0, stale:false, fail:false, paused:false };
 window.confirm = () => true;
 const now = () => new Date().toISOString();
 window.fetch = async (url, options={}) => {
  const u = new URL(typeof url === 'string' ? url : url.url, location.origin);
  const s=window.__curatorTest;
  const respond=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}});
  if(u.pathname==='/api/curator/catalog/overview') {
   if(s.fail) return respond({detail:'Catalog temporarily unavailable'},503);
   return respond({observed_at:now(),runner_state:s.stale?'stale':s.paused?'paused':'waiting',
    heartbeat_fresh:!s.stale,heartbeat_at:now(),paused:s.paused,error:null,max_inflight:2,
    counts:{complete:10748,eligible:135648,excluded:131962,failed:4,queued:2,retry:613,review:322052},
    media_counts:{ready:10762},task_counts:{pending:2,running:2},
    scope:{configured:false,total:null,description:"API cannot verify the runner's audited scope. Intake scope is unchanged."},
    tasks:[{job_id:'task1',asset_id:'source1',media_id:'asset-001',filename:'HD-MNTG2606',job_type:'transcribe',status:'running',progress:42,started_at:now(),error:null}],
    runs:[{id:'run1',started_at:now(),finished_at:now(),dry_run:false,stats:{admitted:1,errors:0},error:null}]});
  }
  if(u.pathname.endsWith('/runner/pause')) {s.pause++;s.paused=true;return respond({note:'New admissions paused; existing tasks continue.'});}
  if(u.pathname.endsWith('/runner/resume')) {s.resume++;s.paused=false;return respond({note:'Pause cleared; a stopped service is not started.'});}
  if(u.pathname.endsWith('/retry')) {s.retry++;return respond({note:'Reset for next bounded run',status:'retry'});}
  if(u.pathname==='/api/curator/catalog/assets') return respond({items:s.retry?[]:[{asset_id:'failed1',asset_type:'Media',status:'failed',attempts:3,metadata_snapshot:{Name:'Missing proxy episode'},error:'Source proxy is unavailable',updated_at:now()}],next:null});
  if(u.pathname==='/api/curator/folders') {
   s.folders++;
   const items=[];
   for(let i=0;i<92;i++){const p='root'+String(i).padStart(2,'0');items.push({path:p,name:p,parent:null,selected:i===0,clip_count:3});items.push({path:p+'/child',name:'Child',parent:p,selected:false,clip_count:1});}
   return respond({items,truncated:false});
  }
  return originalFetch(url,options);
 };
` });
const shot = async name => {
  const data = await b.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  await writeFile(`/tmp/curator-${name}.png`, Buffer.from(data.data, "base64"));
};

try {
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
  await b.open("/login");
  await b.evaluate(`fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'obtv'})})`);
  await b.open("/curator");
  await b.wait(`!!document.querySelector('[data-testid=status-runner]')`);
  assert.equal(await b.evaluate("window.__curatorTest.folders"), 0, "folders not fetched on overview");
  assert.match(await b.evaluate("document.body.innerText"), /HD-MNTG2606/);
  assert.doesNotMatch(await b.evaluate("document.querySelector('[data-testid=text-scope]').innerText"), /No ingest scope configured/);
  await shot("desktop");

  await b.click("[data-testid=button-pause-runner]");
  await b.wait(`!!document.querySelector('[data-testid=button-resume-runner]')`);
  assert.equal(await b.evaluate("window.__curatorTest.pause"), 1);
  await b.click("[data-testid=button-resume-runner]");
  await b.wait(`!!document.querySelector('[data-testid=button-pause-runner]')`);
  assert.equal(await b.evaluate("window.__curatorTest.resume"), 1);
  console.log("PASS real mutation wiring, confirmation, cache refresh, pause/resume state");

  await b.evaluate("window.__curatorTest.stale=true");
  await b.click("[data-testid=button-refresh-overview]");
  await b.wait(`document.querySelector('[data-testid=text-runner-state]').innerText==='Heartbeat stale'`);
  console.log("PASS stale heartbeat is never displayed as running");

  await b.click("[data-testid=tab-review]");
  await b.wait(`!!document.querySelector('[data-testid=button-retry-failed1]')`);
  await b.click("[data-testid=button-retry-failed1]");
  await b.wait("window.__curatorTest.retry===1");
  await b.wait(`!document.querySelector('[data-testid=button-retry-failed1]')`);
  console.log("PASS per-item retry and review query invalidation");

  await b.click("[data-testid=tab-folders]");
  await b.wait("window.__curatorTest.folders===1");
  await b.wait(`document.querySelectorAll('[data-testid^=row-folder-]').length===40`);
  await b.click("[data-testid=button-folder-next]");
  await b.wait(`document.querySelectorAll('[data-testid^=row-folder-]')[0].getAttribute('data-testid')==='row-folder-root40'`);
  await b.click("[data-testid=button-folder-prev]");
  await b.wait(`!!document.querySelector('[data-testid=row-folder-root00]')`);
  await b.click("[aria-label='Open folder root00']");
  await b.wait(`document.querySelectorAll('[data-testid^=row-folder-]').length===1`);
  assert.match(await b.evaluate("document.body.innerText"), /Selected|watch-folder/);
  console.log("PASS bounded folder pages and one-level navigation");

  await b.click("[data-testid=tab-advanced]");
  assert.equal(await b.evaluate(`[...document.querySelectorAll('button')].some(x=>x.innerText==='Queue bounded batch')`), false);
  assert.match(await b.evaluate("document.body.innerText"), /Preview next batch/);
  console.log("PASS manual scope bypass hidden while managed intake owns admission");

  await b.click("[data-testid=tab-overview]");
  await b.evaluate("window.__curatorTest.stale=false;document.documentElement.classList.remove('dark')");
  await b.click("[data-testid=button-refresh-overview]");
  await b.wait(`document.querySelector('[data-testid=text-runner-state]').innerText==='waiting'`);
  await shot("light");
  await b.send("Emulation.setDeviceMetricsOverride", { width: 402, height: 874, deviceScaleFactor: 1, mobile: true });
  await shot("mobile");
  assert.ok(await b.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), "mobile has no page-wide horizontal overflow");
  await b.evaluate("window.__curatorTest.fail=true");
  await b.click("[data-testid=button-refresh-overview]");
  await b.wait(`document.body.innerText.includes('Could not load ingest overview')`);
  console.log("PASS mobile width and explicit unavailable-data error state");
} finally {
  await b.close();
}

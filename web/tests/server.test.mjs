import test from 'node:test';
import assert from 'node:assert/strict';
import {build} from 'esbuild';

const bundle = await build({entryPoints:['src/server.mjs'],bundle:true,format:'esm',platform:'browser',write:false,plugins:[{
  name:'test-assets', setup(builder){
    builder.onResolve({filter:/^virtual:assets$/},args=>({path:args.path,namespace:'test'}));
    builder.onLoad({filter:/.*/,namespace:'test'},()=>({contents:'export const html="<html lang=es></html>",css="",app="",logic="",sourceArchive="";',loader:'js'}));
  },
}]});
const {createWorker} = await import('data:text/javascript;base64,'+Buffer.from(bundle.outputFiles[0].text).toString('base64'));
function fixture(){
  const calls=[];
  const worker=createWorker({library:{load:async (...args)=>{calls.push(args);return {sources:[],articles:[],fetched_at:'2026-11-30T12:00:00Z'};}}});
  return {calls, call:(pathname,options)=>worker.fetch(new Request('https://noticias.example'+pathname,options),{},{}), worker};
}
test('Spanish page and configuration do not require Telegram or expose tokens',async()=>{
  const {call,calls}=fixture();
  const page=await call('/');assert.equal(page.status,200);assert.match(await page.text(),/lang=es/);
  const info=await (await call('/api/info')).json();assert.equal(info.mode,'live-rss');assert.equal(info.sources.length,4);
  assert.equal(info.defaults.timezone,'Europe/Paris');assert.equal('csrf_token' in info,false);
  const health=await (await call('/api/health')).json();assert.equal(health.telegram,false);assert.equal(calls.length,0);
});
test('the RSS request sends only selected sources to the library',async()=>{
  const {call,calls}=fixture();
  const response=await call('/api/feeds',{method:'POST',headers:{'Content-Type':'application/json','Origin':'https://noticias.example'},body:JSON.stringify({sources:['xataka'],refresh:true})});
  assert.equal(response.status,200);assert.deepEqual(calls,[[['xataka'],{force:true}]]);
});
test('cross-origin, invalid content and user preferences never reach the RSS library',async()=>{
  const {call,calls}=fixture();
  const request=(body,headers={})=>call('/api/feeds',{method:'POST',headers:{'Content-Type':'application/json',...headers},body});
  assert.equal((await request('{}',{'Origin':'https://elsewhere.example'})).status,403);
  assert.equal((await request('{}',{'Sec-Fetch-Site':'cross-site'})).status,403);
  assert.equal((await request('{}',{'Content-Type':'text/plain'})).status,415);
  for(const body of ['[]','null','{',JSON.stringify({sources:['xataka'],keywords:'private interest'}),JSON.stringify({sources:['xataka'],refresh:'true'})]){
    assert.equal((await request(body)).status,400);
  }
  assert.equal((await request(JSON.stringify({sources:['xataka'],padding:'x'.repeat(9000)}))).status,413);
  assert.equal(calls.length,0);
});
test('workspace paths and unsupported methods are not exposed',async()=>{
  const {call}=fixture();
  for(const path of ['/config/.env','/src/server.mjs','/.git/config','/anything'])assert.equal((await call(path)).status,404);
  assert.equal((await call('/api/feeds',{method:'DELETE'})).status,405);
});

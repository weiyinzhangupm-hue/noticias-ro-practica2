import {build} from 'esbuild';
import {readFile, mkdir, writeFile} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import path from 'node:path';

const root = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
await mkdir(path.join(root,'dist/server'), {recursive:true});
await mkdir(path.join(root,'artifacts'), {recursive:true});
const bundledLogic = await build({entryPoints:[path.join(root,'src/rules.mjs')], bundle:true, format:'esm', platform:'browser', target:'es2022', write:false, minify:true, legalComments:'inline'});
const archivePath = path.join(root,'artifacts/source-code.tar.gz');
const archive = spawnSync('tar', ['-czf', archivePath, '--exclude=__pycache__', '--exclude=*.pyc', '-C', root, 'src','public','worker','scripts','tests','reference','package.json','pnpm-lock.yaml','pnpm-workspace.yaml','README.md','GUIA_WEB.txt','LICENSE','wrangler.jsonc','.gitignore'], {encoding:'utf8'});
if (archive.status !== 0) throw new Error('No se pudo empaquetar el código fuente: '+archive.stderr);
const assets = {
  html:await readFile(path.join(root,'public/index.html'),'utf8'),
  css:await readFile(path.join(root,'public/app.css'),'utf8'),
  app:await readFile(path.join(root,'public/app.js'),'utf8'),
  logic:bundledLogic.outputFiles[0].text,
  sourceArchive:(await readFile(archivePath)).toString('base64'),
};
await build({entryPoints:[path.join(root,'worker/index.js')],outfile:path.join(root,'dist/server/index.js'),bundle:true,format:'esm',platform:'browser',target:'es2022',minify:true,legalComments:'inline',plugins:[{
  name:'embedded-assets',
  setup(builder){
    builder.onResolve({filter:/^virtual:assets$/},args=>({path:args.path,namespace:'assets'}));
    builder.onLoad({filter:/.*/,namespace:'assets'},()=>({contents:Object.entries(assets).map(([name,value])=>`export const ${name}=${JSON.stringify(value)};`).join('\n'),loader:'js'}));
  },
}]});
await writeFile(path.join(root,'artifacts/build-info.json'),JSON.stringify({built_at:new Date().toISOString(),source_archive:'source-code.tar.gz'},null,2));
console.log('Built dist/server/index.js with embedded assets and downloadable source.');

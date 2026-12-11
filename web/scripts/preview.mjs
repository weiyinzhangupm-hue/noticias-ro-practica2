import http from 'node:http';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
const {default:worker} = await import(pathToFileURL(path.resolve('dist/server/index.js')));
const port = Number(process.env.NEWS_PREVIEW_PORT || 8788);
const server = http.createServer(async (req,res) => {
  try {
    const body = []; let bytes = 0;
    for await (const chunk of req) {
      bytes += chunk.length;
      if (bytes > 8192) { res.writeHead(413);res.end('Solicitud demasiado grande.');return; }
      body.push(chunk);
    }
    const request = new Request(`http://127.0.0.1:${port}${req.url}`,{
      method:req.method, headers:req.headers,
      body:['GET','HEAD'].includes(req.method)?undefined:Buffer.concat(body),
    });
    const response = await worker.fetch(request,{}, {waitUntil: promise => promise.catch(console.error)});
    res.writeHead(response.status,Object.fromEntries(response.headers));
    res.end(Buffer.from(await response.arrayBuffer()));
  } catch(error) { console.error(error);res.writeHead(500);res.end('Error de vista previa.'); }
});
server.listen(port,'127.0.0.1',()=>console.log(`Local: http://127.0.0.1:${port}`));

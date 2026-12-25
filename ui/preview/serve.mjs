// Standalone UI review. Serve the production components with a local-only store.
// No Vite development server, filesystem routes, API proxy or machine connection.
import {createServer} from 'node:http';
import {fileURLToPath} from 'node:url';
import {build} from 'vite';

const staticBuild=process.argv[2]==='--build';
const outDir=fileURLToPath(new URL('../../.local/profile-preview/',import.meta.url));
const port=Number(process.argv[2]||4192);
const bundle=await build({
  configFile:false,root:fileURLToPath(new URL('.',import.meta.url)),publicDir:false,
  esbuild:{jsx:'automatic',jsxImportSource:'preact'},
  build:{write:staticBuild,sourcemap:false,outDir,emptyOutDir:false},
});
if(staticBuild)process.exit(0);
const assets=new Map(bundle.output.map(item=>['/'+item.fileName,item.code??item.source]));
const server=createServer((req,res)=>{
  const path=req.url.split('?')[0];
  const file=path==='/'?'/index.html':path;
  if(req.method!=='GET'&&req.method!=='HEAD'||!assets.has(file))return res.writeHead(404).end();
  res.writeHead(200,{
    'Content-Type':file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':'text/html;charset=utf-8',
    'Content-Security-Policy':"default-src 'self'; connect-src 'none'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    'X-Content-Type-Options':'nosniff','Cache-Control':'no-store',
  });
  res.end(assets.get(file));
});
server.listen(port,'127.0.0.1',()=>console.log('Preview on loopback port '+port));

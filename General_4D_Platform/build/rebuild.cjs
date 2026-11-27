const path=require('node:path'), esbuild=require('esbuild');
const web=path.join(__dirname,'..','web');
esbuild.build({entryPoints:[path.join(web,'portal_entry.js')], bundle:true,minify:true,target:'es2020',legalComments:'inline',nodePaths:[path.join(__dirname,'node_modules')],outfile:path.join(web,'portal.js')}).catch(()=>{process.exitCode=1;});

import {createHash} from 'node:crypto';
import {defineConfig} from 'vite';

export default defineConfig({
  plugins: [{
    name: 'panel-release',
    transformIndexHtml: {
      order: 'post',
      handler(html, {bundle}) {
        if (!bundle) return html;
        const release = createHash('sha256')
          .update(bundle['app.js'].code)
          .update(bundle['style.css'].source)
          .digest('hex').slice(0, 16);
        return {
          html: html.replace(/((?:src|href)="\/(?:app\.js|style\.css))"/g, `$1?v=${release}"`),
          tags: [{tag:'meta', attrs:{name:'panel-release',content:release}, injectTo:'head'}],
        };
      },
    },
  }],
  esbuild: {jsx: 'automatic', jsxImportSource: 'preact'},
  server: {host: '127.0.0.1', proxy: {'/api': 'http://127.0.0.1:8766', '/camera': 'http://127.0.0.1:8766'}},
  build: {outDir: '../web', emptyOutDir: false, sourcemap: false,
    rollupOptions: {output: {entryFileNames: 'app.js',
      assetFileNames: asset => asset.names?.some(name => name.endsWith('.css')) ? 'style.css' : '[name][extname]'}}},
});

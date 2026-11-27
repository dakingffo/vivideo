import {readFile} from 'node:fs/promises';
import {build, context} from 'esbuild';

const license = await readFile(new URL('node_modules/react/LICENSE', import.meta.url), 'utf8');
const options = {
  entryPoints: ['src/main.jsx'],
  outfile: '../python/vivideo/p01_frontend/static/ui.js',
  bundle: true,
  minify: true,
  jsx: 'automatic',
  format: 'iife',
  define: {'process.env.NODE_ENV': '"production"'},
  legalComments: 'eof',
  footer: {js: '/*!\n' + license.trim() + '\n*/'},
};

if (process.argv.includes('--watch')) {
  const compiler = await context(options);
  await compiler.watch();
} else {
  await build(options);
}

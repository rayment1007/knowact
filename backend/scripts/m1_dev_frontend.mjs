// Isolated frontend process: unchanged product UI, forced local API routing.
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const frontend = path.join(root, 'frontend');
// Tailwind resolves its configuration and content globs from the working directory.
process.chdir(frontend);
// A production VITE_API_BASE_URL must never bypass the local proxy, and
// unrelated .env values must not be exposed through import.meta.env.
for (const name of Object.keys(process.env)) {
  if (name.startsWith('VITE_')) delete process.env[name];
}
process.env.VITE_API_BASE_URL = '/api';
const { createServer } = await import(pathToFileURL(path.join(frontend, 'node_modules/vite/dist/node/index.js')).href);
const server = await createServer({
  root: frontend,
  configFile: path.join(frontend, 'vite.config.ts'),
  envDir: false,
  define: { 'import.meta.env.VITE_API_BASE_URL': JSON.stringify('/api') },
  server: { host: '127.0.0.1', port: 5175, strictPort: true,
    proxy: { '/api': { target: 'http://127.0.0.1:8015', changeOrigin: true } } },
});
if (process.argv.includes('--check')) {
  if (server.config.envDir !== false || server.config.env.VITE_API_BASE_URL !== '/api'
      || server.config.server.proxy['/api'].target !== 'http://127.0.0.1:8015'
      || Object.keys(server.config.env).some(name => name.startsWith('VITE_') && name !== 'VITE_API_BASE_URL')) {
    await server.close();
    throw new Error('Frontend isolation check failed.');
  }
  console.log(JSON.stringify({ api: '/api', proxy: 'http://127.0.0.1:8015', envFiles: false, passed: true }));
  await server.close();
} else {
  await server.listen();
  server.printUrls();
}

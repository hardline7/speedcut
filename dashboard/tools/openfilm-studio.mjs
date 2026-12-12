import { createInterface } from 'node:readline';
import { randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { pathToFileURL } from 'node:url';
import { join } from 'node:path';

const distribution = process.argv[2];
const { startStudio } = await import(pathToFileURL(join(distribution, 'studio/server/server.mjs')));
const studio = await startStudio({
  port: 0, key: randomBytes(32).toString('hex'),
  openBrowser: () => {}, openPath: () => {}, stays: true,
});
const relay = createServer((request, response) => {
  const url = new URL(request.url, studio.origin);
  if (request.headers['x-studio-key'] !== studio.key ||
      !/^\/api\/(?:events|projects\/[\w-]+\/events)$/.test(url.pathname)) {
    response.writeHead(404).end();
    return;
  }
  url.protocol = 'ws:';
  const socket = new WebSocket(url, { headers: { 'x-studio-key': studio.key } });
  let heartbeat;
  socket.addEventListener('open', () => {
    response.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
    response.write(': connected\n\n');
    heartbeat = setInterval(() => response.write(': heartbeat\n\n'), 15000);
  });
  socket.addEventListener('message', ({ data }) => {
    const event = JSON.parse(data);
    if (event.type === 'project' && event.project && request.headers['x-speedcut-title']) {
      event.project.name = decodeURIComponent(request.headers['x-speedcut-title']);
    }
    response.write(`data: ${JSON.stringify(event)}\n\n`);
  });
  socket.addEventListener('close', () => response.end());
  socket.addEventListener('error', () => response.end());
  response.on('close', () => {
    clearInterval(heartbeat);
    socket.close();
  });
});
await new Promise(resolve => relay.listen(0, '127.0.0.1', resolve));
process.stdout.write(JSON.stringify({
  origin: studio.origin, pages: studio.pagesOrigin, plugins: studio.pluginOrigin,
  relay: `http://127.0.0.1:${relay.address().port}`, key: studio.key,
}) + '\n');

// Keep the private Studio tied to the dashboard. EOF also covers a dashboard crash.
const input = createInterface({ input: process.stdin });
input.once('close', () => void studio.close().finally(() => process.exit()));

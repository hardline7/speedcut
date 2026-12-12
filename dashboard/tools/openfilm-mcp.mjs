// Run OpenFilm's own MCP actions and Studio editing operations on the private work copy.
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [library, project, method] = process.argv.slice(2);
const moduleAt = path => pathToFileURL(join(library, path));
const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const payload = JSON.parse(input.join('') || '{}');
console.log = (...parts) => console.error(...parts);
process.chdir(project);

let value;
if (method === 'native') {
  const { answerMcp } = await import(moduleAt('src/mcp-server.mjs'));
  value = await answerMcp(payload, { cwd: project, run: 'openfilm', say: () => {} });
} else {
  const { editProjectFilm, readProjectFilm } = await import(moduleAt('plugins/film/server/film.mjs'));
  value = method === 'edit' ? await editProjectFilm(project, payload.base, payload.ops) : await readProjectFilm(project);
}
process.stdout.write(JSON.stringify(value));

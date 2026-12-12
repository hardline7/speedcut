// Extend the official bundle's Korean dictionaries. Keep UI logic and other locales intact.
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { parse } from 'acorn';

const modules = fileURLToPath(new URL('../node_modules/', import.meta.url));
const sourceDir = join(modules, 'openfilm/studio/ui/dist/assets');
const overridesDir = join(modules, '.speedcut-openfilm-ko');
const { common, cut } = JSON.parse(readFileSync(new URL('./openfilm-ko.json', import.meta.url), 'utf8'));
const weights = Object.fromEntries(Object.entries(common).filter(([key]) => key.startsWith('inspector.weights.')));
const targets = [
  { prefix: 'base-', key: 'nav.desktopGet', sentinel: '전체 기능 데스크톱 앱', words: common },
  { prefix: 'workbench-cut-', key: 'timeline.menuSplitHere', sentinel: '재생 헤드에서 분할', words: { ...weights, ...cut } },
];

function inject(source, { key, sentinel, words }) {
  const { body } = parse(source, { ecmaVersion: 'latest', sourceType: 'module' });
  const declarations = body.flatMap(node => node.declarations ?? node.declaration?.declarations ?? []);
  const variables = new Map(declarations.map(({ id, init }) => [id.name, init]));
  const resolve = node => node?.type === 'Identifier' ? variables.get(node.name) : node;
  const child = (node, name) => resolve(node)?.properties?.find(prop => (prop.key?.name ?? prop.key?.value) === name)?.value;
  const find = (node, path) => resolve(path.split('.').reduce(child, node));
  const dictionaries = [...variables.values()].filter(node => find(node, key)?.value === sentinel);
  if (dictionaries.length !== 1) throw new Error(`Expected one OpenFilm Korean table for ${key}.`);
  const root = dictionaries[0];
  const patches = [];
  const additions = new Map();
  for (const [dotted, text] of Object.entries(words)) {
    const parts = dotted.split('.');
    let object = root;
    while (parts.length > 1) {
      const nested = resolve(child(object, parts[0]));
      if (!nested) break;
      object = nested;
      parts.shift();
    }
    const value = parts.length === 1 && child(object, parts[0]);
    if (value) {
      patches.push([value.start, value.end, JSON.stringify(text)]);
      continue;
    }
    if (!additions.has(object)) additions.set(object, {});
    let group = additions.get(object);
    for (const name of parts.slice(0, -1)) group = group[name] ??= {};
    group[parts.at(-1)] = text;
  }
  for (const [object, payload] of additions) {
    if (object.type !== 'ObjectExpression') throw new Error('Expected a locale dictionary object.');
    const offset = object.end - 1;
    const comma = object.properties.length && !source.slice(object.properties.at(-1).end, offset).includes(',') ? ',' : '';
    patches.push([offset, offset, comma + JSON.stringify(payload).slice(1, -1)]);
  }
  for (const [from, to, text] of patches.sort((a, b) => b[0] - a[0])) {
    source = source.slice(0, from) + text + source.slice(to);
  }
  parse(source, { ecmaVersion: 'latest', sourceType: 'module' });
  return source;
}

mkdirSync(overridesDir, { recursive: true });
const files = readdirSync(sourceDir);
for (const target of targets) {
  const candidates = files.filter(name => name.startsWith(target.prefix) && name.endsWith('.js'));
  if (candidates.length !== 1) throw new Error(`OpenFilm ${target.prefix} bundle could not be located.`);
  const [name] = candidates;
  const localized = inject(readFileSync(join(sourceDir, name), 'utf8'), target);
  writeFileSync(join(overridesDir, name), localized);
}

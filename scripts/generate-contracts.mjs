import { readdir, readFile, writeFile } from 'node:fs/promises';
import { isDeepStrictEqual } from 'node:util';
import { compile } from 'json-schema-to-typescript';

const directory = new URL('../contracts/', import.meta.url);
const output = new URL('types.ts', directory);
const args = process.argv.slice(2);
if (args.length && (args.length !== 1 || args[0] !== '--check')) {
  throw new Error('Usage: node scripts/generate-contracts.mjs [--check]');
}

const definitions = new Map();
const roots = {};
for (const name of (await readdir(directory)).filter(name => name.endsWith('.schema.json')).sort()) {
  const schema = JSON.parse(await readFile(new URL(name, directory), 'utf8'));
  if (schema.$ref) roots[name.slice(0, -'.schema.json'.length)] = { $ref: schema.$ref };
  for (const [type, value] of Object.entries(schema.$defs)) {
    if (definitions.has(type) && !isDeepStrictEqual(definitions.get(type), value)) {
      throw new Error(`Conflicting schema definitions for ${type}`);
    }
    definitions.set(type, value);
  }
}

// Keep a single namespace for models shared by multiple generated schemas.
const generated = await compile({
  type: 'object',
  additionalProperties: false,
  properties: roots,
  required: Object.keys(roots),
  $defs: Object.fromEntries([...definitions.entries()].sort(([left], [right]) =>
    left < right ? -1 : left > right ? 1 : 0)),
}, 'VkfContracts', {
  bannerComment: '// Generated from the VKF JSON Schemas. Run npm run contracts:generate.',
  unreachableDefinitions: true,
  $refOptions: { resolve: { external: false } },
});

if (args[0] === '--check') {
  const existing = await readFile(output, 'utf8').catch(error => {
    if (error.code === 'ENOENT') return undefined;
    throw error;
  });
  if (existing !== generated) {
    console.error('Regenerate types with npm run contracts:generate');
    process.exitCode = 1;
  }
} else {
  await writeFile(output, generated);
}

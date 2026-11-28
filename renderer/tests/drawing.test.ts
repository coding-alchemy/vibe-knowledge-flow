import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { Film, WorkerRequest } from '../../contracts/types.js';
import { runWorker } from '../worker/main.js';

const film: Film = JSON.parse(readFileSync(new URL('../../tests/fixtures/refactor/silent-v2.json', import.meta.url), 'utf8'));
const [entity] = film.entities;
const owner = { ...entity, id: 'owner', drawingPath: 'draw/main.ts' };
const requestBase = { protocolVersion: 1, requestId: 'test', outputDir: '/tmp', resultPath: '/tmp/result.json' } as const;

function expand(source: string, dependencies: Record<string, string> = {}): Promise<unknown> {
  const request: WorkerRequest = { ...requestBase, operation: 'expand-drawings', payload: {
    entities: [owner],
    modules: {
      [owner.drawingPath]: { source, dependencies },
      'draw/data.json': { source: '{"width":55,"default":{"width":99}}', dependencies: {} },
    },
  } };
  return runWorker(request);
}

const child = "{ ...owner, id: 'owner-child', parentId: owner.id, geometry: { ...owner.geometry, width } }";
const draw = (imports: string) => `${imports}; export default owner => { const { width } = data; return [${child}]; }`;

describe('trusted drawing worker', () => {
  it.each(["import data from './data.json'", "import * as data from './data.json'",
    "const data = require('./data.json')"])('loads JSON with %s and stable child IDs', async imports => {
    const { drawingPath, ...expected } = owner;
    expect(await expand(draw(imports), { './data.json': 'draw/data.json' })).toMatchObject({
      ok: true, payload: { entities: [owner, {
        ...expected, id: 'owner-child', parentId: 'owner', geometry: { ...owner.geometry, width: 55 },
      }] },
    });
  });

  it.each([
    ['export default async () => []', 'DRAWING_EXECUTION'],
    ["export default () => import('./data.json')", 'DYNAMIC_DEPENDENCY'],
    ["export default () => require('node:fs')", 'DEPENDENCY_UNSUPPORTED'],
    ["export default () => require('.data.json')", 'DEPENDENCY_UNSUPPORTED'],
    ["export default () => require('.')", 'DEPENDENCY_UNSUPPORTED'],
    ["export default () => require('./missing.json')", 'DRAWING_EXECUTION'],
    ['export default () => { while (true) {} }', 'DRAWING_EXECUTION'],
    ["export default () => [{ id: 'child', type: 'image' }]", 'DRAWING_OUTPUT_INVALID'],
    ["export default () => [{ id: 'owner', parentId: 'owner', type: 'rect', space: '" + owner.space + "' }]", 'DUPLICATE_ID'],
  ])('reports a diagnostic for %s', async (source, code) => {
    expect(await expand(source)).toMatchObject({
      ok: false, diagnostics: [{ code, path: owner.drawingPath }],
    });
  });

  it('only analyzes static literals and does not evaluate code', async () => {
    expect(await runWorker({ ...requestBase, operation: 'analyze-drawing', payload: {
      path: owner.drawingPath, source: "throw new Error('no execution'); require('../data.json');",
    } })).toMatchObject({ ok: true, payload: { specifiers: ['../data.json'] } });
  });

  it.each([
    { protocolVersion: 2 },
    { operation: 'toString' },
    { payload: { entities: [], modules: {} } },
  ])('rejects invalid request overrides %j', async overrides => {
    await expect(runWorker({ ...requestBase, operation: 'analyze-drawing',
      payload: { path: owner.drawingPath, source: '' }, ...overrides,
    })).rejects.toThrow('Invalid worker request');
  });
});

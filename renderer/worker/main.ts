import { randomUUID } from 'node:crypto';
import { readFile, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { Ajv2020 } from 'ajv/dist/2020.js';
import type { AssetRef, ScenePacket, WorkerRequest, WorkerResult } from '../../contracts/types.js';
import workerSchema from '../../contracts/worker.schema.json' with { type: 'json' };
import resultSchema from '../../contracts/worker-result.schema.json' with { type: 'json' };
import sceneSchema from '../../contracts/scene-packet.schema.json' with { type: 'json' };
import { renderFrames } from './frames.js';
import { inspectLayout } from './layout.js';
import { analyzeDrawing, DrawingError, executeDrawings } from './drawing.js';

const ajv = new Ajv2020({ strict: true, ownProperties: true });
const validateRequest = ajv.compile<WorkerRequest>(workerSchema);
const validateResult = ajv.compile<WorkerResult>(resultSchema);

const validateScene = ajv.compile<ScenePacket>(sceneSchema);

async function readScenePacket(path: string, resourcesRoot: string): Promise<ScenePacket> {
  if (!isAbsolute(path) || !isAbsolute(resourcesRoot)) throw new Error('Scene packet and resource root paths must be absolute');
  const packet: unknown = JSON.parse(await readFile(path,'utf8'));
  if (!validateScene(packet)) throw new Error(`Invalid scene packet: ${ajv.errorsText(validateScene.errors)}`);
  return packet;
}

export async function runWorker(request: unknown): Promise<WorkerResult> {
  if (!validateRequest(request)) throw new Error(`Invalid worker request: ${ajv.errorsText(validateRequest.errors)}`);
  const { protocolVersion, requestId, operation, payload } = request;
  const identity = { protocolVersion, requestId };
  try {
    let result: unknown;
    let outputRefs:AssetRef[] = [];
    if (operation === 'analyze-drawing' && 'source' in payload) {
      result = { specifiers: analyzeDrawing(payload.path, payload.source) };
    } else if (operation === 'expand-drawings' && 'entities' in payload) {
      const generated = executeDrawings(payload.entities, new Map(Object.entries(payload.modules)));
      result = { entities: [...payload.entities, ...generated.map(({ child }) => child)] };
    } else if (operation === 'inspect-layout' && 'frames' in payload) {
      const packet = await readScenePacket(payload.packetPath,payload.resourcesRoot);
      result = await inspectLayout(packet,payload.resourcesRoot,payload.frames);
    } else if (operation === 'render-frames' && 'range' in payload && request.outputDir && isAbsolute(request.outputDir)) {
      const packet = await readScenePacket(payload.packetPath,payload.resourcesRoot);
      const rendered = await renderFrames(packet,payload.resourcesRoot,payload.range,request.outputDir);
      result = rendered.payload;
      outputRefs = rendered.outputRefs;
    } else {
      throw new Error('Invalid worker request: payload does not match operation');
    }
    const envelope = { ...identity, ok: true, diagnostics: [], outputRefs, payload: result };
    if (!validateResult(envelope)) throw new Error(`Invalid worker result: ${ajv.errorsText(validateResult.errors)}`);
    return envelope;
  } catch (error) {
    const issue = error instanceof DrawingError
      ? {code:error.code,path:error.path,message:error.message,ids:error.ids}
      : sceneFailure(error);
    if (!issue) throw error;
    return {...identity,ok:false,payload:null,outputRefs:[],diagnostics:[issue]};
  }
}

function sceneFailure(error: unknown) {
  if (!(error instanceof Error)) return;
  // A browser seek rejection is prefixed by Playwright and may include a stack.
  const match = error.message.match(/(?:^|^page.evaluate: Error: )(FONT_MISSING|SOURCE_BADGE_NO_SPACE|RESOURCE_PATH|RESOURCE_HASH|RENDER_RANGE_INVALID): ([^\n]+)/);
  if (match) return {code:match[1],path:'/scene',message:match[2],ids:[]};
}

async function main(requestPath: string) {
  const request: unknown = JSON.parse(await readFile(requestPath, 'utf8'));
  if (!validateRequest(request)) throw new Error(`Invalid worker request: ${ajv.errorsText(validateRequest.errors)}`);
  const { outputDir, resultPath } = request;
  const transportDir = dirname(await realpath(requestPath));
  if (!outputDir || !isAbsolute(outputDir) || resultPath !== join(transportDir, 'result.json')) {
    throw new Error('Invalid worker transport paths');
  }
  const rel = relative(await realpath(outputDir), transportDir);
  if (!rel || rel === '..' || rel.startsWith('..' + sep) || isAbsolute(rel)) {
    throw new Error('Worker transport directory must be inside the output directory');
  }
  const result = await runWorker(request);
  const temporary = join(transportDir, `.${randomUUID()}.tmp`);
  try {
    await writeFile(temporary, JSON.stringify(result), { flag: 'wx' });
    await rename(temporary, resultPath);
  } finally {
    await rm(temporary, { force: true });
  }
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  main(process.argv[2]).catch((error: unknown) => {
    process.stderr.write(`Worker failed: ${error instanceof Error ? error.message : String(error)}\n`);
    process.exitCode = 1;
  });
}

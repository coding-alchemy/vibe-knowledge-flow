import { createHash } from 'node:crypto';
import { readFile, realpath } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { chromium, type Page } from '@playwright/test';
import type { AssetRef } from '../../contracts/types.js';
import { installScene, sceneAssetUrlPath, type ScenePageInput } from '../scene/svg.js';

const origin = 'http://vkf.invalid';

const mimeTypes: Record<string,string> = {
  '.svg':'image/svg+xml', '.png':'image/png', '.jpg':'image/jpeg', '.jpeg':'image/jpeg',
  '.webp':'image/webp', '.gif':'image/gif', '.avif':'image/avif', '.bmp':'image/bmp',
  '.ttf':'font/ttf', '.otf':'font/otf', '.woff':'font/woff', '.woff2':'font/woff2',
};

export async function seekScene(page: Page, frame: number): Promise<void> {
  await page.evaluate(frame => (window as unknown as {seek:(frame:number)=>Promise<void>}).seek(frame),frame);
}

export async function withScenePage<T>(
  packet: ScenePageInput & {resources:AssetRef[]}, resourcesRoot: string, use: (page: Page) => Promise<T>,
): Promise<T> {
  const root = await realpath(resourcesRoot);
  const assets = new Map(packet.resources.map(asset => [asset.path,asset]));
  const paintedPaths = new Set([
    ...packet.theme.fontPaths,
    ...packet.entities.flatMap(entity => entity.type==='image' && entity.assetPath ? [entity.assetPath] : []),
  ]);
  const resourcePaths = new Map<string,{body:Buffer;contentType:string}>();
  for (const path of paintedPaths) {
    const asset = assets.get(path);
    if (!asset) continue;
    const file = resolve(root,path);
    if (!file.startsWith(root.endsWith(sep) ? root : root+sep) || await realpath(file)!==file) {
      throw new Error(`RESOURCE_PATH: ${path} is outside the resource root or traverses a symbolic link`);
    }
    const body = await readFile(file);
    if (createHash('sha256').update(body).digest('hex')!==asset.sha256) {
      throw new Error(`RESOURCE_HASH: ${path} differs from the scene packet`);
    }
    resourcePaths.set(new URL(sceneAssetUrlPath(path),origin+'/').pathname,{
      body,contentType:mimeTypes[extname(path).toLowerCase()]??'application/octet-stream',
    });
  }
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage({
      viewport:{width:packet.width,height:packet.height},deviceScaleFactor:1,serviceWorkers:'block',
    });
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      const resource = resourcePaths.get(url.pathname);
      if (url.origin!==origin) await route.abort();
      else if (url.pathname==='/') await route.fulfill({contentType:'text/html',body:''});
      else if (resource) await route.fulfill(resource);
      else await route.fulfill({status:404,body:'Resource is absent from the scene packet'});
    });
    await page.goto(origin);
    await installScene(page,packet,origin+'/',()=>packet);
    return await use(page);
  } finally { await browser.close(); }
}

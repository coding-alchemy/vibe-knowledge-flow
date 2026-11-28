import { createHash } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { basename, join } from 'node:path';
import type { AssetRef, FrameRange, FramesResult, RenderedFrame, ScenePacket } from '../../contracts/types.js';
import { seekScene, withScenePage } from './page.js';

export const framePattern = '%08d.png';

export async function captureFrames(
  packet: Parameters<typeof withScenePage>[0], resourcesRoot: string, range: FrameRange, directory: string,
): Promise<RenderedFrame[]> {
  return withScenePage(packet,resourcesRoot,async page=>{
    const frames:RenderedFrame[] = [];
    for (let frame=range.startFrame;frame<range.endFrame;frame++) {
      await seekScene(page,frame);
      const path = join(directory,`${String(frame-range.startFrame).padStart(8,'0')}.png`);
      const bytes = await page.screenshot({path});
      frames.push({frame,asset:{path,sha256:createHash('sha256').update(bytes).digest('hex')}});
    }
    return frames;
  });
}

export async function renderFrames(
  packet:ScenePacket, resourcesRoot:string, range:FrameRange, outputDir:string,
): Promise<{payload:FramesResult;outputRefs:AssetRef[]}> {
  if (range.startFrame>=range.endFrame || range.endFrame>packet.totalFrames) {
    throw new Error('RENDER_RANGE_INVALID: Expected a nonempty frame range within the scene packet');
  }
  // Keep numbered PNGs together, outside the ephemeral request/result directory.
  const directory = await mkdtemp(join(outputDir,'frames-'));
  try {
    const frames = await captureFrames(packet,resourcesRoot,range,directory);
    for (const {asset} of frames) asset.path = basename(directory)+'/'+basename(asset.path);
    return {payload:{range,frames},outputRefs:frames.map(frame=>frame.asset)};
  } catch (error) {
    await rm(directory,{recursive:true,force:true});
    throw error;
  }
}

import type { LayoutReport, ScenePacket } from '../../contracts/types.js';
import { checkLayout } from '../scene/layout.js';
import { seekScene, withScenePage } from './page.js';

export async function inspectLayout(packet:ScenePacket, resourcesRoot:string, frames:number[]):Promise<LayoutReport> {
  if (frames.some((frame,index)=>frame>=packet.totalFrames || index>0 && frame<=frames[index-1])) {
    throw new Error('RENDER_RANGE_INVALID: Expected increasing sample frames within the scene packet');
  }
  return withScenePage(packet,resourcesRoot,async page=>{
    const diagnostics:LayoutReport['diagnostics'] = [];
    for (const frame of frames) {
      await seekScene(page,frame);
      for (const {code,entityIds,bounds} of await checkLayout(page)) {
        diagnostics.push({frame,code,ids:entityIds,path:'/entities',
          message:`${code} at frame ${frame}: ${JSON.stringify(bounds)}`});
      }
    }
    return {sampledFrames:frames,diagnostics};
  });
}

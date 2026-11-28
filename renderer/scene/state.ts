import type { SceneEntity, ScenePacket, SceneShot, SourceRef } from '../../contracts/types.js';

export type RenderEntity = Omit<SceneEntity, 'data'> & {data:Record<string,unknown>};
export type SceneInput = Pick<ScenePacket,'showSources'|'units'|'sources'|'shots'|'actions'> & {entities:RenderEntity[]};
export interface SceneState { entities:Record<string,RenderEntity>;camera:SceneShot['camera'];frame:number;sourceLabel?:string }
const ease=(t:number)=>t*t*(3-2*t);

function sourceLabel(packet:SceneInput,shots:SceneShot[],entities:Record<string,RenderEntity>):string|undefined {
 if (!packet.showSources) return;
 const unitIds=new Set(shots.flatMap(shot=>shot.unitRefs));
 const refs=packet.units.filter(unit=>unitIds.has(unit.id)).flatMap(unit=>unit.sourceRefs)
  .concat(Object.values(entities).filter(entity=>entity.geometry.opacity>0).flatMap(entity=>entity.sourceRefs));
 const bySource=new Map<string,SourceRef>();
 for (const ref of refs) if (!bySource.has(ref.sourceId)) bySource.set(ref.sourceId,ref);
 const sources=packet.sources.flatMap((source,index)=>{
  const ref=bySource.get(source.id);
  if (!ref || ref.sha256!==source.sha256) return [];
  const heading=ref.heading.find(part=>part.trim())?.trim().replace(/\s+/g,' ')??'';
  const characters=Array.from(heading);
  const label=characters.length>12 ? characters.slice(0,11).join('')+'…' : heading;
  return [`〔${index+1}〕${label}`];
 });
 if (sources.length===0) return;
 const remaining=sources.length-3;
 return '来源 '+sources.slice(0,3).join(' · ')+(remaining>0 ? ` +${remaining}` : '');
}
export function evaluateScene(packet:SceneInput,frame:number):SceneState {
 if(!Number.isSafeInteger(frame)||frame<0)throw new Error('Frame must be a nonnegative integer');
 let camera={x:0,y:0,zoom:1};const included=new Set<string>(),activeShots:SceneShot[]=[];
 for(let i=0;i<packet.shots.length;i++){
  const shot=packet.shots[i];
  const current=frame>=shot.startFrame&&frame<shot.endFrame;
  const entering=i>0&&frame>=shot.transitionStartFrame&&frame<shot.startFrame;
  if (!current && !entering) continue;
  activeShots.push(shot);
  shot.entityIds.forEach(id=>included.add(id));
  if(current){camera={...shot.camera};}
  if(entering){const prev=packet.shots[i-1].camera,t=ease((frame-shot.transitionStartFrame)/(shot.startFrame-shot.transitionStartFrame));camera={x:prev.x+(shot.camera.x-prev.x)*t,y:prev.y+(shot.camera.y-prev.y)*t,zoom:prev.zoom+(shot.camera.zoom-prev.zoom)*t};}
 }
 for(let size=-1;size!==included.size;){size=included.size;for(const e of packet.entities)if(included.has(e.parentId??'')||included.has(String(e.data.attachTo??'')))included.add(e.id);}
 const all=Object.fromEntries(packet.entities.map(e=>[e.id,structuredClone(e)]));
 for(const a of [...packet.actions].sort((a,b)=>a.startFrame-b.startFrame)){
  if(frame<a.startFrame)continue;const entity=all[a.entityId];if(!entity)throw new Error('Unknown action entity');
  let t=a.durationFrames===0?1:Math.min(1,(frame-a.startFrame)/a.durationFrames);if(a.easing==='ease-in-out')t=ease(t);entity.geometry[a.property]=a.from+(a.to-a.from)*t;
 }
 const resolved=new Set<string>(),visiting=new Set<string>();
 function place(id:string):RenderEntity {
  const e=all[id];if(!e)throw new Error('Unknown scene dependency '+id);if(resolved.has(id))return e;if(visiting.has(id))throw new Error('Cyclic scene dependency');visiting.add(id);
  if(typeof e.data.attachTo==='string'){
   const target=place(e.data.attachTo);if(target.space!==e.space)throw new Error('Attachment spaces differ');const offset=e.data.labelOffset as {x:number;y:number}|undefined;
   e.geometry.x=target.geometry.x+(offset?.x??0);e.geometry.y=target.geometry.y+(offset?.y??0);
  }else if(e.parentId){
   const p=place(e.parentId);if(p.space!==e.space)throw new Error('Parent spaces differ');const g=e.geometry,a=p.geometry.rotation*Math.PI/180,x=g.x*p.geometry.scale,y=g.y*p.geometry.scale;
   g.x=p.geometry.x+x*Math.cos(a)-y*Math.sin(a);g.y=p.geometry.y+x*Math.sin(a)+y*Math.cos(a);g.scale*=p.geometry.scale;g.rotation+=p.geometry.rotation;g.opacity*=p.geometry.opacity;
  }
  visiting.delete(id);resolved.add(id);return e;
 }
 for(const id of Object.keys(all))place(id);
 const entities:Record<string,RenderEntity>=Object.create(null);
 for(const e of Object.values(all))if(included.has(e.id)&&frame>=e.visible.startFrame&&frame<e.visible.endFrame)entities[e.id]=e;
 for(const e of Object.values(entities))if(e.type==='connector'){
  const from=all[String(e.data.fromId)],to=all[String(e.data.toId)];if(!from||!to)throw new Error('Unknown connector endpoint');if(from.space!==e.space||to.space!==e.space)throw new Error('Connector spaces differ');
  const center=(v:RenderEntity)=>{const g=v.geometry,a=g.rotation*Math.PI/180;return {x:g.x+(g.width*Math.cos(a)-g.height*Math.sin(a))*g.scale/2,y:g.y+(g.width*Math.sin(a)+g.height*Math.cos(a))*g.scale/2};};e.data={...e.data,from:center(from),to:center(to)};
 }
 return {entities,camera,frame,sourceLabel:sourceLabel(packet,activeShots,entities)};
}

export function intentionalOverlapPairs({entities}: {entities:Pick<RenderEntity,'id'|'data'>[]}) {
  const pairs = new Set<string>();
  for (const entity of entities) {
    const overlaps = entity.data.intentionalOverlap;
    if (!overlaps || typeof overlaps!=='object') continue;
    for (const other of Object.keys(overlaps)) pairs.add(JSON.stringify([entity.id,other].sort()));
  }
  return [...pairs];
}

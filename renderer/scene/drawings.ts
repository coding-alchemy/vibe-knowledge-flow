import type {Diagnostic,SceneEntity,SourceRef} from '../../contracts/types.js';

type Entity<Visibility> = Omit<SceneEntity,'visible'> & {visible:Visibility};
type Result<T> = {ok:true;value:T} | {ok:false;errors:Diagnostic[]};
export interface ConversationData<Visibility> {messageId:string;messageText:string;clueSpans:{id:string;startOffset:number;endOffset:number}[];responses:{id:string;text:string;role:string}[];visible:Visibility;sourceRefs:SourceRef[]}
export interface DistributionData<Visibility> {kind:'scatter'|'replicate';blocks:{id:string;sampleId:string;chunkId:string;size:number}[];ranks:number[];placements:{id:string;originBlockId:string;rankId:number}[];visible:Visibility;sourceRefs:SourceRef[]}
function primitive<Visibility>(base:Pick<Entity<Visibility>,'visible'|'sourceRefs'>,id:string,type:SceneEntity['type'],x:number,y:number,width:number,height:number,data:SceneEntity['data'],layer=1):Entity<Visibility>{return {visible:base.visible,sourceRefs:base.sourceRefs,id,type,semanticRole:type==='text'?'text':'panel',space:'world',layer,geometry:{x,y,width,height,scale:1,rotation:0,opacity:1},data};}
export function drawConversation<Visibility>(data:ConversationData<Visibility>):Entity<Visibility>[]{
 const out=[primitive(data,data.messageId+'-panel','rect',220,220,1480,230,{},0),primitive(data,data.messageId,'text',260,260,1380,140,{text:data.messageText,fontSize:42})];
 data.clueSpans.forEach((c,i)=>{if(!Number.isInteger(c.startOffset)||!Number.isInteger(c.endOffset)||c.startOffset<0||c.endOffset<=c.startOffset||c.endOffset>data.messageText.length)throw new Error('Invalid UTF-16 clue span');out.push(primitive(data,c.id,'text',260+i*440,480,420,64,{text:data.messageText.slice(c.startOffset,c.endOffset),fontSize:32,colorRole:'accent'}));});
 data.responses.forEach((r,i)=>{out.push(primitive(data,r.id+'-panel','rect',240+i*760,600,700,260,{},0),primitive(data,r.id,'text',280+i*760,640,620,180,{text:r.role+'：'+r.text,fontSize:34}));});return out;
}
export function validateDistribution<Visibility>(data:DistributionData<Visibility>):Result<DistributionData<Visibility>>{
 const errors:{code:string;path:string;message:string;ids:string[]}[]=[];const fail=(message:string,ids:string[])=>errors.push({code:'DISTRIBUTION_INVALID',path:'/placements',message,ids});
 if(!['scatter','replicate'].includes(data.kind))fail('Unknown distribution kind',[]);
 if(new Set(data.blocks.map(b=>b.id)).size!==data.blocks.length||new Set(data.ranks).size!==data.ranks.length||data.ranks.some(r=>!Number.isSafeInteger(r))||!data.ranks.length)fail('Duplicate blocks or invalid ranks',[]);
 if(data.blocks.some(b=>!Number.isFinite(b.size)||b.size<=0))fail('Block size must be positive',[]);
 const ids=new Set<string>(),pairs=new Set<string>();
 for(const p of data.placements){const pair=JSON.stringify([p.originBlockId,p.rankId]);if(ids.has(p.id)||pairs.has(pair)||!data.ranks.includes(p.rankId)||!data.blocks.some(b=>b.id===p.originBlockId))fail('Duplicate or unknown placement',[p.id]);ids.add(p.id);pairs.add(pair);}
 for(const b of data.blocks){const placed=data.placements.filter(p=>p.originBlockId===b.id);if(data.kind==='scatter'?placed.length!==1:placed.length!==data.ranks.length||data.ranks.some(r=>!placed.some(p=>p.rankId===r)))fail('Missing or excess block placement',[b.id]);}
 // Validate the complete emitted namespace, not only caller placement IDs.
 const emittedIds = new Set<string>();
 const reserve = (id: string) => {
  if (emittedIds.has(id)) fail('Generated entity ID collision', [id]);
  emittedIds.add(id);
 };
 for (const rank of data.ranks) {
  reserve(`rank-${rank}`);
  reserve(`rank-${rank}-label`);
 }
 for (const placement of data.placements) {
  reserve(placement.id);
  reserve(placement.id + '-label');
 }
 return errors.length?{ok:false,errors}:{ok:true,value:data};
}
export function drawDistribution<Visibility>(data:DistributionData<Visibility>):Entity<Visibility>[]{
 const valid=validateDistribution(data);if(!valid.ok)throw new Error(JSON.stringify(valid.errors));const out:Entity<Visibility>[]=[];const column=1500/data.ranks.length;
 for(const [i,rank] of data.ranks.entries()){
  const placements=data.placements.filter(p=>p.rankId===rank),size=placements.reduce((n,p)=>n+data.blocks.find(b=>b.id===p.originBlockId)!.size,0),x=210+i*column;
  out.push(primitive(data,`rank-${rank}`,'rect',x,200,column-36,680,{},0),primitive(data,`rank-${rank}-label`,'text',x+30,240,column-96,100,{text:`Rank ${rank} · ${placements.length} 块 · ${size}`,fontSize:32}));
  placements.forEach((p,j)=>{const b=data.blocks.find(b=>b.id===p.originBlockId)!;out.push(primitive(data,p.id,'rect',x+30,380+j*140,column-96,110,{colorRole:'clue',originBlockId:p.originBlockId,rankId:p.rankId},1),primitive(data,p.id+'-label','text',x+50,400+j*140,column-136,80,{text:`${b.sampleId} / ${b.chunkId} · ${b.size}`,fontSize:28},2));});
 }return out;
}

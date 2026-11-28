import type {Page} from '@playwright/test';
import type { ScenePacket, Theme } from '../../contracts/types.js';
import {evaluateScene,type SceneInput,type SceneState} from './state.js';

export type SceneTheme = Pick<Theme,'background'|'fontPaths'|'lineWidth'|'textureSeed'> &
 {id:string;colors:Theme['colors']|Record<string,string>};
export type ScenePageSettings = Pick<ScenePacket,'width'|'height'|'subtitles'|'cues'> & {theme:SceneTheme};
export type ScenePageInput = SceneInput & ScenePageSettings;
const xml=(v:unknown)=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[c]!));
// A resource path is literal on disk, including characters reserved by URLs.
export const sceneAssetUrlPath = (path: string) => path.split('/').map(encodeURIComponent).join('/');
export const captionUsesAlternateFont = (theme: SceneTheme) => theme.id === 'warm-paper';

function renderText(data: Record<string, unknown>, width: number, height: number, theme: SceneTheme): string {
 const title = data.textRole === 'title';
 const subtitle = data.textRole === 'subtitle';
 const alternate = theme.id === 'warm-paper' ? subtitle : title;
 const font = alternate && theme.fontPaths.length > 1 ? 'VKFAlt' : 'VKF';
 const colors: Record<string,string> = {...theme.colors};
 const colorRole = String(data.colorRole ?? (title ? 'accent' : subtitle ? 'muted' : 'text'));
 const size = Number(data.fontSize ?? (title ? 56 : subtitle ? 32 : 36));
 const weight = Number(data.fontWeight ?? (title ? 650 : subtitle ? 500 : 400));
 return `<text data-wrap-width="${width}" data-wrap-height="${height}" data-text="${xml(data.text)}" font-family="${font}" font-size="${size}" font-weight="${weight}" fill="${xml(colors[colorRole] ?? theme.colors.text)}" dominant-baseline="text-before-edge">${xml(data.text)}</text>`;
}

function renderSources(state:SceneState,theme:SceneTheme,width:number,height:number):string {
 if (!state.sourceLabel) return '';
 // Scale the single-line badge to the output and keep it clear of the caption area.
 const characters=Array.from(state.sourceLabel).length;
 const size=Math.min(width/76,height/40,width*.92/(characters*1.1+1));
 const padding=size*.5;
 const textWidth=characters*size*1.1;
 const left=width*.04, top=height*.03;
 let id='vkf-source-label';
 while (Object.hasOwn(state.entities,id) || Object.hasOwn(state.entities,id+'-panel')) id+='-';
 return `<g data-source-badge="" data-padding="${padding}" transform="translate(${left} ${top})">
 <g data-entity-id="${id}-panel"><rect width="${textWidth+2*padding}" height="${size*2.55}" rx="${padding*.5}" fill="${xml(theme.colors.panel)}"/></g>
 <g data-entity-id="${id}" transform="translate(${padding} ${padding})"><text data-wrap-width="${textWidth}" data-wrap-height="${size*1.55}" data-text="${xml(state.sourceLabel)}" font-family="VKF" font-size="${size}" font-weight="400" fill="${xml(theme.colors.text)}" dominant-baseline="text-before-edge">${xml(state.sourceLabel)}</text></g>
 </g>`;
}

export function renderSvg(state:SceneState,theme:SceneTheme,{width,height}:Pick<ScenePacket,'width'|'height'>):string {
 const colors:Record<string,string>={...theme.colors};
 // String comparison uses UTF-16 code units in every worker and browser locale.
 const sortedEntities = Object.values(state.entities).sort((a, b) =>
  a.layer - b.layer || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)
 );
 const elements=sortedEntities.map(e=>{
  const g=e.geometry,color=colors[String(e.data.colorRole??(e.type==='text'?'text':'panel'))]??theme.colors.text;
  const camera=e.space==='world'?`translate(${-state.camera.x*state.camera.zoom} ${-state.camera.y*state.camera.zoom}) scale(${state.camera.zoom})`:'';
  const transform=`${camera} translate(${g.x} ${g.y}) rotate(${g.rotation}) scale(${g.scale})`;
  const attr=`data-entity-id="${xml(e.id)}" data-intentional-overlap="${xml(JSON.stringify(e.data.intentionalOverlap??{}))}" transform="${transform}" opacity="${g.opacity}"`;
  let shape='';
  if(e.type==='rect')shape=`<rect width="${g.width}" height="${g.height}" rx="${theme.id==='warm-paper'?18:6}" fill="${xml(color)}" stroke="${xml(theme.colors.muted)}" stroke-width="${theme.lineWidth}"/>`;
  if(e.type==='text')shape=renderText(e.data,g.width,g.height,theme);
  if(e.type==='path')shape=`<path d="${xml(e.data.d)}" fill="none" stroke="${xml(color)}" stroke-width="${theme.lineWidth}"/>`;
  if(e.type==='image')shape=`<image href="${xml(sceneAssetUrlPath(e.assetPath??''))}" width="${g.width}" height="${g.height}"/>`;
  if(e.type==='connector'){
   const from=e.data.from as {x:number;y:number},to=e.data.to as {x:number;y:number};
   return `<g data-entity-id="${xml(e.id)}" transform="${camera}" opacity="${g.opacity}"><line x1="${from.x}" y1="${from.y}" x2="${to.x}" y2="${to.y}" stroke="${xml(theme.colors.accent)}" stroke-width="${theme.lineWidth}"/></g>`;
  }
  return `<g ${attr}>${shape}</g>`;
 }).join('');
 // Seeded stationary fibers: no browser randomness or animation clocks.
 let seed=theme.textureSeed;const fibers=theme.id==='warm-paper'?Array.from({length:90},()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;const x=seed%1920;seed=(Math.imul(seed,1664525)+1013904223)>>>0;return `<path d="M${x} ${seed%1080}h8" stroke="#806e55" opacity=".045"/>`;}).join(''):'';
 return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" data-frame="${state.frame}"><rect width="${width}" height="${height}" fill="${xml(theme.background)}"/>${fibers}${elements}${renderSources(state,theme,width,height)}</svg>`;
}
/** Installs the sole browser seek API. Every frame is rebuilt from global time. */
export async function installScene(
 page:Page,settings:ScenePageSettings,assetBaseUrl:string,getScene:()=>SceneInput,
):Promise<void>{
 const {width,height,theme,subtitles,cues}=settings;
 await page.exposeFunction('sceneSvg',(frame:number)=>renderSvg(evaluateScene(getScene(),frame),theme,settings));
 await page.setContent(`<html><head><base href="${xml(assetBaseUrl)}"></head><body style="margin:0"><main></main></body></html>`);
 await page.evaluate(bindScene,{paths:theme.fontPaths.map(sceneAssetUrlPath),width,height,
  cues:subtitles.burnIn ? cues : undefined, alternateCaptionFont:captionUsesAlternateFont(theme)});
}

interface SceneViewport { paths:string[]; width:number; height:number; assetBase?:string; container?:string|Element;
 fontFamily?:string; cues?:ScenePacket['cues']; alternateCaptionFont?:boolean }

/** Shared browser seek implementation for render pages and interactive viewports. */
export function bindScene(
 {paths,width,height,assetBase=document.baseURI,container='main',fontFamily='VKF',cues,alternateCaptionFont}:SceneViewport,
 sceneSvg?: (frame:number)=>string|Promise<string>,
): (frame:number)=>Promise<void> {
  const main=typeof container==='string'?document.querySelector(container)!:container;
  const bridge=window as unknown as {sceneSvg:(frame:number)=>Promise<string>;seek:(frame:number)=>Promise<void>};
  if (!sceneSvg) {
   document.body.style.width=width+'px';document.body.style.height=height+'px';
  }
  const alternateFamily = paths.length > 1 ? fontFamily+'Alt' : fontFamily;
  const caption = cues?.length ? document.createElement('div') : undefined;
  const captionLayer = caption ? document.createElementNS('http://www.w3.org/2000/svg','foreignObject') : undefined;
  if (caption && captionLayer) {
   captionLayer.setAttribute('width',String(width));
   captionLayer.setAttribute('height',String(height));
   captionLayer.style.pointerEvents='none';
   caption.id = 'vkf-caption';
   caption.style.cssText = 'position:absolute;bottom:4%;left:50%;transform:translateX(-50%);width:max-content;max-width:80%;box-sizing:border-box;text-align:center;white-space:pre-line;overflow-wrap:anywhere;color:#fff0ce;background:rgba(10,16,25,.88);padding:.28em .72em;border-radius:.55em';
   caption.style.font = `500 ${width*.02}px/1.35 ${alternateCaptionFont ? alternateFamily : fontFamily}`;
   caption.hidden = true;
   captionLayer.append(caption);
  }
  const ready=Promise.all(paths.map(async (path,index)=>{try{const font=new FontFace(index ? alternateFamily : fontFamily,`url("${new URL(path,assetBase).href}")`,{weight:'100 900'});await font.load();document.fonts.add(font);}catch{throw new Error('FONT_MISSING: '+path);}}));
  // A rejection stays bound to seek and cannot silently select a system font.
  ready.catch(()=>{});
  let pending=Promise.resolve();
  // Property assignment keeps TSX's module-scoped name helper out of Playwright's serialized callback.
  const driver=sceneSvg?{} as Pick<typeof bridge,'seek'>:bridge;
  driver.seek=(frame:number)=>{
   const job=pending.then(async()=>{
    await ready;await document.fonts.ready;
    const svg=await (sceneSvg??bridge.sceneSvg)(frame);
    main.innerHTML=svg;
    const root=main.querySelector('svg')!;root.setAttribute('width',String(width));root.setAttribute('height',String(height));root.setAttribute('viewBox',`0 0 ${width} ${height}`);
    const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d')!;
    for(const text of main.querySelectorAll<SVGTextElement>('text[data-text]')){
     const family=text.getAttribute('font-family')==='VKFAlt' ? alternateFamily : fontFamily;
     text.setAttribute('font-family',family);
     const size=Number(text.getAttribute('font-size')),weight=text.getAttribute('font-weight');ctx.font=`${weight} ${size}px ${family}`;const limit=Number(text.dataset.wrapWidth);const lines:string[]=[];let line='';
     for(const char of Array.from(text.dataset.text??'')){if(char==='\n'){lines.push(line);line='';continue;}if(line&&ctx.measureText(line+char).width>limit){lines.push(line);line='';}line+=char;}lines.push(line);text.textContent='';
     lines.forEach((content,i)=>{const span=document.createElementNS('http://www.w3.org/2000/svg','tspan');span.setAttribute('x','0');span.setAttribute('y',String(i*size*1.45));span.textContent=content;text.append(span);});
    }
    const badge=root.querySelector<SVGGElement>('[data-source-badge]');
    if (badge) {
     // Chromium measures glyphs at the SVG's CSS scale. Measure at output size
     // even in a scaled preview, then restore the viewport before it paints.
     root.style.cssText=`width:${width}px;height:${height}px;max-height:none`;
     const rect=badge.querySelector('rect')!, text=badge.querySelector('text')!, textBox=text.getBBox();
     const padding=Number(badge.dataset.padding);
     const badgeWidth=textBox.x+textBox.width+2*padding, badgeHeight=textBox.y+textBox.height+2*padding;
     rect.setAttribute('width',String(badgeWidth));rect.setAttribute('height',String(badgeHeight));
     // Work in scene coordinates, independent of the viewport's page position.
     const toScene=root.getScreenCTM()!.inverse();
     const painted=Array.from(root.querySelectorAll<SVGGraphicsElement>(':scope > g[data-entity-id] > *'))
      .filter(shape=>Number(shape.parentElement!.getAttribute('opacity')??1)>0);
     let backmost=true;
     const blockers=painted.flatMap(shape=>{
      const box=shape.getBBox(), kind=shape.localName;
      if ((box.width===0 && box.height===0) ||
          ((kind==='rect' || kind==='image' || kind==='text') && (box.width===0 || box.height===0))) return [];
      const matrix=toScene.multiply(shape.getScreenCTM()!);
      const corners=[
       [box.x,box.y],[box.x+box.width,box.y],
       [box.x,box.y+box.height],[box.x+box.width,box.y+box.height],
      ].map(([x,y])=>new DOMPoint(x,y).matrixTransform(matrix));
      const area={left:Math.min(...corners.map(p=>p.x)),right:Math.max(...corners.map(p=>p.x)),
       top:Math.min(...corners.map(p=>p.y)),bottom:Math.max(...corners.map(p=>p.y))};
      // Only the backmost, axis-aligned canvas-filling rectangle acts as a backdrop.
      const backdrop=backmost && kind==='rect' && Math.abs(matrix.b)<1e-6 && Math.abs(matrix.c)<1e-6 &&
       area.left<=1e-6 && area.top<=1e-6 && area.right>=width-1e-6 && area.bottom>=height-1e-6;
      backmost=false;
      if (backdrop) return [];
      const style=getComputedStyle(shape);
      // A sharp path join can extend beyond the nominal half-width of its stroke.
      const join=kind==='path' && style.strokeLinejoin==='miter' ? Number(style.strokeMiterlimit) : 1;
      const stroke=style.stroke==='none' ? 0 : parseFloat(style.strokeWidth)*join/2;
      const padX=stroke*(Math.abs(matrix.a)+Math.abs(matrix.c)), padY=stroke*(Math.abs(matrix.b)+Math.abs(matrix.d));
      area.left-=padX; area.right+=padX; area.top-=padY; area.bottom+=padY;
      return area.right>area.left && area.bottom>area.top ? [area] : [];
     });
     root.removeAttribute('style');
     const maxX=width-badgeWidth, maxY=height*.8-badgeHeight;
     const left=width*.04, right=maxX-left, center=maxX/2, top=height*.03;
     const candidates=[[left,top],[right,top],[center,top],[left,maxY],[right,maxY],[center,maxY]];
     let position=candidates.find(([x,y])=>x>=0 && x<=maxX && y>=0 && y<=maxY &&
      !blockers.some(b=>x<b.right && x+badgeWidth>b.left && y<b.bottom && y+badgeHeight>b.top));
     if (!position) {
      // Any gap can be reached by sliding up to the frame edge or a blocker's bottom,
      // then scanning left to right across the blockers that intersect that row.
      const byLeft=blockers.sort((a,b)=>a.left-b.left);
      const rows=[...new Set([0,...blockers.map(b=>b.bottom)])].filter(y=>y>=0 && y<=maxY).sort((a,b)=>a-b);
      for (const y of rows) {
       let x=0;
       for (const b of byLeft) {
        if (y>=b.bottom || y+badgeHeight<=b.top || x>=b.right) continue;
        if (x+badgeWidth<=b.left) break;
        x=b.right;
       }
       if (x<=maxX) { position=[x,y]; break; }
      }
     }
     if (!position) {
      badge.remove();
      throw new Error(`SOURCE_BADGE_NO_SPACE: frame ${frame} has no space above the subtitle area for the source badge`);
     }
     badge.setAttribute('transform',`translate(${position[0]} ${position[1]})`);
    }
    await Promise.all(Array.from(main.querySelectorAll<SVGImageElement>('image')).map(async element=>{const image=new Image();image.src=new URL(element.href.baseVal,assetBase).href;if (assetBase!==document.baseURI) element.setAttribute('href',image.src);await image.decode();}));
    if (caption && cues) {
     const sample = frame*1600;
     let left = 0, right = cues.length;
     while (left<right) {
      const mid = Math.floor((left+right)/2);
      if (cues[mid].endSample<=sample) left = mid+1;
      else right = mid;
     }
     const cue = cues[left];
     const text = cue && cue.startSample<=sample ? cue.displayText : '';
     caption.textContent = text;
     caption.hidden = !text;
     if (captionLayer) root.append(captionLayer);
    }
    await new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())));
   });pending=job.catch(()=>{});return job;
  };
  return driver.seek;
}

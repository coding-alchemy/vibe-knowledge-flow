import type {Page} from '@playwright/test';
export interface LayoutIssue {code:string;entityIds:string[];bounds:{x:number;y:number;width:number;height:number};screenshotPath?:string}
/** All geometry is compared in viewport coordinates, including camera and parent transforms. */
export async function checkLayout(page:Page):Promise<LayoutIssue[]>{
 return page.evaluate(()=>{
  const svg=document.querySelector('svg')!;const viewport=svg.getBoundingClientRect(),issues:LayoutIssue[]=[];
  type Bounds = LayoutIssue['bounds'];
  const geometry = {
   outside(b: Bounds) {
    return b.x<viewport.x-.5||b.y<viewport.y-.5||b.x+b.width>viewport.right+.5||b.y+b.height>viewport.bottom+.5;
   },
   intersection(a: Bounds, b: Bounds): Bounds {
    const x=Math.max(a.x,b.x),y=Math.max(a.y,b.y);
    return {x,y,width:Math.min(a.x+a.width,b.x+b.width)-x,height:Math.min(a.y+a.height,b.y+b.height)-y};
   },
  };
  type Color = {rgb: number[]; alpha: number};
  // getComputedStyle resolves our SVG fills to rgb()/rgba(). Preserve their alpha.
  const paint = {
   color(value: string): Color {
   const components = value.match(/[\d.]+/g)?.map(Number) ?? [0, 0, 0];
   return {rgb: components.slice(0, 3), alpha: components[3] ?? 1};
   },
   opacity(element: Element): number {
   let result = 1;
   for (let node: Element | null = element; node; node = node.parentElement) {
    result *= Number(getComputedStyle(node).opacity);
   }
   return result;
   },
   blend(rgb: number[], alpha: number, backdrop: number[]): number[] {
    return rgb.map((channel,index)=>channel*alpha+backdrop[index]*(1-alpha));
   },
   composite(element: Element, backdrop: number[]): number[] {
   const style = getComputedStyle(element), fill = this.color(style.fill);
   const alpha = fill.alpha * Number(style.fillOpacity) * this.opacity(element);
   return fill.rgb.map((channel, index) => channel * alpha + backdrop[index] * (1 - alpha));
   },
   luminance(rgb: number[]): number {
   const linear = rgb.map(channel => {
    const value = channel / 255;
    return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
   });
   return linear[0] * .2126 + linear[1] * .7152 + linear[2] * .0722;
   },
  };
  const background = paint.composite(svg.querySelector('rect')!, [255, 255, 255]);
  const records=Array.from(svg.querySelectorAll<SVGGElement>('[data-entity-id]')).filter(el=>Number(el.getAttribute('opacity')??1)>0).map(el=>{
   const box=el.getBBox(),matrix=el.getScreenCTM()!,points=[[box.x,box.y],[box.x+box.width,box.y],[box.x,box.y+box.height],[box.x+box.width,box.y+box.height]].map(([x,y])=>new DOMPoint(x,y).matrixTransform(matrix)),x=Math.min(...points.map(p=>p.x)),y=Math.min(...points.map(p=>p.y));return {el,id:el.dataset.entityId!,bounds:{x,y,width:Math.max(...points.map(p=>p.x))-x,height:Math.max(...points.map(p=>p.y))-y}};
  });
  for(const r of records){const b=r.bounds;
   if(geometry.outside(b))issues.push({code:'OUT_OF_BOUNDS',entityIds:[r.id],bounds:b});
   const text=r.el.querySelector('text');if(text){
    const local=text.getBBox();if(local.width>Number(text.dataset.wrapWidth)+.5||local.height>Number(text.dataset.wrapHeight)+.5)issues.push({code:'TEXT_OVERFLOW',entityIds:[r.id],bounds:b});
    // Resolve the topmost enclosing panel behind the text; otherwise use the actual user background.
    let backdrop = background;
    for (const panel of records) {
     const p = panel.bounds, rect = panel.el.querySelector('rect');
     const behind = panel.el.compareDocumentPosition(r.el) & Node.DOCUMENT_POSITION_FOLLOWING;
     const encloses = p.x <= b.x && p.y <= b.y && p.x + p.width >= b.x + b.width && p.y + p.height >= b.y + b.height;
     if (rect && behind && encloses) backdrop = paint.composite(rect, backdrop);
    }
    const style = getComputedStyle(text), matrix = text.getScreenCTM()!;
    // The smallest singular value handles camera/parent scale, rotation and shear.
    const squaredSum = matrix.a ** 2 + matrix.b ** 2 + matrix.c ** 2 + matrix.d ** 2;
    const determinant = matrix.a * matrix.d - matrix.b * matrix.c;
    const discriminant = Math.max(0, squaredSum ** 2 - 4 * determinant ** 2);
    const scale = Math.sqrt(Math.max(0, (squaredSum - Math.sqrt(discriminant)) / 2));
    const renderedSize = parseFloat(style.fontSize) * scale;
    const large = renderedSize >= 24 || renderedSize >= 18.66 && Number(style.fontWeight) >= 700;
    const a = paint.luminance(paint.composite(text, backdrop)), c = paint.luminance(backdrop);
    const ratio = (Math.max(a, c) + .05) / (Math.min(a, c) + .05);
    if(ratio<(large?3:4.5))issues.push({code:'LOW_CONTRAST',entityIds:[r.id],bounds:b});
   }
  }
  for(let i=0;i<records.length;i++)for(let j=i+1;j<records.length;j++){
   const a=records[i],b=records[j];const aText=Boolean(a.el.querySelector('text')),bText=Boolean(b.el.querySelector('text'));
   // Later opaque pictures can cover earlier text; text on its own backing panel is expected.
   const coversText=aText&&Boolean(b.el.querySelector('rect,image,path'));
   if(!(aText&&bText)&&!coversText)continue;
   const bounds=geometry.intersection(a.bounds,b.bounds);
   const allowed=JSON.parse(a.el.dataset.intentionalOverlap??'{}') as Record<string,string>,reverse=JSON.parse(b.el.dataset.intentionalOverlap??'{}') as Record<string,string>;
   if(bounds.width>1&&bounds.height>1&&!allowed[b.id]?.trim()&&!reverse[a.id]?.trim())issues.push({code:'TEXT_OCCLUSION',entityIds:[a.id,b.id],bounds});
  }
  const caption=document.querySelector<HTMLDivElement>('div#vkf-caption');
  if (caption && !caption.hidden && caption.textContent) {
   const {x,y,width,height}=caption.getBoundingClientRect();
   const bounds={x,y,width,height}, entityIds=[caption.id];
   if (geometry.outside(bounds)) issues.push({code:'OUT_OF_BOUNDS',entityIds,bounds});
   const style=getComputedStyle(caption);
   const panel=paint.color(style.backgroundColor), text=paint.color(style.color);
   // Bound the contrast across any underlying scene pixel, including images.
   const backdrops=[[0,0,0],[255,255,255]].map(rgb=>paint.blend(panel.rgb,panel.alpha,rgb));
   const [dark,light]=backdrops.map(rgb=>paint.luminance(rgb));
   const [darkText,lightText]=backdrops.map(rgb=>paint.luminance(paint.blend(text.rgb,text.alpha,rgb)));
   const ratio=Math.max(1,(darkText+.05)/(light+.05),(dark+.05)/(lightText+.05));
   const size=parseFloat(style.fontSize), weight=Number(style.fontWeight);
   const large=size>=24 || size>=18.66 && weight>=700;
   if (ratio<(large?3:4.5)) issues.push({code:'LOW_CONTRAST',entityIds,bounds});
   if (panel.alpha>0) for (const record of records) {
    if (!record.el.querySelector('text')) continue;
    const overlap=geometry.intersection(record.bounds,bounds);
    if (overlap.width>1&&overlap.height>1) issues.push({code:'TEXT_OCCLUSION',entityIds:[record.id,caption.id],bounds:overlap});
   }
  }
  return issues;
 });
}

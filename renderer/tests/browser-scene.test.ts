import { afterAll, beforeAll, expect, it } from 'vitest';
import { chromium, type Browser, type Page } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { drawConversation, drawDistribution, type DistributionData } from '../scene/drawings.js';
import { checkLayout } from '../scene/layout.js';
import { evaluateScene } from '../scene/state.js';
import { installScene, type SceneTheme } from '../scene/svg.js';
import { seekScene as seek } from '../worker/page.js';
import type { FrameVisibility, SceneEntity, ScenePacket } from '../../contracts/types.js';
import warm from '../../assets/themes/warm-paper.json' with { type: 'json' };
import clear from '../../assets/themes/clear-diagram.json' with { type: 'json' };
import midnight from '../../assets/themes/midnight.json' with { type: 'json' };
import { numericFixture } from './fixture.js';

let browser: Browser;
beforeAll(async () => { browser = await chromium.launch({ headless: true }); });
afterAll(async () => { await browser?.close(); });

const themeData = { 'warm-paper': warm, 'clear-diagram': clear, midnight };
function getTheme(id: keyof typeof themeData, background = themeData[id].background): SceneTheme & {colors:Record<string,string>} {
  return { ...themeData[id], id, background, colors: { ...themeData[id].colors } };
}

async function installPacket(page: Page, packet: ScenePacket, theme: SceneTheme) {
  const origin = 'http://vkf.invalid/';
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    const path = decodeURIComponent(url.pathname.slice(1));
    if (url.href === origin) {
      await route.fulfill({ contentType: 'text/html', body: '' });
    } else if (url.origin === new URL(origin).origin && [warm.fontPaths[0], clear.fontPaths[0]].includes(path)) {
      await route.fulfill({ contentType: 'font/ttf', body: await readFile(path) });
    } else {
      await route.abort();
    }
  });
  await page.goto(origin);
  await installScene(page, { ...packet, theme }, origin, () => packet);
}

const sourceSummary = { id: 'synthetic-source', sha256: 'a'.repeat(64) };
function baseScene(): ScenePacket {
  const packet = numericFixture();
  const [entity] = packet.entities;
  const card = { ...entity, id:'card', type:'rect' as const, sourceRefs:[], data:{} };
  const first = { id:'first', startFrame:0, endFrame:60, transitionStartFrame:0,
    camera:{x:0,y:0,zoom:1}, entityIds:[card.id], unitRefs:[] };
  return {
    ...packet, width:1920, height:1080, entities:[card], actions:[], units:[], sources:[],
    shots:[first, { ...first, id:'second', startFrame:60, endFrame:90, transitionStartFrame:40,
      camera:{x:20,y:0,zoom:1}, entityIds:[card.id] }],
  };
}

function scene(): ScenePacket {
  const packet = baseScene();
  packet.entities = drawConversation({
    messageId:'message', messageText:'一句消息，包含两条线索。回应分别沿着不同线索展开。',
    clueSpans:[{id:'clue1',startOffset:0,endOffset:4},{id:'clue2',startOffset:5,endOffset:11}],
    responses:[{id:'response1',role:'回应一',text:'先确认消息里的线索，再继续交流。'},
      {id:'response2',role:'回应二',text:'相同消息也可能引出不同的关注点。'}],
    visible:{startFrame:0,endFrame:90}, sourceRefs:[],
  });
  packet.shots.forEach(shot=>{shot.entityIds=packet.entities.map(entity=>entity.id);});
  packet.actions=[{id:'move',entityId:'message',property:'x',startFrame:10,endFrame:30,
    durationFrames:20,from:260,to:300,easing:'ease-in-out'}];
  return packet;
}

it('direct_seek_matches_sequential_frames with actual font readiness',async()=>{
 const film=scene(),theme=getTheme('warm-paper');const page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});
 await installPacket(page,film,theme);await seek(page,50);const direct=await page.screenshot();
 for(let f=0;f<=50;f++)await seek(page,f);
 expect(await page.screenshot()).toEqual(direct);
 for(const frame of [0,20,35,50,70]){await seek(page,frame);const issues=await checkLayout(page);expect(issues).toEqual([]);}
 await page.close();
},30000);
it('theme_change_remeasures_text and two themes preserve IDs',async()=>{
 const film=scene(),ids=film.entities.map(e=>e.id),widths:number[]=[];
 // A narrow mixed-script label exposes real font metric differences.
 film.entities.push({...film.entities[1],id:'metrics',geometry:{...film.entities[1].geometry,x:200,y:920,width:1000,height:90},data:{text:'Width: minimum 你好 world',fontSize:30}});film.shots.forEach(s=>s.entityIds.push('metrics'));
 for(const id of ['warm-paper','clear-diagram'] as const){const theme=getTheme(id);const page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});await installPacket(page,film,theme);await seek(page,35);
 expect(Object.keys(evaluateScene(film,35).entities).filter(id=>id!=='metrics')).toEqual(ids);widths.push(await page.locator('[data-entity-id="metrics"] text').evaluate(el=>(el as SVGTextElement).getBBox().width));
 const issues=await checkLayout(page);expect(issues).toEqual([]);await page.close();}
 expect(widths[0]).not.toBe(widths[1]);
},30000);
it('missing_font_blocks_render',async()=>{
 const film=scene(),theme={...getTheme('warm-paper'),fontPaths:['assets/fonts/missing.ttf']},page=await browser.newPage();await installPacket(page,film,theme);
 await expect(seek(page,0)).rejects.toThrow('FONT_MISSING');expect(await page.locator('svg').count()).toBe(0);await page.close();
});
it.each(['midnight', 'clear-diagram', 'warm-paper'] as const)(
 'distinguishes scene text from burn-in narration on %s', async id => {
  const film = baseScene(), theme = getTheme(id);
  const [base] = film.entities;
  film.entities = ['title', 'subtitle', 'body', 'override'].map((textRole, i) => ({
   ...base, id: textRole, type: 'text',
   geometry: {...base.geometry, x: 180, y: 120 + i*145, width: 1200, height: 108},
   data: {text: '同一行测试文字', textRole: textRole === 'override' ? 'title' : textRole,
    ...(textRole === 'override' ? {fontSize: 30, fontWeight: 700, colorRole: 'text'} : {})},
  }));
  film.shots.forEach(shot => {shot.entityIds = film.entities.map(entity => entity.id);});
  film.subtitles.burnIn = true;
  film.cues = [{phraseId:'voice', displayText:'这一句来自旁白。', startSample:1600, endSample:3200}];
  const page = await browser.newPage({viewport:{width:1920,height:1080}});
  try {
   await installPacket(page, film, theme);
   const caption = page.locator('#vkf-caption');
   await seek(page, 0);
   expect(await caption.isVisible()).toBe(false);
   await seek(page, 1);
   const title = page.locator('[data-entity-id="title"] text');
   const body = page.locator('[data-entity-id="body"] text');
   const subtitle = page.locator('[data-entity-id="subtitle"] text');
   const override = page.locator('[data-entity-id="override"] text');
   expect(await title.getAttribute('fill')).toBe(theme.colors.accent);
   expect(await title.getAttribute('font-family')).toBe(id === 'warm-paper' ? 'VKF' : 'VKFAlt');
   expect(await subtitle.getAttribute('fill')).toBe(theme.colors.muted);
   expect(await subtitle.getAttribute('font-family')).toBe(id === 'warm-paper' ? 'VKFAlt' : 'VKF');
   expect(await body.getAttribute('fill')).toBe(theme.colors.text);
   expect(await override.getAttribute('fill')).toBe(theme.colors.text);
   expect(await override.getAttribute('font-size')).toBe('30');
   expect(await override.getAttribute('font-weight')).toBe('700');
   expect(await caption.textContent()).toBe('这一句来自旁白。');
   expect(await caption.evaluate(el=>getComputedStyle(el).color)).toBe('rgb(255, 240, 206)');
   expect(await caption.evaluate(el=>getComputedStyle(el).fontFamily)).toBe(id === 'warm-paper' ? 'VKFAlt' : 'VKF');
   expect(await checkLayout(page)).toEqual([]);
   await seek(page, 2);
   expect(await caption.isVisible()).toBe(false);
   await seek(page, 1);
   expect(await caption.isVisible()).toBe(true);
  } finally { await page.close(); }
 },
);
it('distribution two-theme keyframes and independent dark background report contrast',async()=>{
 const film=scene();film.actions=[];const data:DistributionData<FrameVisibility>={kind:'scatter',blocks:[{id:'b1',sampleId:'样本甲',chunkId:'片段一',size:20},{id:'b2',sampleId:'样本乙',chunkId:'片段二',size:30}],ranks:[0,1],placements:[{id:'p1',originBlockId:'b1',rankId:0},{id:'p2',originBlockId:'b2',rankId:1}],visible:film.entities[0].visible,sourceRefs:[]};
 film.entities=drawDistribution(data);film.shots.forEach(s=>s.entityIds=film.entities.map(e=>e.id));
 for(const id of ['warm-paper','clear-diagram'] as const){const theme=getTheme(id),page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});await installPacket(page,film,theme);await seek(page,0);const issues=await checkLayout(page);expect(issues).toEqual([]);await page.close();}
 const dark=scene();dark.entities=dark.entities.filter(e=>e.type==='text');dark.shots.forEach(s=>s.entityIds=dark.entities.map(e=>e.id));
 for(const id of ['warm-paper','clear-diagram'] as const){const theme=getTheme(id,'#111111'),page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});await installPacket(page,dark,theme);await seek(page,0);const issues=await checkLayout(page);expect(issues.some(i=>i.code==='LOW_CONTRAST')).toBe(true);await page.close();}
},30000);
it('layout catches transformed overflow and opaque occlusion; explanations are per item',async()=>{
 const film=scene(),baseEntity=film.entities[1];film.actions=[];film.shots=[film.shots[0]];film.shots[0].endFrame=baseEntity.visible.endFrame;
 film.entities=[{...baseEntity,id:'text',geometry:{...baseEntity.geometry,x:100,y:100},data:{text:'被遮挡文字',fontSize:36}},{...baseEntity,id:'cover',type:'rect',layer:10,geometry:{...baseEntity.geometry,x:100,y:100},data:{}},{...baseEntity,id:'overflow',geometry:{...baseEntity.geometry,x:1900,y:900,rotation:30},data:{text:'画面外文字',fontSize:36}}];film.shots[0].entityIds=film.entities.map(e=>e.id);
 const page=await browser.newPage({viewport:{width:1920,height:1080}}),theme=getTheme('clear-diagram');await installPacket(page,film,theme);await seek(page,0);const issues=await checkLayout(page);
 expect(issues.some(i=>i.code==='OUT_OF_BOUNDS'&&i.entityIds.includes('overflow'))).toBe(true);expect(issues.some(i=>i.code==='TEXT_OCCLUSION'&&i.entityIds.includes('cover'))).toBe(true);await page.close();
});
it('contrast thresholds use CTM rendered size and composited text and panel opacity', async () => {
 const cases = [
  {id: 'large', scale: 1, zoom: 1, opacity: 1, panelOpacity: 0, low: false},
  {id: 'entity-half', scale: .5, zoom: 1, opacity: 1, panelOpacity: 0, low: true},
  {id: 'camera-half', scale: 1, zoom: .5, opacity: 1, panelOpacity: 0, low: true},
  {id: 'faded', scale: 1, zoom: 1, opacity: .1, panelOpacity: 0, low: true},
  {id: 'opaque-panel', scale: 1, zoom: 1, opacity: 1, panelOpacity: 1, low: false},
  {id: 'faded-panel', scale: 1, zoom: 1, opacity: 1, panelOpacity: .05, low: true},
 ];
 for (const item of cases) {
  const film = scene(), text = film.entities[1];
  film.actions = [];
  text.geometry = {...text.geometry, x: 100, y: 100, scale: item.scale, opacity: item.opacity};
  text.data = {text: '可读性检查', fontSize: 32, colorRole: 'accent'};
  const theme = getTheme('warm-paper', item.panelOpacity ? '#ffffff' : '#111111');
  film.entities = item.panelOpacity ? [{...text, id: 'backdrop', type: 'rect', layer: 0, geometry: {...text.geometry, opacity: item.panelOpacity}, data: {colorRole: 'dark'}}, text] : [text];
  theme.colors.dark = '#111111';
  if (item.panelOpacity) theme.colors.accent = '#aaaaaa';
  film.shots.forEach(s => {s.entityIds = film.entities.map(e => e.id); s.camera.zoom = item.zoom;});
  const page = await browser.newPage({viewport: {width: 1920, height: 1080}, deviceScaleFactor: 1});
  try {
   await installPacket(page, film, theme);
   await seek(page, 0);
   const issues = await checkLayout(page);
   expect(issues.some(i => i.code === 'LOW_CONTRAST' && i.entityIds.includes(text.id)), item.id).toBe(item.low);
  } finally { await page.close(); }
 }
}, 30000);

it('shows compact distinct source badges without blocking the drawing in both themes and backgrounds',async()=>{
 const film=scene();
 const source=sourceSummary;
 film.sources=[source,{...source,id:'second-source'},{...source,id:'unreferenced'}];
 const ref={sourceId:source.id,sha256:source.sha256,heading:['很长的出处标题'.repeat(8)],startOffset:0,endOffset:1};
 const refs=[ref,{...ref,sourceId:'second-source',heading:['另一出处']},ref];
 film.entities[0].sourceRefs=refs;
 const obstacle={...film.entities[0],id:'top-left-card',sourceRefs:[],
  geometry:{...film.entities[0].geometry,x:80,y:30,width:350,height:85}};
 film.entities.push(obstacle);
 film.shots[0].entityIds.push(obstacle.id);
 for (const themeId of ['warm-paper','clear-diagram'] as const) {
  for (const background of [undefined,'#cadbf2']) {
   const theme=getTheme(themeId,background);
   const page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});
   try {
    await installPacket(page,film,theme);
    film.showSources=false;
    await seek(page,20);
    const off=await page.screenshot();
    film.showSources=true;
    await seek(page,20);
    const badge=page.locator('[data-source-badge]');
    expect(await badge.textContent()).toContain('来源 〔1〕很长的出处标题很长的出… · 〔2〕另一出处');
    expect(await badge.textContent()).not.toContain('〔3〕');
    expect((await badge.boundingBox())!.x).toBeGreaterThan(430);
    const issues=await checkLayout(page);
    expect(issues).toEqual([]);
    const on=await page.screenshot();
    expect(on.equals(off)).toBe(false);

    film.entities[0].sourceRefs=[];
    await seek(page,20);
    expect(await badge.count()).toBe(0);
    expect(await page.screenshot()).toEqual(off);
    film.entities[0].sourceRefs=refs;
   } finally {await page.close();}
  }
 }
},30000);

function sourceScene() {
 const film=baseScene();
 const card: SceneEntity={ ...film.entities[0], sourceRefs:[{ sha256:sourceSummary.sha256, sourceId:sourceSummary.id, heading:[], startOffset:0,endOffset:1 }] };
 film.entities=[card];
 film.shots.forEach(shot=>{shot.entityIds=[card.id];});
 film.sources=[sourceSummary];
 card.sourceRefs[0].heading=['出处'];
 card.geometry={...card.geometry,x:0,y:0,width:1920,height:1080};
 film.shots[0].unitRefs=[];
 return {film,card};
}

function sourceTitleScene() {
 const {film,card}=sourceScene();
 film.entities.push({...card,id:'title',type:'text',layer:1,sourceRefs:[],
  geometry:{...card.geometry,x:100,y:40,width:1500,height:70},
  data:{text:'主标题：开启来源标记不能遮挡标题',fontSize:42}});
 film.shots[0].entityIds.push('title');
 return film;
}

it('keeps the title visible over a full-frame card with sources on or off',async()=>{
 const film=sourceTitleScene();
 for (const themeId of ['warm-paper','clear-diagram'] as const) {
  for (const background of [undefined,'#cadbf2']) {
   const theme=getTheme(themeId,background);
   const page=await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});
   const badge=page.locator('[data-source-badge]');
   try {
    await installPacket(page,film,theme);
    film.showSources=false;
    await seek(page,2);
    expect(await badge.count()).toBe(0);
    expect(await checkLayout(page)).toEqual([]);
    film.showSources=true;
    await seek(page,2);
    expect((await badge.textContent())?.trim()).toBe('来源 〔1〕出处');
    const issues=await checkLayout(page);
    expect(issues).toEqual([]);
    const direct=await page.screenshot();
    for (let frame=0;frame<=2;frame++) await seek(page,frame);
    expect(await page.screenshot()).toEqual(direct);

   } finally {await page.close();}
  }
 }
},30000);

it('finds free space between foreground bands when all six preferred positions are occupied',async()=>{
 const {film,card}=sourceScene();
 card.geometry.height=140;
 film.entities.push({...card,id:'lower-band',sourceRefs:[],geometry:{...card.geometry,y:760}});
 film.shots[0].entityIds.push('lower-band');
 const page=await browser.newPage({viewport:{width:1920,height:1080}});
 const theme=getTheme('clear-diagram');
 try {
  await installPacket(page,film,theme);
  await seek(page,0);
  const badge=(await page.locator('[data-source-badge]').boundingBox())!;
  expect(badge.y).toBeGreaterThanOrEqual(140);
  expect(badge.y+badge.height).toBeLessThanOrEqual(760);
  expect(await checkLayout(page)).toEqual([]);
 } finally {await page.close();}
});

it('reports a frame diagnostic when a later full-frame foreground card leaves no room',async()=>{
 const {film,card}=sourceScene();
 film.entities.push({...card,id:'foreground',layer:1,sourceRefs:[]});
 film.shots[0].entityIds.push('foreground');
 const page=await browser.newPage({viewport:{width:1920,height:1080}});
 const theme=getTheme('warm-paper');
 try {
  await installPacket(page,film,theme);
  await expect(seek(page,2)).rejects.toThrow('SOURCE_BADGE_NO_SPACE: frame 2');
  expect(await page.locator('[data-source-badge]').count()).toBe(0);
  film.showSources=false;
  await seek(page,2);
  expect(await checkLayout(page)).toEqual([]);
 } finally {await page.close();}
});

it('still recognizes the backdrop when an earlier entity paints nothing',async()=>{
 const film=sourceTitleScene(),card=film.entities[0];
 film.entities.push({...film.entities[1],id:'empty-text',layer:-2,data:{text:''}});
 film.entities.push({...card,id:'empty-rect',layer:-1,sourceRefs:[],geometry:{...card.geometry,width:0}});
 film.shots[0].entityIds.push('empty-text','empty-rect');
 const page=await browser.newPage({viewport:{width:1920,height:1080}});
 const theme=getTheme('warm-paper');
 try {
  await installPacket(page,film,theme);
  await seek(page,0);
  expect(await page.locator('[data-source-badge]').count()).toBe(1);
  expect(await checkLayout(page)).toEqual([]);
 } finally {await page.close();}
});

it('keeps the badge clear of a foreground path with a sharp stroke join',async()=>{
 const {film,card}=sourceScene();
 film.entities.push({...card,id:'sharp-path',type:'path',layer:1,sourceRefs:[],
  geometry:{...card.geometry,x:150,y:99,scale:3},data:{d:'M -2.68 10 L 0 0 L 2.68 10'}});
 film.shots[0].entityIds.push('sharp-path');
 const page=await browser.newPage({viewport:{width:1920,height:1080}});
 const theme=getTheme('warm-paper');
 try {
  await installPacket(page,film,theme);
  await seek(page,0);
  const path=page.locator('[data-entity-id="sharp-path"] path');
  expect(await path.evaluate(el=>(el as SVGPathElement).isPointInStroke(new DOMPoint(0,-3)))).toBe(true);
  const badge=(await page.locator('[data-source-badge]').boundingBox())!;
  expect(badge.x).toBeGreaterThan(150);
  expect(await checkLayout(page)).toEqual([]);
 } finally {await page.close();}
});

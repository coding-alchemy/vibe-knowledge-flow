import { chromium } from '@playwright/test';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { expect, test } from 'vitest';
import type { ScenePacket } from '../../contracts/types.js';
import { seekScene, withScenePage } from '../worker/page.js';
import { checkLayout } from '../scene/layout.js';

test('Python preview keeps frozen pixels, source coordinates and build selection across viewport and style changes', async () => {
  const project = await mkdtemp(join(tmpdir(), 'vkf-python-preview-'));
  const setup = `
import json, sys
from pathlib import Path
from shutil import copyfile
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.delivery.publish import publish_build, select_export
from vkf.delivery.review import ReviewRecord, save_review
from vkf.model.common import FrameRange
from vkf.project.edit import init_project, save_draft
from vkf.web.server import start_preview

project = Path(sys.argv[1]).resolve()
draft = init_project(project)
fixture = Path('tests/fixtures/refactor')
film = json.loads((fixture / 'silent-v2.json').read_bytes())
label = next(entity for entity in film['entities'] if entity['id'] == 'label')
label['geometry']['height'] = 58
label['data']['fontSize'] = 36
label['data']['labelOffset']['y'] = -64
asset = 'tiles/图 #?%23.svg'
(project / 'tiles').mkdir()
(project / asset).write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 60"><rect width="80" height="60" fill="#17538c"/></svg>')
tile = {
    **label, 'id': 'test-tile', 'type': 'image', 'space': 'screen', 'assetPath': './' + asset,
    'geometry': {**label['geometry'], 'x': 800, 'y': 420, 'width': 80, 'height': 60}, 'data': {},
}
film['entities'].append(tile)
film['shots'][0]['entityIds'].append(tile['id'])
source = film['sources'][0]
source.update(originalPath='来源 #?%23.md', snapshotPath='来源 #?%23.md')
copyfile(fixture / 'source.md', project / source['snapshotPath'])
save_draft(project, draft.sha256, json.dumps(film).encode())
frames = FrameRange(start_frame=8, end_frame=12)
first = run_build(project, BuildOptions(range=frames))
for kind in ("content", "visual", "av"):
    save_review(project, ReviewRecord(build_id=first.build_id, revision_id=first.revision_id, range=frames,
                                      kind=kind, decision="pass", entity_ids=[], phrase_ids=[],
                                      notes="Synthetic preview fixture", reviewer="fixture",
                                      reviewed_at="2026-11-08T00:00:00Z"))
publish_build(project, first.build_id)
select_export(project, first.build_id)
second = run_build(project, BuildOptions(range=frames, draft=True))
server = start_preview(project)
print(json.dumps(dict(url=server.url, first=first.build_id, second=second.build_id)), flush=True)
try:
    sys.stdin.read()
finally:
    server.close()
`;
  const child = spawn('uv', ['run', '--locked', '--no-sync', 'python', '-c', setup, project], {stdio:['pipe','pipe','pipe']});
  let errors = '';
  child.stderr.setEncoding('utf8').on('data', chunk => { errors += chunk; });
  const lines = createInterface({input:child.stdout});
  try {
    const ready = await new Promise<{url:string;first:string;second:string}>((resolve,reject)=>{
      child.once('error',reject);
      child.once('exit',code=>reject(new Error(`Preview exited ${code}\n${errors}`)));
      lines.once('line',line=>{
        try { resolve(JSON.parse(line)); } catch (error) { reject(error); }
      });
    });
    const {url,first,second} = ready;
    const browser = await chromium.launch();
    try {
      const page = await browser.newPage({viewport:{width:390,height:900}});
      await page.route(url+'api/build/'+second, async route => {
        const response = await route.fetch();
        const build = await response.json();
        const ref = build.film.units[0].sourceRefs[0];
        build.film.entities.at(-1).sourceRefs.push({...ref,startOffset:500,endOffset:600});
        await route.fulfill({response,json:build});
      }, {times:1});
      await page.goto(url);
      const picture = page.locator('#scene img');
      await expect.poll(()=>picture.getAttribute('data-frame')).toBe('8');
      expect(await page.locator('#active-build').textContent()).toBe(second);
      expect(await page.locator('#export-status').textContent()).toBe('已选定历史交付 · '+first);
      const draftPath = join(project,'film.json');
      const original = await readFile(draftPath);
      await page.locator('#sources').selectOption('0');
      await expect.poll(()=>page.locator('#source-text').textContent()).not.toContain('选择引文');
      const source = await page.locator('#source-text').textContent();
      const location = await page.locator('#source-location').textContent();
      expect(location).toContain('SHA-256');
      expect(source).toBe('圆片 😀');

      for (const width of [390,1280]) {
        await page.setViewportSize({width,height:900});
        const box = await picture.boundingBox();
        expect(box?.width).toBeCloseTo(width);
        expect(box?.height).toBeCloseTo(width*9/16);
        expect(await picture.evaluate((element:HTMLImageElement)=>element.naturalWidth/element.naturalHeight)).toBe(16/9);
        expect(await page.locator('#source-text').textContent()).toBe(source);
        expect(await page.locator('#source-location').textContent()).toBe(location);
      }
      await page.locator('#sources').selectOption({label:'合成示例 · 500–600'});
      await expect.poll(()=>page.locator('#source-text').textContent())
        .toContain('来源不可验证 · 引用区间无效');
      await page.locator('#play').click();
      await expect.poll(()=>picture.getAttribute('data-frame')).toBe('11');
      await expect.poll(()=>page.locator('#play').textContent()).toBe('播放');
      await page.locator('#frame').fill('10');
      await expect.poll(()=>picture.getAttribute('data-frame')).toBe('10');
      const built = await (await page.request.get(url+'api/build/'+second)).json() as {packet: ScenePacket};
      const formal = await withScenePage(built.packet, join(project,'builds',second,'input'), async formalPage => {
        await seekScene(formalPage,10);
        expect(await checkLayout(formalPage)).toEqual([]);
        expect(await formalPage.locator('[data-entity-id="test-tile"] image').getAttribute('href')).toBe('tiles/%E5%9B%BE%20%23%3F%2523.svg');
        const badge = formalPage.locator('[data-source-badge]');
        return {bounds:(await badge.boundingBox())!, png:await formalPage.screenshot()};
      });
      const frozen = await page.request.get(url+'api/build/'+second+'/frame/10');
      expect(await frozen.body()).toEqual(formal.png);

      const evidence = process.env.VKF_VERIFY_EVIDENCE;
      const appearances = evidence ? join(evidence,'appearances') : undefined;
      if (appearances) await mkdir(appearances);
      const checks = [];
      for (const [theme,color] of [
        ['clear-diagram','#ffffff'], ['warm-paper','#f5eddf'], ['warm-paper','#c0ffee'],
      ]) {
        await page.locator('#theme').selectOption(theme);
        if (color==='#c0ffee') await page.locator('#background').fill(color);
        // A subtitle toggle uses the same style and forces a temporary SVG even for the frozen theme.
        await page.locator('#subtitles').uncheck();
        const svg = page.locator('#scene svg');
        await expect.poll(()=>svg.locator(`[fill="${color}"]`).count()).toBeGreaterThan(0);
        await expect.poll(()=>page.locator('#apply').isEnabled()).toBe(true);
        expect(await page.locator('#review button[type=submit]').isDisabled()).toBe(true);
        for (const frame of [8,9,10,11]) {
          await page.locator('#frame').fill(String(frame));
          await expect.poll(()=>svg.getAttribute('data-frame')).toBe(String(frame));
          expect(await svg.locator('[data-entity-id="test-tile"] image').getAttribute('href'))
            .toBe(url+'api/build/'+second+'/resource/tiles/%E5%9B%BE%20%23%3F%2523.svg');
          const badge = svg.locator('[data-source-badge]');
          let expectedBounds = frame===10 && color==='#f5eddf' ? formal.bounds : undefined;
          for (const width of [390,1280]) {
            await page.setViewportSize({width,height:900});
            const display = (await svg.boundingBox())!;
            expect(display.width).toBeCloseTo(width);
            expect(display.height).toBeCloseTo(width*9/16);
            expect(await checkLayout(page)).toEqual([]);
            const bounds = (await badge.boundingBox())!, scale=width/built.packet.width;
            expectedBounds ??= {
              x:(bounds.x-display.x)/scale, y:(bounds.y-display.y)/scale,
              width:bounds.width/scale, height:bounds.height/scale,
            };
            expect(bounds.x-display.x).toBeCloseTo(expectedBounds.x*scale,1);
            expect(bounds.y-display.y).toBeCloseTo(expectedBounds.y*scale,1);
            expect(bounds.width).toBeCloseTo(expectedBounds.width*scale,1);
            expect(bounds.height).toBeCloseTo(expectedBounds.height*scale,1);
            if (appearances) {
              const file = `${theme}-${color.slice(1)}-${frame}-${width}.png`;
              const png = await svg.screenshot({path:join(appearances,file)});
              checks.push({theme,color,frame,width,file,sha256:createHash('sha256').update(png).digest('hex')});
            }
          }
        }
      }
      if (appearances) {
        await writeFile(join(appearances,'index.json'),JSON.stringify({
          syntheticOnly:true,buildId:second,revisionId:built.packet.revisionId,
          range:{startFrame:8,endFrame:12},checks,
        },null,2)+'\n');
      }

      await page.locator('#cancel').click();
      await page.locator('#theme').selectOption('midnight');
      const dark = page.locator('#scene svg');
      await expect.poll(()=>dark.locator('rect[fill="#0d1119"]').count()).toBe(1);
      expect(await dark.locator('text[fill="#eaf0f8"]').count()).toBeGreaterThan(0);
      expect(await checkLayout(page)).toEqual([]);
      const darkFont = await page.request.get(url+'api/build/'+second+'/theme-font/midnight');
      expect(darkFont.ok()).toBe(true);
      const darkTitleFont = await page.request.get(url+'api/build/'+second+'/theme-font/midnight/1');
      expect(darkTitleFont.ok()).toBe(true);
      expect(createHash('sha256').update(await darkTitleFont.body()).digest('hex'))
        .toBe(createHash('sha256').update(await readFile('assets/fonts/NotoSerifSC.ttf')).digest('hex'));
      expect((await page.request.get(url+'api/build/'+second+'/theme-font/midnight/2')).status()).toBe(404);
      await page.locator('#theme').selectOption('warm-paper');
      await page.locator('#background').fill('#c0ffee');
      await page.locator('#frame').fill('10');
      expect(await readFile(draftPath)).toEqual(original);
      await writeFile(draftPath,Buffer.concat([original,Buffer.from('\n')]));
      await page.locator('#apply').click();
      await expect.poll(()=>page.locator('#notice').textContent()).toContain('DRAFT_CONFLICT');
      expect(await page.locator('#scene svg [fill="#c0ffee"]').count()).toBeGreaterThan(0);
      expect(await page.locator('#review button[type=submit]').isDisabled()).toBe(true);
      await page.locator('#cancel').click();
      await expect.poll(()=>picture.getAttribute('data-frame')).toBe('10');

      let release!:()=>void;
      const delay = new Promise<void>(resolve=>{release=resolve;});
      const firstBuildUrl = url+'api/build/'+first;
      await page.route(firstBuildUrl, async route=>{
        await delay;
        await route.continue();
      }, {times:1});
      const pendingActive = page.waitForRequest(firstBuildUrl);
      await page.locator('#build').selectOption(first);
      const oldActiveRequest = await pendingActive;
      await page.locator('#build').selectOption(second);
      await expect.poll(()=>picture.getAttribute('data-frame')).toBe('8');
      const comparisonFrame = page.waitForResponse(firstBuildUrl+'/frame/8');
      await page.locator('#compare').selectOption(first);
      const comparison = page.locator('#compare-scene img');
      await expect.poll(()=>comparison.getAttribute('data-frame')).toBe('8');
      expect(await comparison.getAttribute('src')).toBe('/api/build/'+first+'/frame/8');
      expect(await page.locator('#comparison-build').textContent()).toBe(first);
      expect(await page.locator('#comparison-status').textContent()).toContain('同一全局帧 8');
      const compared = await comparisonFrame;
      const expectedFrame = await readFile(join(project,'builds',first,'stages/frames/sequence/00000000.png'));
      expect(compared.ok()).toBe(true);
      expect(createHash('sha256').update(await compared.body()).digest('hex'))
        .toBe(createHash('sha256').update(expectedFrame).digest('hex'));
      release();
      const late = await oldActiveRequest.response();
      expect(late?.ok()).toBe(true);
      await late?.finished();
      expect(await page.locator('#active-build').textContent()).toBe(second);
      expect(await picture.getAttribute('src')).toBe('/api/build/'+second+'/frame/8');
      await page.locator('#compare').selectOption('');

      const manifest = JSON.parse(await readFile(join(project,'builds',second,'manifest.json'),'utf8'));
      const ref = manifest.stages.frames.outputRefs[3];
      const framePath = join(project,'builds',second,ref.path);
      const png = await readFile(framePath);
      expect(createHash('sha256').update(png).digest('hex')).toBe(ref.sha256);
      await writeFile(framePath,Buffer.concat([png,Buffer.from('tampered')]));
      await page.locator('#frame').fill('10');
      await expect.poll(()=>page.locator('#notice').textContent()).toContain('画面资源不可验证');
      expect(await page.locator('#review button[type=submit]').isDisabled()).toBe(true);

      // Recover the original fixture draft so a fresh preview can save the selected style.
      await writeFile(draftPath,original);
      await page.locator('#refresh').click();
      await expect.poll(()=>picture.getAttribute('data-frame')).toBe('8');
      await page.locator('#background').fill('#c0ffee');
      await page.locator('#apply').click();
      await expect.poll(()=>page.locator('#theme-status').textContent()).toContain('已写入工作稿');
      expect(await page.locator('#review button[type=submit]').isDisabled()).toBe(true);
      const saved = JSON.parse(await readFile(draftPath,'utf8'));
      expect(saved.settings.background).toBe('#c0ffee');
      await page.locator('#render-start').fill('8');
      await page.locator('#render-end').fill('12');
      await page.locator('#render button[type=submit]').click();
      await expect.poll(()=>page.locator('#render-status').textContent(),{timeout:20_000}).toContain('已完成');
      await expect.poll(()=>page.locator('#active-build').textContent()).not.toBe(second);
      await expect.poll(()=>picture.getAttribute('data-frame')).toBe('8');
      await expect.poll(()=>page.locator('#review button[type=submit]').isEnabled()).toBe(true);
      expect(await page.locator('#review-records li').count()).toBe(0);
    } finally {
      await browser.close();
    }
  } finally {
    lines.close();
    const exited = new Promise<void>(resolve=>{
      if (child.exitCode!==null || child.signalCode!==null) resolve();
      else child.once('close',()=>resolve());
    });
    child.stdin.end();
    await exited;
    await rm(project,{recursive:true,force:true});
  }
}, 120_000);

test.each(['narration','mixed'] as const)('%s uses the media clock for a clipped build and ignores detached players', async mode => {
  const workspace = await mkdtemp(join(tmpdir(),'vkf-narration-preview-'));
  const setup = `
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path('tests/python').resolve()))
from factories import make_audio_project
from music_fixtures import music_transition_project
from vkf.project.edit import read_draft, save_draft
from vkf.build.models import BuildOptions
from vkf.build.run import run_build
from vkf.model.common import FrameRange
from vkf.web.server import start_preview
mixed = sys.argv[2] == 'mixed'
root = Path(sys.argv[1]) / 'film'
project = music_transition_project(root)[0] if mixed else make_audio_project(root)
span = FrameRange(start_frame=1, end_frame=4 if mixed else 5)
first = run_build(project, BuildOptions(range=span))
second = run_build(project, BuildOptions(range=span, draft=True))
variants = []
if mixed:
    variants.append(dict(id=second.build_id, theme='warm-paper', color='#f5eddf'))
    for theme, color in [('clear-diagram', None), ('warm-paper', '#E8F0F8')]:
        draft = read_draft(project)
        film = json.loads(draft.bytes)
        settings = film['settings']
        settings['themeId'] = theme
        if color is not None:
            settings['background'] = color
        save_draft(project, draft.sha256, json.dumps(film).encode())
        build = run_build(project, BuildOptions(range=span))
        variants.append(dict(id=build.build_id, theme=theme, color=color or '#ffffff'))
server = start_preview(project)
print(json.dumps(dict(url=server.url, first=first.build_id, second=second.build_id, variants=variants)), flush=True)
try:
    sys.stdin.read()
finally:
    server.close()
`;
  const child = spawn('uv',['run','--locked','--no-sync','python','-c',setup,workspace,mode],{stdio:['pipe','pipe','pipe']});
  let errors='';
  child.stderr.setEncoding('utf8').on('data',chunk=>{errors+=chunk;});
  const lines=createInterface({input:child.stdout});
  try {
    const {url,first,second,variants}=await new Promise<{
      url:string;first:string;second:string;variants:{id:string;theme:string;color:string}[];
    }>((resolve,reject)=>{
      child.once('error',reject);
      child.once('exit',code=>reject(new Error(`Preview exited ${code}\n${errors}`)));
      lines.once('line',line=>{
        try { resolve(JSON.parse(line)); } catch (error) { reject(error); }
      });
    });
    const browser=await chromium.launch();
    try {
      const page=await browser.newPage({viewport:{width:960,height:900}});
      await page.addInitScript(()=>{
        const players:HTMLAudioElement[]=[];
        const Constructor=window.Audio;
        Object.defineProperty(window,'Audio',{value:function(src?:string) {
          const player=new Constructor(src);
          players.push(player);
          return player;
        }});
        Object.assign(window,{vkfTestPlayers:players});
      });
      await page.goto(url);
      if (mode==='mixed') {
        const response=await page.request.get(url+'api/build/'+second);
        expect(response.ok(), await response.text()).toBe(true);
        await page.locator('#build').selectOption(second);
        await expect.poll(async()=>({id:await page.locator('#active-build').textContent(),
          notice:await page.locator('#notice').textContent()}),{timeout:6000}).toEqual({id:second,notice:''});
      }
      const frame=page.locator('#frame-label');
      const play=page.locator('#play');
      await expect.poll(async()=>({frame:await frame.textContent(),notice:await page.locator('#notice').textContent()}),{timeout:10_000})
        .toMatchObject({frame:'1',notice:''});
      expect(await page.locator('#range').textContent()).toContain(mode==='mixed' ? '混音时钟' : '旁白时钟');
      await play.click();
      await expect.poll(()=>frame.textContent()).toBe(mode==='mixed' ? '3' : '4');
      await expect.poll(()=>play.textContent()).toBe('播放');
      await page.locator('#frame').fill('2');
      const actual=await page.evaluate(()=>{
        const players=Reflect.get(window,'vkfTestPlayers') as HTMLAudioElement[];
        return players.at(-1)!.currentTime;
      });
      expect(actual).toBeCloseTo(1/30);
      expect(await frame.textContent()).toBe('2');

      await page.locator('#build').selectOption(first);
      await expect.poll(()=>page.locator('#active-build').textContent(),{timeout:10_000}).toBe(first);
      await page.evaluate(()=>{
        const players=Reflect.get(window,'vkfTestPlayers') as HTMLAudioElement[];
        players[0].dispatchEvent(new Event('ended'));
        players[0].dispatchEvent(new Event('loadedmetadata'));
        players.at(-1)!.play=()=>Promise.reject(new DOMException('Test rejection','NotAllowedError'));
      });
      expect(await frame.textContent()).toBe('1');
      await play.click();
      await expect.poll(()=>play.textContent()).toBe('播放');
      expect(await frame.textContent()).toBe('1');

      const target=process.env.VKF_VERIFY_EVIDENCE;
      if (mode==='mixed') {
        const appearances=target ? join(target,'music-appearances') : undefined;
        if (appearances) await mkdir(appearances);
        const checks=[];
        for (const {id,theme,color} of variants) {
          await page.locator('#build').selectOption(id);
          await expect.poll(async()=>({id:await page.locator('#active-build').textContent(),
            notice:await page.locator('#notice').textContent()}),{timeout:15_000}).toEqual({id,notice:''});
          const route=url+'api/build/'+id;
          const response=await page.request.get(route);
          const built=await response.json() as {audioMode:string;audio:{sha256:string};layout:{diagnostics:unknown[]}};
          expect(built.audioMode).toBe('mixed');
          expect(built.layout.diagnostics).toEqual([]);
          const full=await page.request.get(route+'/audio');
          const wav=await full.body();
          expect(wav.readUInt16LE(22)).toBe(2);
          expect(createHash('sha256').update(wav).digest('hex')).toBe(built.audio.sha256);
          const slice=await page.request.get(route+'/audio',{headers:{Range:'bytes=0-43'}});
          expect(slice.status()).toBe(206);
          expect(await slice.body()).toEqual(wav.subarray(0,44));
          await page.locator('#frame').fill('2');
          const picture=page.locator('#scene img');
          await expect.poll(()=>picture.getAttribute('data-frame')).toBe('2');
          await expect.poll(()=>page.evaluate(()=>{
            const players=Reflect.get(window,'vkfTestPlayers') as HTMLAudioElement[];
            return players.at(-1)?.readyState;
          })).toBeGreaterThan(0);
          for (const width of [390,1280]) {
            await page.setViewportSize({width,height:900});
            expect((await picture.boundingBox())?.width).toBeCloseTo(width);
            if (appearances) {
              const file=`${theme}-${color.slice(1)}-${width}.png`;
              const png=await picture.screenshot({path:join(appearances,file)});
              checks.push({file,theme,color,width,frame:2,buildId:id,audioSha256:built.audio.sha256,
                sha256:createHash('sha256').update(png).digest('hex')});
            }
          }
        }
        if (appearances) await writeFile(join(appearances,'index.json'),JSON.stringify({checks},null,2));
        const damaged=variants.at(-1)!.id;
        const wav=join(workspace,'film','builds',damaged,'mix.wav');
        await writeFile(wav,Buffer.concat([await readFile(wav),Buffer.from('damaged')]));
        expect((await page.request.get(url+'api/build/'+damaged+'/audio')).ok()).toBe(false);
        return;
      }
      const appearances=target ? join(target,'audio-appearances') : undefined;
      if (appearances) await mkdir(appearances);
      const checks=[];
      await page.locator('#build').selectOption(second);
      await expect.poll(()=>page.locator('#active-build').textContent(),{timeout:10_000}).toBe(second);
      for (const [theme,color] of [
        ['clear-diagram','#ffffff'], ['warm-paper','#f5eddf'], ['warm-paper','#c0ffee'],
      ]) {
        await page.locator('#theme').selectOption(theme);
        if (color==='#c0ffee') await page.locator('#background').fill(color);
        const scene=page.locator('#scene svg');
        await expect.poll(()=>scene.locator(`[fill="${color}"]`).count()).toBeGreaterThan(0);
        await expect.poll(()=>scene.locator('#vkf-caption').textContent()).toBe('两个圆片');
        for (const width of [390,1280]) {
          await page.setViewportSize({width,height:900});
          expect((await scene.boundingBox())?.width).toBeCloseTo(width);
          expect(await checkLayout(page)).toEqual([]);
          if (appearances) {
            const file=`${theme}-${color.slice(1)}-${width}.png`;
            const png=await page.locator('#scene').screenshot({path:join(appearances,file)});
            checks.push({file,theme,color,width,frame:1,sha256:createHash('sha256').update(png).digest('hex')});
          }
        }
      }
      await page.locator('#subtitles').uncheck();
      await expect.poll(()=>page.locator('#scene #vkf-caption').count()).toBe(0);
      if (appearances) await writeFile(join(appearances,'index.json'),JSON.stringify({buildId:second,checks},null,2));
    } finally { await browser.close(); }
  } finally {
    lines.close();
    child.stdin.end();
    if (child.exitCode===null) await new Promise<void>(resolve=>child.once('exit',()=>resolve()));
    await rm(workspace,{recursive:true,force:true});
  }
},90_000);

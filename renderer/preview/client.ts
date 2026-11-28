import type { BuildView as PreviewBuild, DraftView, FrameRange, PreviewState, ReviewRecord, Settings, SourceRef } from '../../contracts/types.js';
import { sourceRangeError } from './source-range.js';
import { evaluateScene } from '../scene/state.js';
import { bindScene, captionUsesAlternateFont, renderSvg, sceneAssetUrlPath } from '../scene/svg.js';

const get = <T extends HTMLElement = HTMLElement>(id:string) => document.getElementById(id) as T;
const select = (id:string)=>get<HTMLSelectElement>(id);
const input = (id:string)=>get<HTMLInputElement>(id);
const button = (id:string)=>get<HTMLButtonElement>(id);
const text = (id:string,value:string)=>{get(id).textContent=value;};
const frameInput = input('frame');
const buildSelect = select('build');
const compareSelect = select('compare');
const play = button('play');
const background = input('background');
const themeControl = select('theme');
const reviewFields = get<HTMLFieldSetElement>('review-fields');
const rangeLabel = ({startFrame,endFrame}:FrameRange)=>`[${startFrame}, ${endFrame})`;
const inside = ({startFrame,endFrame}:FrameRange,frame:number)=>frame>=startFrame && frame<endFrame;
const reviewKinds = {content:'内容',visual:'视觉',av:'音画'};
const themeNames = {'warm-paper':'暖纸','clear-diagram':'清晰图解',midnight:'深色'};
const notice = (message:string)=>text('notice',message);
const errorText = (error:unknown)=>error instanceof Error?error.message:String(error);
const buildUrl = (id:string)=>'/api/build/'+encodeURIComponent(id);
const resourceBase = (id:string)=>new URL(buildUrl(id)+'/resource/',location.origin).href;
const options = (element:HTMLSelectElement,items:HTMLOptionElement[])=>element.replaceChildren(...items);

let working:PreviewState;
let active:PreviewBuild|undefined;
let comparison:PreviewBuild|undefined;
let selection = 0;
let comparisonSelection = 0;
let stateRequest = 0;
let sourceRequest = 0;
let frame = 0;
let playing = false;
let animation = 0;
let clockStart = 0;
let clockOffset = 0;
let narration:HTMLAudioElement|undefined;
let playAttempt = 0;
type PreviewStyle = Pick<Settings,'themeId'|'background'|'subtitles'>;
let localStyle:{settings:PreviewStyle;draft?:DraftView;applied?:boolean}|undefined;
let savingStyle = false;
let savingReview = false;
let primarySeek:ReturnType<typeof viewport>|undefined;
let secondarySeek:ReturnType<typeof viewport>|undefined;
let refs:SourceRef[] = [];
let primaryGeneration = 0;
let verifiedFrame:number|undefined;
let verifiedStyle = false;

async function json<T>(url:string,init?:RequestInit):Promise<T> {
  const response = await fetch(url,init);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.result?.errors?.map((e:{code:string;message:string})=>`${e.code} ${e.message}`).join(' · ') || `HTTP ${response.status}`);
  return payload as T;
}

function post<T>(path:string,body:unknown) {
  return json<T>(path,{method:'POST',headers:{'Content-Type':'application/json','X-VKF-Token':working.token},body:JSON.stringify(body)});
}

const temporaryPicture = () => Boolean(localStyle);

function viewport(id:string,build:PreviewBuild,generation:number,isCurrent:()=>boolean,temporary=false) {
  const old = get(id);
  const view = document.createElement('div');
  view.id = old.id;
  old.replaceWith(view);
  const primary=id==='scene';
  const settings=localStyle?.settings ?? build.film.settings;
  const theme={...build.themes[settings.themeId],background:settings.background??build.themes[settings.themeId].background};
  const paths=settings.themeId===build.film.settings.themeId ? theme.fontPaths.map(sceneAssetUrlPath)
    : theme.fontPaths.map((_, index)=>buildUrl(build.buildId)+'/theme-font/'+settings.themeId+'/'+index);
  const packet={...build.packet,theme,subtitles:settings.subtitles};
  const seek = temporary ? bindScene({paths,width:packet.width,height:packet.height,
    container:view,assetBase:resourceBase(build.buildId),fontFamily:`VKFPrimary${generation}`,
    cues:packet.subtitles.burnIn ? packet.cues : undefined,alternateCaptionFont:captionUsesAlternateFont(theme)},
    target=>renderSvg(evaluateScene(packet,target),theme,packet))
    : async (target:number)=>{
      const image = new Image();
      image.alt = '渲染帧 '+target;
      image.dataset.frame = String(target);
      image.src = buildUrl(build.buildId)+'/frame/'+target;
      await image.decode();
      if (isCurrent()) view.replaceChildren(image);
    };
  let queued:number|undefined;
  let drawing = false;
  return async (target:number) => {
    if (!inside(build.range,target)) { view.hidden=true; return; }
    view.hidden=false;
    queued=target;
    if (drawing) return;
    drawing=true;
    try {
      while (queued!==undefined && isCurrent()) {
        const next = queued;
        queued=undefined;
        await seek(next);
        if (primary && isCurrent()) {
          if (temporary) verifiedStyle=true;
          else verifiedFrame=next;
          updateControls();
        }
      }
    } catch (error) {
      if (isCurrent()) {
        view.replaceChildren();
        if (primary) {
          verifiedFrame=undefined;
          verifiedStyle=false;
          stop(false);
          updateControls();
          notice('画面资源不可验证 · '+errorText(error));
        } else text('comparison-status','对照画面资源不可验证 · '+errorText(error));
      }
    } finally { drawing=false; }
  };
}

function resetPrimary() {
  if (!active) return;
  const generation=++primaryGeneration;
  verifiedFrame=undefined;
  verifiedStyle=false;
  const selected=selection;
  primarySeek=viewport('scene',active,generation,()=>generation===primaryGeneration && selected===selection,temporaryPicture());
}

function updateStatus() {
  const {input:current} = working;
  text('input-status','value' in current ? '工作稿完整输入指纹 '+current.value.revisionId
    : '资源不可验证 · '+current.errors.map(issue=>`${issue.code} ${issue.path}`).join(' · '));
  const delivery = working.currentExport;
  const deliveryLabel = {
    current:'正式交付匹配当前输入',
    historical:'已选定历史交付',
    unverifiable:'交付或当前输入不可验证',
    none:'暂无选定的正式交付。',
  };
  text('export-status',deliveryLabel[delivery.state]+(delivery.pointer ? ' · '+delivery.pointer.buildId : ''));
  if (active) {
    const state = 'errors' in current?'资源不可验证':current.value.revisionId===active.revisionId?'匹配工作稿':'历史输入';
    text('build-status',state+(active.draft?' · 粗预览':''));
    text('revision','冻结输入指纹 '+active.revisionId);
  }
}

async function refreshState(prefer?:{buildId:string;revisionId:string}) {
  const request = ++stateRequest;
  const selectionAtRequest = selection;
  const state = await json<PreviewState>('/api/state');
  if (request!==stateRequest) return;
  working=state;
  const previous = buildSelect.value;
  const compare = compareSelect.value;
  const label = (build:PreviewState['builds'][number])=>`${build.startedAt.slice(0,19).replace('T',' ')} UTC  ${rangeLabel(build.range)}  ${build.buildId.slice(-8)}`;
  options(buildSelect,[new Option('选择构建',''),...state.builds.map(build=>new Option(label(build),build.buildId))]);
  options(compareSelect,[new Option('关闭对照',''),...state.builds.map(build=>new Option(label(build),build.buildId))]);
  const exists = (identity:{buildId:string;revisionId:string})=>state.builds.some(build=>build.buildId===identity.buildId && build.revisionId===identity.revisionId);
  buildSelect.value = previous;
  compareSelect.value = compare;
  updateStatus();
  updateControls();
  if (selectionAtRequest!==selection) return;
  const next = prefer && exists(prefer) ? prefer.buildId
    : buildSelect.value || state.builds[0]?.buildId || '';
  if (next!==previous) {
    buildSelect.value=next;
    await loadBuild();
  }
}

async function loadBuild() {
  stop(false);
  if (narration) {
    const previous=narration;
    narration=undefined;
    previous.removeAttribute('src');
    previous.load();
  }
  const request = ++selection;
  const chosen = working.builds.find(build=>build.buildId===buildSelect.value);
  active=undefined;
  localStyle=undefined;
  primarySeek=undefined;
  verifiedFrame=undefined;
  verifiedStyle=false;
  // Detach the previous viewport so an outstanding seek cannot update the new selection.
  get('scene').replaceWith(Object.assign(document.createElement('div'),{id:'scene'}));
  text('active-build','');
  text('build-status','');
  text('revision','');
  text('range','');
  text('gate','');
  get('review-records').replaceChildren();
  get('layout').replaceChildren();
  get('overlaps').replaceChildren();

  options(select('sources'),[]);
  text('source-location','');
  text('source-text','选择引文以查看冻结的来源片段。');
  text('frame-label','—');
  showComparison();
  updateControls();
  if (!chosen) return;
  try {
    const build = await json<PreviewBuild>(buildUrl(chosen.buildId));
    if (request!==selection || build.buildId!==chosen.buildId || build.revisionId!==chosen.revisionId) return;
    active=build;
    if (build.audioMode!=='silent') {
      const player=new Audio(buildUrl(build.buildId)+'/audio');
      player.preload='metadata';
      player.onended=()=>{
        if (narration!==player || active!==build || !playing) return;
        stop(false);
        showFrame(build.range.endFrame-1);
      };
      player.onerror=()=>{
        if (narration!==player || active!==build) return;
        stop(false);
        notice('无法读取此构建的音轨。');
      };
      narration=player;
    }
    frameInput.min=String(build.range.startFrame);
    frameInput.max=String(build.range.endFrame-1);
    input('subtitles').checked=build.film.settings.subtitles.burnIn;
    options(themeControl,Object.keys(themeNames).filter(id=>Object.hasOwn(build.themes,id))
      .map(id=>new Option(themeNames[id as Settings['themeId']],id)));
    themeControl.value=build.film.settings.themeId;
    background.value=pickerColor(build.packet.theme.background);
    resetPrimary();
    options(select('shots'),[
      new Option('跳到镜头',''),
      ...build.packet.shots.filter(shot=>shot.endFrame>build.range.startFrame && shot.transitionStartFrame<build.range.endFrame).map(shot=>{
        const purpose=build.film.shots.find(item=>item.id===shot.id)?.purpose;
        return new Option(`${shot.id} · ${purpose??''}`,String(Math.max(shot.transitionStartFrame,build.range.startFrame)));
      }),
    ]);
    options(select('keyframes'),[new Option('跳到关键帧',''),...build.layout.sampledFrames.map(n=>new Option('帧 '+n,String(n)))]);
    get('layout').replaceChildren(...(build.layout.diagnostics.length?build.layout.diagnostics:['无布局发现']).map(finding=>{
      const row=document.createElement('li');
      row.textContent=typeof finding==='string'?finding:JSON.stringify(finding);
      return row;
    }));
    renderEvidence(build);
    renderReviews(build);
    setReviewRange(build.range.startFrame,build.range.startFrame+1);
    for (const id of ['review-start','review-end']) {
      input(id).min=String(build.range.startFrame+(id==='review-end'?1:0));
      input(id).max=String(build.range.endFrame-(id==='review-start'?1:0));
    }
    get<HTMLTextAreaElement>('review-notes').value='';
    renderReviewFields();
    const clock={silent:'静音时钟',narration:'旁白时钟',mixed:'混音时钟'}[build.audioMode];
    text('range',`全局帧 ${rangeLabel(build.range)} · ${build.packet.fps} fps · ${clock}`);
    updateStatus();
    updateControls();
    showFrame(build.range.startFrame);
    text('active-build',build.buildId);
  } catch (error) { if (request===selection) notice(errorText(error)); }
}

async function loadComparison() {
  const request = ++comparisonSelection;
  const chosen = working.builds.find(build=>build.buildId===compareSelect.value);
  comparison=undefined;
  secondarySeek=undefined;
  get('compare-scene').replaceWith(Object.assign(document.createElement('div'),{id:'compare-scene'}));
  get('comparison').hidden=!chosen;
  get('screens').classList.toggle('compare',Boolean(chosen));
  text('comparison-build','');
  text('comparison-status',chosen?'正在读取冻结输入…':'');
  if (!chosen) return;
  try {
    const build=await json<PreviewBuild>(buildUrl(chosen.buildId));
    if (request!==comparisonSelection || build.buildId!==chosen.buildId || build.revisionId!==chosen.revisionId) return;
    comparison=build;
    secondarySeek=viewport('compare-scene',build,request,()=>request===comparisonSelection);
    text('comparison-build',build.buildId);
    showComparison();
  } catch (error) { if (request===comparisonSelection) text('comparison-status',errorText(error)); }
}

function showComparison() {
  if (!comparison) return;
  const matching=active && inside(comparison.range,frame);
  text('comparison-status',`冻结范围 ${rangeLabel(comparison.range)} · ${matching?'同一全局帧 '+frame:'当前帧在对照范围外'}`);
  if (matching) void secondarySeek?.(frame);
  else get('compare-scene').hidden=true;
}

function showFrame(next:number) {
  if (!active || !inside(active.range,next)) return;
  frame=next;
  frameInput.value=String(frame);
  text('frame-label',String(frame));
  updateControls();
  void primarySeek?.(frame);
  showComparison();
}

function stop(update=true) {
  const wasPlaying=playing;
  playing=false;
  playAttempt++;
  narration?.pause();
  cancelAnimationFrame(animation);
  play.textContent='播放';
  if (active) updateControls();
  if (update && wasPlaying) updateClockFrame();
}

function updateClockFrame() {
  if (!active) return;
  const {range,packet}=active;
  const elapsed=narration?.currentTime ?? (clockOffset+(performance.now()-clockStart)/1000);
  const next=range.startFrame+Math.floor(elapsed*packet.fps);
  const bounded=Math.min(range.endFrame-1,Math.max(range.startFrame,next));
  if (bounded!==frame) showFrame(bounded);
  if (next>=range.endFrame) stop(false);
}

function tick() {
  if (!playing) return;
  updateClockFrame();
  if (playing) animation=requestAnimationFrame(tick);
}

async function togglePlay() {
  const build=active;
  if (!build) return;
  if (playing) { stop(); return; }
  if (frame===build.range.endFrame-1) jump(build.range.startFrame);
  clockStart=performance.now();
  clockOffset=(frame-build.range.startFrame)/build.packet.fps;
  playing=true;
  const player=narration;
  const attempt=++playAttempt;
  play.textContent='暂停';
  updateControls();
  if (player) {
    try {
      player.currentTime=clockOffset;
      await player.play();
    } catch (error) {
      if (playAttempt===attempt && narration===player) {
        stop(false);
        notice(errorText(error));
      }
      return;
    }
    if (playAttempt!==attempt || narration!==player) return;
  }
  tick();
}

function jump(target:number) {
  if (!active || !inside(active.range,target)) return;
  stop(false);
  if (narration) narration.currentTime=(target-active.range.startFrame)/active.packet.fps;
  showFrame(target);
}

function renderEvidence(build:PreviewBuild) {
  const unique=new Map(build.film.units.flatMap(unit=>unit.sourceRefs).concat(build.film.entities.flatMap(entity=>entity.sourceRefs))
    .map(ref=>[JSON.stringify(ref),ref]));
  refs=[...unique.values()];
  options(select('sources'),[new Option(refs.length?'选择引文':'无来源引文',''),...refs.map((ref,i)=>
    new Option(`${ref.heading.join(' › ')||ref.sourceId} · ${ref.startOffset}–${ref.endOffset}`,String(i)))]);
}

async function readSource() {
  const chosen=select('sources').value;
  const ref=chosen===''?undefined:refs[Number(chosen)];
  const build=active;
  const request=++sourceRequest;
  const selected=selection;
  text('source-location','');
  text('source-text','选择引文以查看冻结的来源片段。');
  if (!ref || !build) return;
  const source=build.film.sources.find(source=>source.id===ref.sourceId && source.sha256===ref.sha256);
  if (!source) { text('source-text','来源指纹与冻结输入不符。'); return; }
  const matches=()=>request===sourceRequest && selected===selection;
  try {
    const response=await fetch(resourceBase(build.buildId)+sceneAssetUrlPath(source.snapshotPath));
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    if (response.headers.get('X-VKF-Build')!==build.buildId || response.headers.get('X-VKF-Revision')!==build.revisionId) {
      throw new Error('来源响应与所选构建不符。');
    }
    // Response.text excludes a leading UTF-8 BOM, matching import and freezing.
    const contents=await response.text();
    if (!matches()) return;
    text('source-location',`${ref.heading.join(' › ')} · 字符 ${ref.startOffset}–${ref.endOffset} · SHA-256 ${ref.sha256}`);
    const invalid=sourceRangeError(ref,contents);
    if (invalid) throw new Error('引用区间无效 · '+invalid);
    text('source-text',contents.slice(ref.startOffset,ref.endOffset));
  } catch (error) { if (matches()) text('source-text','来源不可验证 · '+errorText(error)); }
}

function renderReviews(build:PreviewBuild) {
  const {blockingIssues,coveredRanges}=build.reviewStatus;
  text('gate',blockingIssues.length
    ? blockingIssues.map(issue=>`${issue.message} (${issue.ids.join(', ')})`).join(' · ')
    : '审阅覆盖 '+coveredRanges.map(rangeLabel).join('、')+'。');
  const overlapPairs=build.overlapKeys;
  get('review-records').replaceChildren(...build.reviews.map(review=>{
    const item=document.createElement('li');
    const reasons=overlapPairs.flatMap(pair=>{
      const reason=review.overlapReasons?.[pair];
      return reason?[`遮挡 ${(JSON.parse(pair) as string[]).join(' / ')} — ${reason}`]:[];
    });
    item.textContent=[`${reviewKinds[review.kind]} ${rangeLabel(review.range)} · ${review.decision==='pass'?'通过':'待修正'} · ${review.reviewer} · ${review.notes}`,...reasons].join(' · ');
    return item;
  }));
}

function setReviewRange(start:number,end:number) {
  input('review-start').value=String(start);
  input('review-end').value=String(end);
  renderReviewFields();
}

function renderReviewFields() {
  if (!active) return;
  const kind=select('review-kind').value;
  const overlaps=get('overlaps');
  const show=kind==='visual' && select('decision').value==='pass';
  if (show && !overlaps.children.length) {
    overlaps.replaceChildren(...active.overlapKeys.map(key=>{
      const label=document.createElement('label');
      label.textContent='有意遮挡理由 · '+(JSON.parse(key) as string[]).join(' / ');
      const field=document.createElement('input');
      field.dataset.overlap=key;
      field.required=true;
      label.append(field);
      return label;
    }));
  }
  overlaps.hidden=!show;
  overlaps.querySelectorAll('input').forEach(field=>field.disabled=!show);
}

function updateControls() {
  play.disabled=frameInput.disabled=select('shots').disabled=select('keyframes').disabled=!active;
  select('sources').disabled=!active || !refs.length;
  themeControl.disabled=background.disabled=input('subtitles').disabled=!active || savingStyle;
  button('cancel').disabled=!localStyle || savingStyle;
  button('apply').disabled=!localStyle?.draft || Boolean(localStyle.applied) || !verifiedStyle || savingStyle;
  reviewFields.disabled=!active || temporaryPicture() || verifiedFrame!==frame || playing || savingReview;
  text('theme-status',localStyle?.applied?'已写入工作稿。重新构建后可审阅此样式。'
    :active && temporaryPicture()?'当前为临时预览。恢复渲染画面后可审阅。':'');
}

async function applyStyle() {
  const style=localStyle;
  const draft=style?.draft;
  if (!style || !draft || !verifiedStyle) return;
  savingStyle=true;
  updateControls();
  try {
    await post('/api/draft',{expectedDraftHash:draft.draftHash,film:{...draft.film,settings:{...draft.film.settings,...style.settings}}});
    if (localStyle===style) style.applied=true;
    await refreshState();
  } catch (error) { if (localStyle===style) notice(errorText(error)); }
  finally { savingStyle=false;updateControls(); }
}

async function submitReview() {
  const build=active;
  if (!build || temporaryPicture() || verifiedFrame!==frame || playing) return;
  const selected=selection;
  const kind=select('review-kind').value as ReviewRecord['kind'];
  const decision=select('decision').value as ReviewRecord['decision'];
  const overlapReasons=Object.fromEntries([...get('overlaps').querySelectorAll<HTMLInputElement>('input:not(:disabled)')].map(field=>[field.dataset.overlap!,field.value.trim()]));
  const range={startFrame:Number(input('review-start').value),endFrame:Number(input('review-end').value)};
  const av=kind==='av' && build.audioMode!=='silent';
  const samplesPerFrame=build.audio.sampleRate/build.packet.fps;
  const phraseIds=av ? build.packet.cues.filter(cue=>cue.startSample<range.endFrame*samplesPerFrame
    && cue.endSample>range.startFrame*samplesPerFrame).map(cue=>cue.phraseId) : [];
  savingReview=true;
  updateControls();
  try {
    const response=await post<PreviewBuild>('/api/reviews',{
      buildId:build.buildId,revisionId:build.revisionId,kind,decision,
      range,entityIds:[],phraseIds,
      ...(av ? {audioSha256:build.audio.sha256} : {}),
      notes:get<HTMLTextAreaElement>('review-notes').value,overlapReasons,
      reviewer:input('reviewer').value.trim(),reviewedAt:new Date().toISOString(),
    });
    if (selected===selection && response.buildId===build.buildId && response.revisionId===build.revisionId) {
      renderReviews(response);
      notice('已保存所选构建的审阅。');
    }
  } catch (error) { if (selected===selection) notice(errorText(error)); }
  finally { savingReview=false;updateControls(); }
}

async function submitBuild(form:HTMLFormElement) {
  const start=input('render-start').value,end=input('render-end').value;
  const status=(message:string)=>text('render-status',message);
  if ((start==='')!==(end==='')) { status('请同时填写起始帧和结束帧。'); return; }
  const selected=selection;
  const submit=form.querySelector('button')!;
  submit.disabled=true;
  status('正在构建…');
  try {
    const built=await post<{buildId:string;revisionId:string}>('/api/build',{
      range:start===''?undefined:{startFrame:Number(start),endFrame:Number(end)},draft:input('render-draft').checked,
    });
    status('已完成 · '+built.buildId);
    await refreshState(selected===selection?built:undefined);
  } catch (error) { status(errorText(error)); }
  finally { submit.disabled=false; }
}

buildSelect.onchange=()=>{notice('');void loadBuild();};
compareSelect.onchange=()=>void loadComparison();
button('refresh').onclick=()=>{
  notice('');
  const selected=selection;
  void refreshState().then(()=>{
    if (selected===selection && !localStyle && !savingReview && active) return loadBuild();
  }).catch(error=>notice(errorText(error)));
};
play.onclick=togglePlay;
frameInput.oninput=()=>jump(Number(frameInput.value));
for (const id of ['shots','keyframes']) select(id).onchange=()=>{
  const control=select(id);
  if (control.value!=='') jump(Number(control.value));
  control.value='';
};
input('subtitles').onchange=()=>{
  if (active) previewStyle({subtitles:{...active.film.settings.subtitles,burnIn:input('subtitles').checked}});
};
select('sources').onchange=()=>void readSource();
const pickerColor = (color:string)=>/^#[\da-f]{6}$/i.test(color)?color:'#ffffff';

function previewStyle(patch:Partial<PreviewStyle>) {
  if (!active) return;
  stop();
  if (!localStyle) {
    const draft=working.draft.ok && working.input.ok &&
      working.draft.value.draftHash===working.input.value.draftHash && working.input.value.revisionId===active.revisionId
      ? working.draft.value:undefined;
    const {themeId,background,subtitles}=active.film.settings;
    localStyle={settings:{themeId,background,subtitles},draft};
  }
  Object.assign(localStyle.settings,patch);
  background.value=pickerColor(localStyle.settings.background??active.themes[localStyle.settings.themeId].background);
  resetPrimary();
  showFrame(frame);
}

background.oninput=()=>previewStyle({background:background.value});
themeControl.onchange=()=>previewStyle({themeId:themeControl.value as Settings['themeId']});
button('cancel').onclick=()=>{
  if (!active) return;
  localStyle=undefined;
  themeControl.value=active.film.settings.themeId;
  input('subtitles').checked=active.film.settings.subtitles.burnIn;
  background.value=pickerColor(active.packet.theme.background);
  resetPrimary();
  showFrame(frame);
};
button('apply').onclick=()=>void applyStyle();
for (const id of ['review-kind','decision','review-start','review-end']) get(id).onchange=renderReviewFields;
button('review-frame').onclick=()=>setReviewRange(frame,frame+1);
button('review-range').onclick=()=>{if (active) setReviewRange(active.range.startFrame,active.range.endFrame);};
get<HTMLFormElement>('review').onsubmit=event=>{event.preventDefault();void submitReview();};
get<HTMLFormElement>('render').onsubmit=event=>{event.preventDefault();void submitBuild(get('render'));};
void refreshState().catch(error=>notice(errorText(error)));

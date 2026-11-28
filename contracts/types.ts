// Generated from the VKF JSON Schemas. Run npm run contracts:generate.

/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "GeometryProperty".
 */
export type GeometryProperty = "x" | "y" | "width" | "height" | "scale" | "rotation" | "opacity";
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "TimeRef".
 */
export type TimeRef = PhraseTimeRef | SegmentTimeRef;
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "JsonData".
 */
export type JsonData =
  | boolean
  | number
  | string
  | JsonData[]
  | {
      [k: string]: JsonData;
    }
  | null;
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Segment".
 */
export type Segment = SpeechSegment | SilenceSegment;
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "DeliveryStatus".
 */
export type DeliveryStatus = "current" | "historical" | "unverifiable" | "none";
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ReviewKind".
 */
export type ReviewKind = "content" | "visual" | "av";
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "AdapterError".
 */
export type AdapterError = "unsupported" | "authentication" | "not-submitted" | "failed" | "unknown" | "invalid";
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "StageName".
 */
export type StageName = "timeline" | "layout" | "frames" | "silence" | "audio" | "encode" | "checks";

export interface VkfContracts {
  film: Film;
  "music-request": MusicRequest;
  "music-result": MusicResult;
  preview: BuildView;
  review: ReviewFile;
  "scene-packet": ScenePacket;
  "speech-plugin-request": PluginRequest;
  "speech-plugin-result": PluginResult;
  "worker-result": WorkerResult;
  worker: WorkerRequest;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Film".
 */
export interface Film {
  actions: Action[];
  entities: Entity[];
  projectId: string;
  schemaVersion: 2;
  segments: Segment[];
  settings: Settings;
  shots: Shot[];
  sources: Source[];
  tracks: (BgmTrack | SfxTrack)[];
  units: Unit[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Action".
 */
export interface Action {
  durationFrames?: number;
  easing: "linear" | "ease-in-out";
  entityId: string;
  from: number;
  id: string;
  property: GeometryProperty;
  sfxAssetPath?: string;
  start: TimeRef;
  to: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "PhraseTimeRef".
 */
export interface PhraseTimeRef {
  edge: "start" | "end";
  kind: "phrase";
  offsetFrames: number;
  phraseId: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SegmentTimeRef".
 */
export interface SegmentTimeRef {
  edge: "start" | "audioEnd" | "end";
  kind: "segment";
  offsetFrames: number;
  segmentId: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Entity".
 */
export interface Entity {
  assetPath?: string;
  data: {
    [k: string]: JsonData;
  };
  drawingPath?: string;
  geometry: Geometry;
  id: string;
  layer: number;
  parentId?: string;
  semanticRole: string;
  sourceRefs: SourceRef[];
  space: "world" | "screen";
  type: "text" | "rect" | "path" | "image" | "group" | "connector";
  visible: Visibility;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Geometry".
 */
export interface Geometry {
  height: number;
  opacity: number;
  rotation: number;
  scale: number;
  width: number;
  x: number;
  y: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SourceRef".
 */
export interface SourceRef {
  endOffset: number;
  heading: string[];
  sha256: string;
  sourceId: string;
  startOffset: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Visibility".
 */
export interface Visibility {
  end: TimeRef;
  start: TimeRef;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SpeechSegment".
 */
export interface SpeechSegment {
  id: string;
  kind: "speech";
  phrases: Phrase[];
  recording?: NarrationBinding;
  trailingHoldFrames: number;
  unitRefs: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Phrase".
 */
export interface Phrase {
  critical: boolean;
  displayText: string;
  id: string;
  speechText: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "NarrationBinding".
 */
export interface NarrationBinding {
  anchors?: AnchorEvidence;
  audio: AudioAsset;
  phraseContentSha256: string;
  phraseIds: string[];
  segmentId: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "AnchorEvidence".
 */
export interface AnchorEvidence {
  audioSha256: string;
  items: PhraseAnchor[];
  phraseContentSha256: string;
  provenance: AssetRef;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "PhraseAnchor".
 */
export interface PhraseAnchor {
  endSample: number;
  phraseId: string;
  startSample: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "AssetRef".
 */
export interface AssetRef {
  path: string;
  sha256: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "AudioAsset".
 */
export interface AudioAsset {
  channels: number;
  path: string;
  sampleRate: number;
  sha256: string;
  totalSamples: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SilenceSegment".
 */
export interface SilenceSegment {
  durationFrames: number;
  id: string;
  kind: "silence";
  unitRefs: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Settings".
 */
export interface Settings {
  background?: string;
  fps: 30;
  height: number;
  language: "zh-CN";
  showSources: boolean;
  subtitles: Subtitles;
  themeId: "warm-paper" | "clear-diagram" | "midnight";
  width: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Subtitles".
 */
export interface Subtitles {
  burnIn: boolean;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Shot".
 */
export interface Shot {
  camera: Camera;
  end: TimeRef;
  enterIntent: string;
  entityIds: string[];
  exitIntent: string;
  id: string;
  observation: Observation[];
  purpose: string;
  start: TimeRef;
  transitionFrames: number;
  unitRefs: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Camera".
 */
export interface Camera {
  x: number;
  y: number;
  zoom: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Observation".
 */
export interface Observation {
  afterActionId: string;
  before: TimeRef;
  frames: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Source".
 */
export interface Source {
  id: string;
  imagePaths: string[];
  originalPath: string;
  sha256: string;
  snapshotPath: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "BgmTrack".
 */
export interface BgmTrack {
  asset: AudioAsset;
  duckingDb?: number;
  end: TimeRef;
  fadeInFrames?: number;
  fadeOutFrames?: number;
  gainDb: number;
  id: string;
  kind: "bgm";
  licenseRef: AssetRef;
  loop?: boolean;
  loopCrossfadeFrames?: number;
  sourceEndSample?: number;
  sourceStartSample?: number;
  start: TimeRef;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SfxTrack".
 */
export interface SfxTrack {
  asset: AssetRef;
  end: TimeRef;
  gainDb: number;
  id: string;
  kind: "sfx";
  start: TimeRef;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Unit".
 */
export interface Unit {
  claim: string;
  claimType: "source-fact" | "author-interpretation" | "advice" | "new-example";
  conditions: string[];
  example: string;
  id: string;
  prerequisites: string[];
  question: string;
  sourceRefs: SourceRef[];
  used: boolean;
  visualEvidence: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "MusicRequest".
 */
export interface MusicRequest {
  placements: MusicPlacement[];
  range?: SampleRange;
  schemaVersion: 1;
  speechIntervals?: SampleRange[];
  totalSamples: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "MusicPlacement".
 */
export interface MusicPlacement {
  duckingDb?: number;
  endSample: number;
  fadeInSamples?: number;
  fadeOutSamples?: number;
  gainDb: number;
  id: string;
  loop?: boolean;
  loopCrossfadeSamples?: number;
  music: MusicAsset;
  sourceEndSample?: number;
  sourceStartSample?: number;
  startSample: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "MusicAsset".
 */
export interface MusicAsset {
  audio: AudioAsset;
  provenance: AssetRef;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SampleRange".
 */
export interface SampleRange {
  endSample: number;
  startSample: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "MusicResult".
 */
export interface MusicResult {
  audio: AudioAsset;
  credits: AssetRef;
  schemaVersion: 1;
  usedAssets: MusicAsset[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "BuildView".
 */
export interface BuildView {
  audio: AudioAsset;
  audioMode: "silent" | "narration" | "mixed";
  buildId: string;
  currentExport: DeliveryState;
  draft: boolean;
  draftHash: string;
  film: Film;
  input: SuccessInputView | Failure;
  layout: LayoutReport;
  manifest: BuildManifest;
  overlapKeys: string[];
  packet: ScenePacket;
  range: FrameRange;
  resources: AssetRef[];
  reviewStatus: ReviewStatus;
  reviews: ReviewRecord[];
  revisionId: string;
  startedAt: string;
  themes: {
    [k: string]: Theme;
  };
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "DeliveryState".
 */
export interface DeliveryState {
  pointer?: ExportPointer | null;
  state: DeliveryStatus;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ExportPointer".
 */
export interface ExportPointer {
  buildId: string;
  exportDir: string;
  revisionId: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Success_InputView_".
 */
export interface SuccessInputView {
  ok?: true;
  value: InputView;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "InputView".
 */
export interface InputView {
  draftHash: string;
  revisionId: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Failure".
 */
export interface Failure {
  errors: Diagnostic[];
  ok?: false;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Diagnostic".
 */
export interface Diagnostic {
  code: string;
  deficitFrames?: number;
  ids: string[];
  message: string;
  path: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "LayoutReport".
 */
export interface LayoutReport {
  diagnostics: FrameDiagnostic[];
  sampledFrames: number[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "FrameDiagnostic".
 */
export interface FrameDiagnostic {
  code: string;
  deficitFrames?: number;
  frame: number;
  ids: string[];
  message: string;
  path: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "BuildManifest".
 */
export interface BuildManifest {
  buildId: string;
  compiled: {
    [k: string]: AssetRef;
  } | null;
  draft: boolean;
  finishedAt?: string | null;
  groups: ShotGroup[];
  manifestVersion?: 2;
  media: MediaReport | null;
  outputs: AssetRef[];
  range: FrameRange | null;
  rebuildPlan?: RebuildPlan | null;
  revisionId: string;
  runtimeRef: AssetRef;
  snapshotRef: AssetRef;
  stages: {
    [k: string]: StageRecord;
  };
  startedAt: string;
  toolchain: Toolchain;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ShotGroup".
 */
export interface ShotGroup {
  cache?: CacheRecord | null;
  id: string;
  outcome?: ("reused" | "rebuilt") | null;
  range: FrameRange;
  sourceBuildId?: string | null;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "CacheRecord".
 */
export interface CacheRecord {
  codeHash: string;
  height: number;
  inputHash: string;
  outputRefs: AssetRef[];
  range: FrameRange;
  resourceHash: string;
  width: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "FrameRange".
 */
export interface FrameRange {
  endFrame: number;
  startFrame: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "MediaReport".
 */
export interface MediaReport {
  audioChannels?: 2;
  decodeErrors: string[];
  durationSamples: number;
  fps: number;
  frameCount: number;
  hasAudio: boolean;
  height: number;
  integratedLufs?: number;
  truePeakDbtp: number;
  width: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "RebuildPlan".
 */
export interface RebuildPlan {
  reasons: Diagnostic[];
  rebuiltGroupIds: string[];
  reusedGroupIds: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "StageRecord".
 */
export interface StageRecord {
  diagnostics: Diagnostic[];
  inputHash: string;
  outputRefs: AssetRef[];
  status?: "pending" | "running" | "succeeded" | "failed" | "interrupted";
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Toolchain".
 */
export interface Toolchain {
  arch: string;
  chromiumVersion: string;
  ffmpegVersion: string;
  ffprobeVersion: string;
  fontRefs: AssetRef[];
  nodeLockSha256: string;
  nodeVersion: string;
  os: string;
  protocolVersion: 1;
  pythonLockSha256: string;
  pythonVersion: string;
  runtimeSha256: string;
  themeRef: AssetRef;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ScenePacket".
 */
export interface ScenePacket {
  actions: FrameAction[];
  buildId: string;
  cues: SubtitleCue[];
  entities: SceneEntity[];
  fps: 30;
  height: number;
  protocolVersion: 1;
  resources: SceneResource[];
  revisionId: string;
  shots: SceneShot[];
  showSources: boolean;
  sources: SourceSummary[];
  subtitles: Subtitles;
  theme: Theme;
  totalFrames: number;
  units: UsedUnitSources[];
  width: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "FrameAction".
 */
export interface FrameAction {
  durationFrames: number;
  easing: "linear" | "ease-in-out";
  endFrame: number;
  entityId: string;
  from: number;
  id: string;
  property: GeometryProperty;
  startFrame: number;
  to: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SubtitleCue".
 */
export interface SubtitleCue {
  displayText: string;
  endSample: number;
  phraseId: string;
  startSample: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SceneEntity".
 */
export interface SceneEntity {
  assetPath?: string;
  data: {
    [k: string]: JsonData;
  };
  geometry: Geometry;
  id: string;
  layer: number;
  parentId?: string;
  semanticRole: string;
  sourceRefs: SourceRef[];
  space: "world" | "screen";
  type: "text" | "rect" | "path" | "image" | "group" | "connector";
  visible: FrameVisibility;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "FrameVisibility".
 */
export interface FrameVisibility {
  endFrame: number;
  startFrame: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SceneResource".
 */
export interface SceneResource {
  id: string;
  path: string;
  sha256: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SceneShot".
 */
export interface SceneShot {
  camera: Camera;
  endFrame: number;
  entityIds: string[];
  id: string;
  startFrame: number;
  transitionStartFrame: number;
  unitRefs: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SourceSummary".
 */
export interface SourceSummary {
  id: string;
  sha256: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Theme".
 */
export interface Theme {
  background: string;
  colors: ThemeColors;
  fontPaths: string[];
  id: "warm-paper" | "clear-diagram" | "midnight";
  lineWidth: number;
  motionDefaults: MotionDefaults;
  resourcePaths: string[];
  spacing: number;
  textureSeed: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ThemeColors".
 */
export interface ThemeColors {
  accent: string;
  clue: string;
  muted: string;
  panel: string;
  text: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "MotionDefaults".
 */
export interface MotionDefaults {
  height: number;
  opacity: number;
  rotation: number;
  scale: number;
  width: number;
  x: number;
  y: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "UsedUnitSources".
 */
export interface UsedUnitSources {
  id: string;
  sourceRefs: SourceRef[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ReviewStatus".
 */
export interface ReviewStatus {
  blockingIssues: Diagnostic[];
  coveredRanges: FrameRange[];
  verifiedPhraseIds: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ReviewRecord".
 */
export interface ReviewRecord {
  audioSha256?: string;
  buildId: string;
  decision: "pass" | "needs-fix";
  entityIds: string[];
  kind: ReviewKind;
  notes: string;
  overlapReasons?: {
    [k: string]: string;
  };
  phraseIds: string[];
  range: FrameRange;
  reviewedAt: string;
  reviewer: string;
  revisionId: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ReviewFile".
 */
export interface ReviewFile {
  records: ReviewRecord[];
  reviewVersion: 1;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "PluginRequest".
 */
export interface PluginRequest {
  audioProtocolVersion?: 1;
  endpoint: string;
  operation: "describe" | "synthesize";
  outputDir: string;
  preset: VoicePreset;
  requestFingerprint?: string;
  requestId: string;
  resultPath: string;
  text?: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "VoicePreset".
 */
export interface VoicePreset {
  language: string;
  model: string;
  providerId: string;
  providerOptions: {
    [k: string]: JsonData;
  };
  schemaVersion?: 1;
  voice: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "PluginResult".
 */
export interface PluginResult {
  audioFile?: string;
  audioProtocolVersion: 1;
  description?: ProviderDescription;
  error?: AdapterError;
  ok: boolean;
  operation: "describe" | "synthesize";
  provenance?: {
    [k: string]: JsonData;
  };
  requestFingerprint?: string;
  requestId: string;
  timingFile?: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ProviderDescription".
 */
export interface ProviderDescription {
  implementationId: string;
  languages: string[];
  maxCharacters: number;
  model: string;
  modelVersion?: string;
  parameters: string[];
  providerId: string;
  timing: "none" | "provider";
  voices: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "WorkerResult".
 */
export interface WorkerResult {
  diagnostics: Diagnostic[];
  ok: boolean;
  outputRefs: AssetRef[];
  payload: AnalyzeDrawingResult | ExpandDrawingsResult | LayoutReport | FramesResult | null;
  protocolVersion: 1;
  requestId: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "AnalyzeDrawingResult".
 */
export interface AnalyzeDrawingResult {
  specifiers: string[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ExpandDrawingsResult".
 */
export interface ExpandDrawingsResult {
  entities: {
    [k: string]: JsonData;
  }[];
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "FramesResult".
 */
export interface FramesResult {
  frames: RenderedFrame[];
  range: FrameRange;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "RenderedFrame".
 */
export interface RenderedFrame {
  asset: AssetRef;
  frame: number;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "WorkerRequest".
 */
export interface WorkerRequest {
  operation: "analyze-drawing" | "expand-drawings" | "inspect-layout" | "render-frames";
  outputDir?: string;
  payload: AnalyzeDrawingPayload | ExpandDrawingsPayload | InspectLayoutPayload | RenderFramesPayload;
  protocolVersion: 1;
  requestId: string;
  resultPath?: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "AnalyzeDrawingPayload".
 */
export interface AnalyzeDrawingPayload {
  path: string;
  source: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "ExpandDrawingsPayload".
 */
export interface ExpandDrawingsPayload {
  entities: Entity[];
  modules: {
    [k: string]: DrawingModule;
  };
}
/**
 * This interface was referenced by `undefined`'s JSON-Schema definition
 * via the `patternProperty` "^(?!/|[A-Za-z][A-Za-z0-9+.-]*:)(?![\s\S]*(?:^|/)\.\.(?:/|$))[^\\\x00-\x1f]+(?![\s\S])".
 *
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "DrawingModule".
 */
export interface DrawingModule {
  dependencies: {
    /**
     * This interface was referenced by `undefined`'s JSON-Schema definition
     * via the `patternProperty` "^\.\.?/[^\\\x00-\x1f]+(?![\s\S])".
     */
    [k: string]: string;
  };
  source: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "InspectLayoutPayload".
 */
export interface InspectLayoutPayload {
  frames: number[];
  packetPath: string;
  resourcesRoot: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "RenderFramesPayload".
 */
export interface RenderFramesPayload {
  packetPath: string;
  range: FrameRange;
  resourcesRoot: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "BuildSummary".
 */
export interface BuildSummary {
  buildId: string;
  draft: boolean;
  range: FrameRange;
  revisionId: string;
  startedAt: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Capabilities".
 */
export interface Capabilities {
  backgroundMusic: boolean;
  recordedNarration: boolean;
  soundEffects: boolean;
  speechSynthesis: boolean;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "DraftView".
 */
export interface DraftView {
  draftHash: string;
  film: Film;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "PreviewState".
 */
export interface PreviewState {
  builds: BuildSummary[];
  capabilities: Capabilities;
  currentExport: DeliveryState;
  draft: SuccessDraftView | Failure;
  input: SuccessInputView | Failure;
  token: string;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "Success_DraftView_".
 */
export interface SuccessDraftView {
  ok?: true;
  value: DraftView;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SpeechRequest".
 */
export interface SpeechRequest {
  language: string;
  phrases: Phrase[];
  segmentId: string;
  voicePresetRef?: AssetRef;
}
/**
 * This interface was referenced by `VkfContracts`'s JSON-Schema
 * via the `definition` "SpeechResult".
 */
export interface SpeechResult {
  anchors?: AnchorEvidence;
  audio: AudioAsset;
  phraseContentSha256: string;
}

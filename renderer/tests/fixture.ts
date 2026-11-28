import { Ajv2020 } from 'ajv/dist/2020.js';
import schema from '../../contracts/scene-packet.schema.json' with { type: 'json' };
import type { ScenePacket } from '../../contracts/types.js';
import fixture from '../../tests/fixtures/refactor/silent-v2.json' with { type: 'json' };
import baseline from '../../tests/fixtures/refactor/baseline/timeline.json' with { type: 'json' };
import theme from '../../assets/themes/warm-paper.json' with { type: 'json' };
const validate = new Ajv2020().compile<ScenePacket>(schema);

export function numericFixture(): ScenePacket {
  const packet: unknown = {
    protocolVersion: 1, buildId: 'build', revisionId: 'revision',
    width: 960, height: 540, fps: 30, totalFrames: 90,
    theme: { ...theme, id: 'warm-paper' }, subtitles: { burnIn: false }, showSources: true,
    entities: fixture.entities.map((entity) => ({
      ...entity, visible: entity.id === 'boundary' ? {startFrame:24,endFrame:38} : {startFrame:0,endFrame:90},
    })),
    shots: baseline.shots.map((shot,index) => ({
      ...shot, entityIds: fixture.shots[index].entityIds, unitRefs: fixture.shots[index].unitRefs,
    })).concat({
      ...baseline.shots[1], id:'third', startFrame:60, endFrame:90, transitionStartFrame:48,
      camera:{x:40,y:10,zoom:1.1}, entityIds:['target'], unitRefs:[],
    }),
    actions: baseline.actions.map(({start,roundingErrorSamples,...action})=>action),
    resources: [], cues: [], units: fixture.units.map(({id,sourceRefs})=>({id,sourceRefs})),
    sources: fixture.sources.map(({id,sha256})=>({id,sha256})),
  };
  if (!validate(packet)) throw new Error(JSON.stringify(validate.errors));
  return packet;
}

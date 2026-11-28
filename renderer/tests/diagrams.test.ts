import { expect,it } from 'vitest';
import type { FrameVisibility } from '../../contracts/types.js';
import {drawConversation,drawDistribution,validateDistribution,type DistributionData} from '../scene/drawings.js';
const common={visible:{startFrame:0,endFrame:90},sourceRefs:[]};
const distribution:DistributionData<FrameVisibility>={...common,kind:'scatter',blocks:[{id:'b1',sampleId:'s1',chunkId:'c1',size:20},{id:'b2',sampleId:'s2',chunkId:'c2',size:30}],ranks:[0,1],placements:[{id:'p1',originBlockId:'b1',rankId:0},{id:'p2',originBlockId:'b2',rankId:1}]};
it('distribution_counts_match_blocks',()=>{
 expect(validateDistribution(distribution).ok).toBe(true);const entities=drawDistribution(distribution);
 expect(entities.find(e=>e.id==='rank-0-label')?.data.text).toBe('Rank 0 · 1 块 · 20');
 expect(validateDistribution({...distribution,placements:distribution.placements.slice(1)}).ok).toBe(false);
 expect(validateDistribution({...distribution,placements:[...distribution.placements,distribution.placements[0]]}).ok).toBe(false);
 expect(validateDistribution({...distribution,kind:'replicate'}).ok).toBe(false);
 expect(validateDistribution({...distribution,placements:[{id:'p',originBlockId:'b1',rankId:9}]}).ok).toBe(false);
});
it('conversation uses UTF-16 spans and stable IDs',()=>{
 const entities=drawConversation({...common,messageId:'m',messageText:'你好😀线索',clueSpans:[{id:'clue',startOffset:4,endOffset:6}],responses:[{id:'r',role:'回应',text:'找到线索'}]});
 expect(entities[0]).not.toHaveProperty('messageText');expect(entities.find(e=>e.id==='clue')?.data.text).toBe('线索');expect(entities.map(e=>e.id)).toContain('m');
});
it('rejects placement IDs colliding with any emitted primitive', () => {
 for (const ids of [['rank-0', 'p2'], ['rank-0-label', 'p2'], ['p', 'p-label']]) {
  const input = {...distribution, placements: distribution.placements.map((p, i) => ({...p, id: ids[i]}))};
  expect(validateDistribution(input).ok, ids.join(',')).toBe(false);
  expect(() => drawDistribution(input)).toThrow('DISTRIBUTION_INVALID');
 }
});
it('accepted replicate preserves every placement and derives unequal size totals', () => {
 const input: DistributionData<FrameVisibility> = {...distribution, kind: 'replicate', placements: distribution.blocks.flatMap(block => distribution.ranks.map(rankId => ({id: `${block.id}-rank-${rankId}`, originBlockId: block.id, rankId})))};
 expect(validateDistribution(input).ok).toBe(true);
 const entities = drawDistribution(input), byId = Object.fromEntries(entities.map(e => [e.id, e]));
 expect(Object.keys(byId)).toHaveLength(entities.length);
 for (const p of input.placements) expect(byId[p.id]?.type).toBe('rect');
 for (const rank of input.ranks) expect(byId[`rank-${rank}-label`].data.text).toBe(`Rank ${rank} · 2 块 · 50`);
});

it('preserves_block_identity_and_rank_counts_across_comparison', () => {
  const blocks = [
    {id: 'A0', sampleId: 'A', chunkId: '0', size: 2},
    {id: 'A1', sampleId: 'A', chunkId: '1', size: 2},
    {id: 'B0', sampleId: 'B', chunkId: '0', size: 1},
    {id: 'B1', sampleId: 'B', chunkId: '1', size: 1},
  ];
  const ranks = [0, 1];
  const targetByBlockId = new Map(blocks.map(block => [block.id, Number(block.chunkId)]));
  const placements = blocks.map(block => ({
    id: `route-${block.id}`,
    originBlockId: block.id,
    rankId: targetByBlockId.get(block.id)!,
  }));
  const scatter: DistributionData<FrameVisibility> = {...common, kind: 'scatter', blocks, ranks, placements};
  const replicate: DistributionData<FrameVisibility> = {
    ...scatter, kind: 'replicate',
    placements: blocks.flatMap(block => ranks.map(rankId => ({
      id: `copy-${block.id}-rank-${rankId}`, originBlockId: block.id, rankId,
    }))),
  };

  for (const input of [scatter, replicate]) {
    const entities = new Map(drawDistribution(input).map(entity => [entity.id, entity]));
    const rendered = input.placements.map(placement => entities.get(placement.id)!);
    expect(new Set(rendered.map(entity => entity.id)).size).toBe(input.placements.length);
    expect(new Set(rendered.map(entity => entity.data.originBlockId))).toEqual(new Set(blocks.map(block => block.id)));
    for (const placement of input.placements) {
      const block = blocks.find(block => block.id === placement.originBlockId)!;
      expect(entities.get(placement.id)?.data).toMatchObject({
        originBlockId: block.id, rankId: placement.rankId,
      });
      expect(entities.get(`${placement.id}-label`)?.data.text).toBe(`${block.sampleId} / ${block.chunkId} · ${block.size}`);
    }
    for (const rank of ranks) {
      const localBlocks = blocks.filter(block => input.kind === 'replicate' || targetByBlockId.get(block.id) === rank);
      const total = localBlocks.reduce((sum, block) => sum + block.size, 0);
      expect(entities.get(`rank-${rank}-label`)?.data.text).toBe(`Rank ${rank} · ${localBlocks.length} 块 · ${total}`);
    }
  }

  const rejectedInputs: DistributionData<FrameVisibility>[] = [
    {...scatter, placements: [{...placements[0], rankId: 2}, ...placements.slice(1)]},
    {...scatter, blocks: [...blocks, blocks[0]]},
    {...scatter, placements: placements.slice(1)},
  ];
  for (const input of rejectedInputs) {
    expect(validateDistribution(input)).toMatchObject({
      ok: false, errors: expect.arrayContaining([expect.objectContaining({code: 'DISTRIBUTION_INVALID'})]),
    });
  }
});

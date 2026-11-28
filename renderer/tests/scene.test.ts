import { expect, it } from 'vitest';
import { renderSvg } from '../scene/svg.js';
import { evaluateScene } from '../scene/state.js';
import { numericFixture } from './fixture.js';

it('composes the three-shot fixture at the same keyframes with explicit appearance', () => {
  const packet = numericFixture();
  for (const frame of [0,20,35,50,70]) {
    const state = evaluateScene(packet,frame);
    const svg = renderSvg(state,packet.theme,packet);
    expect(svg).toContain(`data-frame="${frame}"`);
    expect(svg).toContain(`fill="${packet.theme.background}"`);
    const recolored = renderSvg(state,{...packet.theme,background:'#112233'},packet);
    expect(recolored).toContain('fill="#112233"');
    expect(recolored).toContain('data-entity-id="target"');
  }
});

it('draws every visible ID by layer, then by UTF-16 code unit order', () => {
  const packet = numericFixture();
  const rect = packet.entities.find(entity => entity.id === 'target')!;
  packet.entities = [
    {...rect, id: 'ä'}, {...rect, id: 'z'}, {...rect, id: '__proto__', layer: 1},
  ];
  packet.actions = [];
  packet.shots[0].entityIds = packet.entities.map(entity => entity.id);
  packet.showSources = false;
  const state = evaluateScene(packet, 0);
  expect(Object.keys(state.entities)).toContain('__proto__');
  const svg = renderSvg(state, packet.theme, packet);
  expect([...svg.matchAll(/data-entity-id="([^"]+)"/g)].map(match => match[1]))
    .toEqual(['z', 'ä', '__proto__']);
});

import { expect, it } from 'vitest';
import { evaluateScene } from '../scene/state.js';

import { numericFixture } from './fixture.js';

it('evaluates numeric visibility, observation holds and the entering camera in global time', () => {
  const packet = numericFixture();
  expect(evaluateScene(packet,23).entities.boundary).toBeUndefined();
  expect(evaluateScene(packet,24).entities.boundary).toBeDefined();
  expect(evaluateScene(packet,38).entities.boundary).toBeUndefined();
  expect(evaluateScene(packet,14).entities.token.geometry).toEqual(evaluateScene(packet,21).entities.token.geometry);
  expect(evaluateScene(packet,50).camera).not.toEqual(evaluateScene(packet,35).camera);
  expect(Object.keys(evaluateScene(packet,70).entities)).toEqual(['target']);
});

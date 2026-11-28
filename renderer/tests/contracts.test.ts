import { readFileSync } from 'node:fs';
import { Ajv2020 } from 'ajv/dist/2020.js';
import { describe, expect, it } from 'vitest';
import type { Capabilities, Film } from '../../contracts/types.js';
import filmSchema from '../../contracts/film.schema.json' with { type: 'json' };
import audioSchema from '../../contracts/audio.schema.json' with { type: 'json' };

const ajv = new Ajv2020({ strict: true, allErrors: true });
const validate = ajv.compile<Film>(filmSchema);
const fixtures = new URL('../../tests/fixtures/refactor/', import.meta.url);

function loadFixture(name: string): unknown {
  return JSON.parse(readFileSync(new URL(name, fixtures), 'utf8'));
}

function film(): Film {
  const input = loadFixture('silent-v2.json');
  if (!validate(input)) throw new Error(ajv.errorsText(validate.errors));
  return input;
}

describe('generated VKF contracts', () => {
  it('accepts the provider-free v2 fixture and rejects v1 at this boundary', () => {
    expect(film().schemaVersion).toBe(2);
    expect(validate(loadFixture('silent-v1.json'))).toBe(false);
  });

  it('rejects the same unknown settings field as Python', () => {
    const input = film();
    const settings = { ...input.settings, unknownOption: true };
    expect(validate({ ...input, settings })).toBe(false);
    expect(validate.errors).toContainEqual(expect.objectContaining({
      instancePath: '/settings', keyword: 'additionalProperties',
      params: { additionalProperty: 'unknownOption' },
    }));
  });

  it.each(['30', true, 2 ** 53, -1, 1.5])('rejects invalid duration %s', durationFrames => {
    const input = film();
    const segments = [{ ...input.segments[0], durationFrames }, input.segments[1]];
    expect(validate({ ...input, segments })).toBe(false);
  });

  it.each([Number.NaN, Infinity, -Infinity])('rejects nested nonfinite number %s', value => {
    const input = film();
    input.entities[0].data['nested/key'] = [{ '~test': value }];
    expect(validate(input)).toBe(false);
  });

  it('allows an omitted optional field and rejects explicit null', () => {
    const input = film();
    expect(input.settings.background).toBeUndefined();
    expect(validate({ ...input, settings: { ...input.settings, background: null } })).toBe(false);
  });

  function withResourcePaths(path: string): Film {
    const input = film();
    const { start, end } = input.shots[0];
    Object.assign(input.sources[0], {
      originalPath: '/outside/source.md', snapshotPath: path, imagePaths: [path],
    });
    Object.assign(input.entities[0], { assetPath: path, drawingPath: path });
    input.actions[0].sfxAssetPath = path;
    const ref = { path, sha256: 'a'.repeat(64) };
    input.tracks.push({ id: 'music', kind: 'bgm', asset: { ...ref, channels: 2, sampleRate: 48000, totalSamples: 6400 },
      licenseRef: ref, start, end, gainDb: 0 });
    return input;
  }

  it.each(['/outside.png', 'C:/outside.png', 'c:local.png', '\\server\\a',
    'https://example.test/asset.svg', '../escape.png', 'assets/../../escape.png',
    'assets\\..\\escape.png', 'assets\u2028/../escape.png', 'assets/a\x00.png'])(
    'rejects unsafe resource paths %s in generated schema', path => {
      expect(validate(withResourcePaths(path))).toBe(false);
      const paths = validate.errors?.filter(error => error.keyword === 'pattern').map(error => error.instancePath);
      expect(paths).toEqual(expect.arrayContaining([
        '/sources/0/snapshotPath', '/sources/0/imagePaths/0', '/entities/0/assetPath',
        '/entities/0/drawingPath', '/actions/0/sfxAssetPath', '/tracks/0/asset/path', '/tracks/0/licenseRef/path',
      ]));
    },
  );

  it('accepts portable relative resources and a separate absolute provenance path', () => {
    expect(validate(withResourcePaths('./src/.目录/图.. 标.svg'))).toBe(true);
  });

  it('validates capability and reserved speech request records', () => {
    ajv.addSchema(audioSchema, 'vkf-audio');
    const validateCapabilities = ajv.getSchema<Capabilities>('vkf-audio#/$defs/Capabilities')!;
    expect(validateCapabilities({
      speechSynthesis: false, recordedNarration: false,
      backgroundMusic: false, soundEffects: false,
    })).toBe(true);
    const validateSpeechRequest = ajv.getSchema('vkf-audio#/$defs/SpeechRequest')!;
    const request = {
      segmentId: 'speech', phrases: [], language: 'zh-CN',
      voicePresetRef: { path: 'preset.json', sha256: 'a'.repeat(64) },
    };
    expect(validateSpeechRequest(request)).toBe(true);
    expect(validateSpeechRequest({ ...request, provider: 'test' })).toBe(false);
    expect(validateSpeechRequest({
      ...request, voicePresetRef: { ...request.voicePresetRef, path: '../preset.json' },
    })).toBe(false);
  });
});

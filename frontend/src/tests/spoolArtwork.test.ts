import { describe, expect, it } from 'vitest';
import manifestSource from '../../public/assets/materials/manifest.json?raw';
import engineSource from '../../public/assets/materials/material-engine.js?raw';

interface Picture { width: number; height: number; data: Uint8ClampedArray }
interface Engine {
  compose: (data: object, options: object) => Picture;
  composeSpool: (data: object, options: object, geometry: object, fill: number) => Picture;
}

const scope: { FHMaterialEngine?: Engine } = {};
new Function('window', engineSource)(scope);
const engine = scope.FHMaterialEngine!;
const { geometry } = JSON.parse(manifestSource).spool;

const SIZE = 512;
/** Evenly lit winding over the whole frame: the picture then shows the colours alone. */
const lit = {
  width: SIZE,
  height: SIZE,
  black: new Uint8ClampedArray(SIZE * SIZE * 4).map((_, i) => (i % 4 === 3 ? 255 : 0)),
  white: new Uint8ClampedArray(SIZE * SIZE * 4).fill(255),
};
/** Points of the frame that lie on the winding of a full spool. */
const OUTER_NEAR = [170, 256] as const; // outside of the winding, next to the near flange
const OUTER_FAR = [112, 256] as const; // outside, next to the far flange
const SIDE_RIM = [388, 256] as const; // side, last layer
const SIDE_CORE = [355, 256] as const; // side, close to the hub

function draw(colorType: string, colors: string[]) {
  const picture = engine.composeSpool(
    lit, { colorHex: colors[0], visualSettings: { color_type: colorType, colors } }, geometry, 1,
  );
  return ([x, y]: readonly [number, number]) => {
    const i = (y * SIZE + x) * 4;
    return [...picture.data.slice(i, i + 3)];
  };
}

describe('3D spool of several colours', () => {
  it('leaves a spool of one colour as it was', () => {
    const options = { colorHex: '#E4572E', visualSettings: { color_type: 'single', colors: ['#E4572E'] } };
    const spool = engine.composeSpool(lit, options, geometry, 0.5).data;
    const plain = engine.compose(lit, { colorHex: '#E4572E' }).data;
    expect(spool.every((value, i) => value === plain[i])).toBe(true);
  });

  it('runs a gradient across the winding and back through its layers', () => {
    const at = draw('gradient', ['#FF0000', '#0000FF']);
    const [red, , blue] = at(OUTER_FAR);
    expect(red).toBeGreaterThan(blue);
    expect(at(OUTER_NEAR)[2]).toBeGreaterThan(at(OUTER_FAR)[2]);
    expect(at(SIDE_RIM)[2]).toBeGreaterThan(at(SIDE_RIM)[0]);
    expect(at(SIDE_CORE)[0]).toBeGreaterThan(at(SIDE_RIM)[0]);
  });

  it('keeps the old colour of a transition spool under the new one', () => {
    const at = draw('transition', ['#FF0000', '#0000FF']);
    expect(at(OUTER_FAR)).toEqual([255, 0, 0]);
    expect(at(OUTER_NEAR)).toEqual([255, 0, 0]);
    expect(at(SIDE_RIM)[0]).toBeGreaterThan(at(SIDE_RIM)[2]);
    expect(at(SIDE_CORE)[2]).toBeGreaterThan(at(SIDE_CORE)[0]);
  });

  it('shows every colour of a strand', () => {
    const colors = ['#FF0000', '#00FF00', '#0000FF', '#FFFF00'];
    const at = draw('four', colors);
    const seen = new Set<string>();
    for (let x = OUTER_FAR[0]; x < OUTER_NEAR[0]; x += 1) {
      seen.add(at([x, 256]).map((v) => v.toString(16).padStart(2, '0')).join('').toUpperCase());
    }
    for (const color of colors) expect(seen).toContain(color.slice(1));
  });
});

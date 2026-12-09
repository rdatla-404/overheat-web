// Infrared "ironbow" ramp. Warm colours mean heat and nothing else.
export const STOPS = [
  [0.00, [0x1b, 0x14, 0x48]],
  [0.18, [0x2a, 0x1b, 0x6e]],
  [0.36, [0x6b, 0x1f, 0xa8]],
  [0.52, [0xc0, 0x26, 0x7a]],
  [0.68, [0xef, 0x5a, 0x2a]],
  [0.84, [0xff, 0xb5, 0x2e]],
  [1.00, [0xff, 0xf3, 0xc4]],
];

export function ironbow(t) {
  t = Math.min(1, Math.max(0, t));
  for (let i = 1; i < STOPS.length; i++) {
    if (t <= STOPS[i][0]) {
      const [t0, c0] = STOPS[i - 1], [t1, c1] = STOPS[i];
      const k = (t - t0) / (t1 - t0);
      return [0, 1, 2].map((j) => (c0[j] + (c1[j] - c0[j]) * k) / 255);
    }
  }
  return STOPS[STOPS.length - 1][1].map((v) => v / 255);
}

// Same ramp, lifted off the page background so cool points stay visible in the 3D view.
export const cloudColor = (score) => ironbow(0.2 + 0.8 * Math.min(1, Math.max(0, score / 100)));

export const css = ([r, g, b], a = 1) => `rgba(${Math.round(r * 255)},${Math.round(g * 255)},${Math.round(b * 255)},${a})`;

export const BAND_COLOR = {
  cool: "#7a86ff",
  warm: "#d84bb8",
  hot: "#f5703a",
  very_hot: "#ffb82e",
  extreme: "#fff0b8",
};

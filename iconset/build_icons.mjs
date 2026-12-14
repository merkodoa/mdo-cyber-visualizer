// Render the icons of the custom iconset (thesis, Custom Iconset) to icons/*.png.
//
//   cd iconset && npm ci && npm run build
//
// The frames come from milsymbol (APP-6E / MIL-STD-2525E), the effect glyphs are
// own vectors. The PNGs are committed, so the engine itself does not need Node.js.
import { mkdirSync, writeFileSync } from "node:fs";
import { Resvg } from "@resvg/resvg-js";
import ms from "milsymbol";

const SIZE = 64;
const OUT = new URL("./icons/", import.meta.url);

// SIDC: version 13 (2525E), context 0, identity 5 = suspect / 6 = hostile / 3 = friend, symbol set.
const sidc = (identity, set) => `130${identity}${set}`.padEnd(30, "0");
const CYBERSPACE = "60"; // diamond with a filled corner
const LAND = "10"; // plain diamond: electronic warfare is not part of the cyberspace set
const EQUIPMENT = "15"; // circle for own forces

function frame(identity, set) {
  const svg = new ms.Symbol(sidc(identity, set), { size: 60 }).asSVG();
  // The standard dashes are too fine for a 64 px icon; only their length is changed.
  return svg.replace(/^<svg[^>]*>|<\/svg>$/g, "").replace('stroke-dasharray="4,4"', 'stroke-dasharray="13,12"')
    .replace(/stroke-width="5"/, 'stroke-width="9"').replace(/stroke-width="4" stroke="black"/g, 'stroke-width="7" stroke="black"');
}

// Glyphs on the 200 x 200 grid of milsymbol, centred at (100, 100).
const line = (d, w = 9) =>
  `<path d="${d}" fill="none" stroke="black" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`;
const solid = (d) => `<path d="${d}" fill="black"/>`;
const circle = (x, y, r, fill = "none", w = 9) =>
  `<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" stroke="black" stroke-width="${w}"/>`;

const EFFECTS = {
  // no entry: the service cannot be reached
  dos: [CYBERSPACE, circle(98, 100, 27, "none", 10) + line("M79 119 L117 81", 10)],
  // noise
  jamming: [LAND, line("M62 100 L74 80 L87 122 L100 74 L113 122 L126 80 L138 100")],
  // modulation and coding forced down step by step
  acm: [CYBERSPACE, line("M68 80 H86 V98 H104 V116 H124") + line("M118 74 V96", 8) + solid("M107 92 H129 L118 107 Z")],
  // true and false position
  spoofing: [LAND, circle(85, 100, 17, "black") + circle(115, 100, 19)],
  // bug
  wiper: [CYBERSPACE, `<ellipse cx="98" cy="104" rx="15" ry="21" fill="black"/>` + circle(98, 78, 8, "black", 2) +
    line("M72 88 L84 96 M70 107 H84 M74 127 L86 117 M124 88 L112 96 M126 107 H112 M122 127 L110 117", 7)],
  // content differs from the original
  data_manipulation: [CYBERSPACE, line("M72 89 H124 M72 111 H124 M112 70 L84 130", 10)],
  // prompt
  command_injection: [CYBERSPACE, line("M72 80 L94 100 L72 120 M100 121 H124", 10)],
  // data leaving the box
  exfiltration: [CYBERSPACE, line("M76 98 V124 H120 V98") + line("M98 110 V80") + solid("M81 82 H115 L98 62 Z")],
};

const ICONS = {
  mission_function: frame(3, EQUIPMENT) + circle(100, 100, 28, "none", 10) + circle(100, 100, 11, "black", 2),
  mfcr: frame(3, EQUIPMENT) + line("M70 118 A34 34 0 1 1 130 118", 11) + line("M100 110 L118 84", 9) + circle(100, 110, 6, "black", 2),
};
for (const [name, [set, glyph]] of Object.entries(EFFECTS)) {
  ICONS[name] = frame(6, set) + glyph;
  ICONS[`${name}_suspected`] = frame(5, set) + glyph;
}

mkdirSync(OUT, { recursive: true });
for (const [name, body] of Object.entries(ICONS)) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="20 20 160 160">${body}</svg>`;
  writeFileSync(new URL(`${name}.png`, OUT), new Resvg(svg, { fitTo: { mode: "width", value: SIZE } }).render().asPng());
}
console.log(`[+] ${Object.keys(ICONS).length} icons written to iconset/icons`);

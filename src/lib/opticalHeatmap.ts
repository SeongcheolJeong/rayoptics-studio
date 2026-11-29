const palette = [
  [16, 16, 41],
  [42, 46, 101],
  [53, 83, 132],
  [40, 124, 142],
  [53, 164, 143],
  [136, 204, 118],
  [237, 233, 134],
  [255, 249, 196],
];
const colors = Array.from({ length: 256 }, (_, i) => {
  const offset = (i * (palette.length - 1)) / 255;
  const left = Math.floor(offset),
    frac = offset - left;
  return palette[left].map((n, j) =>
    Math.round(
      n + frac * (palette[Math.min(left + 1, palette.length - 1)][j] - n),
    ),
  );
});
export const heatmapGradient = `linear-gradient(to right, ${palette.map((c) => `rgb(${c.join(",")})`).join(",")})`;

export const peakIntensity = (rows: number[][]) =>
  rows.reduce((v, row) => Math.max(v, ...row), 0);

export function heatmapImage(
  rows: number[][],
  peak: number,
  logarithmic: boolean,
  firstRow: "bottom" | "top",
) {
  const side = rows.length;
  if (!side || peak <= 0) return "";
  const canvas = document.createElement("canvas");
  canvas.width = side;
  canvas.height = side;
  const context = canvas.getContext("2d");
  if (!context) return "";
  const image = context.createImageData(side, side);
  rows.forEach((row, y) => {
    row.forEach((value, x) => {
      const relative = Math.min(1, Math.max(0, value / peak));
      const intensity = logarithmic
        ? Math.max(0, 1 + Math.log10(Math.max(relative, 1e-4)) / 4)
        : relative;
      const [r, g, b] = colors[Math.round(255 * intensity)];
      const dest = 4 * ((firstRow === "bottom" ? side - 1 - y : y) * side + x);
      image.data.set([r, g, b, 255], dest);
    });
  });
  context.putImageData(image, 0, 0);
  return canvas.toDataURL();
}

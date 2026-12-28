// Small graphs on a canvas. They take their colour from the CSS of the canvas, so that both looks fit.

// The canvas in the pixels of the screen. Returns the context and the size in CSS pixels.
function begin(canvas) {
  const { clientWidth: width, clientHeight: height } = canvas;
  const scale = devicePixelRatio || 1;
  const size = [Math.round(width * scale), Math.round(height * scale)];
  if (canvas.width !== size[0] || canvas.height !== size[1]) [canvas.width, canvas.height] = size;
  const g = canvas.getContext("2d");
  g.setTransform(scale, 0, 0, scale, 0, 0);
  g.clearRect(0, 0, width, height);
  g.fillStyle = g.strokeStyle = getComputedStyle(canvas).color;
  return { g, width, height };
}

// Parts of a list without the gaps (null): [[index, value], ...] each.
export function pieces(points) {
  const found = [];
  let piece = null;
  points.forEach((value, i) => {
    if (value === null) piece = null;
    else if (piece) piece.push([i, value]);
    else found.push((piece = [[i, value]]));
  });
  return found;
}

// One lane below the other, with the newest point on the right.
export function drawLanes(canvas, lanes) {
  const { g, width, height } = begin(canvas);
  if (!width) return;
  const end = width - 14;
  const row = height / lanes.length;
  lanes.forEach(({ points }, k) => {
    const ground = (k + 1) * row - 3;
    const top = Math.max(3, ...points);
    const x = (i) => (i / (points.length - 1)) * end;
    const y = (value) => ground - (value / top) * (row - 10);
    g.lineWidth = 1;
    for (const piece of pieces(points)) {
      const line = new Path2D();
      piece.forEach(([i, value], n) => {
        // Counts are whole numbers: a step says more than a slope.
        if (n > 0) line.lineTo(x(i), y(piece[n - 1][1]));
        line.lineTo(x(i), y(value));
      });
      const area = new Path2D(line);
      area.lineTo(x(piece.at(-1)[0]), ground);
      area.lineTo(x(piece[0][0]), ground);
      g.globalAlpha = 0.28;
      g.fill(area);
      g.globalAlpha = 0.75;
      g.stroke(line);
    }
    g.globalAlpha = 0.16;
    g.fillRect(0, ground, width, 1);
  });
  g.globalAlpha = 1;
  g.fillRect(end, 0, 1.5, height);
}

// Bars from a start to an end (0 to 1), one row below the other: rows of [start, end, strong].
export function drawBars(canvas, rows) {
  const { g, width, height } = begin(canvas);
  if (!width) return;
  const end = width - 2;
  const row = height / rows.length;
  rows.forEach((bars, k) => {
    const top = k * row + 7;
    g.globalAlpha = 0.16;
    g.fillRect(0, (k + 1) * row - 1, width, 1);
    for (const [from, to, strong] of bars) {
      const x = Math.max(0, from) * end;
      g.globalAlpha = strong ? 1 : 0.42;
      g.fillRect(x, top, Math.max(2, to * end - x), row - 14);
    }
  });
  g.globalAlpha = 1;
}

// How sure the model was, from 0 to 1, with the newest value on the right.
export function drawSpark(canvas, values) {
  const { g, width, height } = begin(canvas);
  if (!width || values.length < 2) return;
  const x = (i) => (i / (values.length - 1)) * (width - 6);
  const y = (value) => height - 3 - value * (height - 8);
  const line = new Path2D();
  values.forEach((value, i) => line.lineTo(x(i), y(value)));
  const area = new Path2D(line);
  area.lineTo(x(values.length - 1), height);
  area.lineTo(0, height);
  g.globalAlpha = 0.18;
  g.fill(area);
  g.globalAlpha = 1;
  g.lineWidth = 1.75;
  g.lineJoin = "round";
  g.stroke(line);
  g.beginPath();
  g.arc(width - 6, y(values.at(-1)), 3.5, 0, 7);
  g.fill();
}

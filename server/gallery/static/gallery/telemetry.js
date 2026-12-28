"use strict";

const canvas = document.getElementById("telemetry-chart");
const points = JSON.parse(document.getElementById("telemetry-points").textContent);
const values = points.filter(([, bpm]) => bpm !== null).map(([, bpm]) => bpm);
const ctx = canvas.getContext("2d");

function drawTelemetry() {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height || !values.length) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  ctx.scale(ratio, ratio);

  const left = 38;
  const right = width - 14;
  const top = 15;
  const bottom = height - 25;
  const lower = Math.max(0, Math.floor(Math.min(...values) / 10) * 10);
  const upper = Math.max(lower + 10, Math.ceil(Math.max(...values) / 10) * 10);
  const end = Math.max(1000, Math.ceil(points.at(-1)[0] / 1000) * 1000);
  const x = (time) => left + (right - left) * time / end;
  const y = (bpm) => bottom - (bottom - top) * (bpm - lower) / (upper - lower);

  ctx.font = "11px system-ui, sans-serif";
  ctx.fillStyle = "#526054";
  ctx.strokeStyle = "#dddcd1";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let index = 0; index <= 2; index += 1) {
    const bpm = lower + (upper - lower) * index / 2;
    ctx.beginPath();
    ctx.moveTo(left, y(bpm));
    ctx.lineTo(right, y(bpm));
    ctx.stroke();
    ctx.fillText(String(Math.round(bpm)), left - 6, y(bpm));
  }
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const divisions = width < 380 ? 2 : 4;
  for (let index = 0; index <= divisions; index += 1) {
    const time = end * index / divisions;
    const label = String(Math.round(time / 100) / 10);
    ctx.fillText(label, x(time), bottom + 6);
  }

  ctx.strokeStyle = "#335a43";
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  let drawing = false;
  ctx.beginPath();
  for (const [time, bpm] of points) {
    if (bpm === null) {
      drawing = false;
    } else {
      if (drawing) ctx.lineTo(x(time), y(bpm));
      else ctx.moveTo(x(time), y(bpm));
      drawing = true;
    }
  }
  ctx.stroke();

  for (const [time, bpm, triggered] of points) {
    if (bpm === null) continue;
    ctx.fillStyle = triggered ? "#a34e25" : "#335a43";
    ctx.beginPath();
    ctx.arc(x(time), y(bpm), triggered ? 4.5 : 1.7, 0, Math.PI * 2);
    ctx.fill();
  }
}

if (ctx) new ResizeObserver(drawTelemetry).observe(canvas);

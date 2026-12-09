// 3D feature space: where this stock sits among the reference snapshots.
//   x = RSI, y = price vs 200-day average (%), z = acceleration (points)
import * as THREE from "../vendor/three.module.min.js";
import { OrbitControls } from "../vendor/OrbitControls.js";
import { cloudColor } from "./ramp.js";
import { el, num, signed, date, reducedMotion } from "./format.js";

const quantile = (sorted, q) => sorted[Math.min(sorted.length - 1, Math.max(0, Math.floor(q * (sorted.length - 1))))];

function niceRange(values, extra, minSpan) {
  const s = [...values].sort((a, b) => a - b);
  let lo = Math.min(quantile(s, 0.01), ...extra);
  let hi = Math.max(quantile(s, 0.99), ...extra);
  const pad = Math.max((hi - lo) * 0.06, minSpan * 0.05);
  lo -= pad; hi += pad;
  if (hi - lo < minSpan) { const mid = (hi + lo) / 2; lo = mid - minSpan / 2; hi = mid + minSpan / 2; }
  const step = (hi - lo) / 4;
  const mag = 10 ** Math.floor(Math.log10(step));
  const nice = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((m) => m >= step) || mag * 10;
  lo = Math.floor(lo / nice) * nice; hi = Math.ceil(hi / nice) * nice;
  return { lo, hi, step: nice };
}

function ringTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d");
  g.strokeStyle = "#ffffff"; g.lineWidth = 9;
  g.beginPath(); g.arc(64, 64, 44, 0, Math.PI * 2); g.stroke();
  g.fillStyle = "#ffffff"; g.beginPath(); g.arc(64, 64, 13, 0, Math.PI * 2); g.fill();
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

const POINT_VERT = /* glsl */ `
attribute vec3 color; attribute float aAlpha;
uniform float uSize; uniform float uPR;
varying vec3 vC; varying float vA;
void main(){
  vC = color; vA = aAlpha;
  vec4 mv = modelViewMatrix * vec4(position, 1.0);
  gl_PointSize = uSize * uPR * (5.0 / -mv.z);
  gl_Position = projectionMatrix * mv;
}`;
const POINT_FRAG = /* glsl */ `
precision highp float;
varying vec3 vC; varying float vA;
void main(){
  float d = length(gl_PointCoord - 0.5);
  if (d > 0.5) discard;
  gl_FragColor = vec4(vC, smoothstep(0.5, 0.32, d) * vA);
}`;

export function createCloud(host, labelLayer, tip, onFail) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  } catch {
    onFail?.();
    return null;
  }
  const pr = Math.min(window.devicePixelRatio || 1, 2);
  renderer.setPixelRatio(pr);
  renderer.setClearColor(0x000000, 0);
  const canvas = renderer.domElement;
  canvas.tabIndex = 0;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "Interactive 3D chart of reference snapshots. Drag to rotate, scroll to zoom, arrow keys to orbit.");
  host.append(canvas);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 50);
  const HOME = new THREE.Vector3(2.5, 1.5, 3.4);
  camera.position.copy(HOME);

  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.enablePan = false;
  controls.minDistance = 2.4;
  controls.maxDistance = 9;
  controls.maxPolarAngle = Math.PI * 0.62;
  controls.autoRotate = !reducedMotion();
  controls.autoRotateSpeed = 0.7;
  controls.listenToKeyEvents(canvas);
  controls.addEventListener("start", () => { controls.autoRotate = false; syncRotateBtn?.(); });

  const world = new THREE.Group();
  scene.add(world);

  // frame
  const box = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(2, 2, 2)), new THREE.LineBasicMaterial({ color: 0x45397f, transparent: true, opacity: 0.8 }));
  const floor = new THREE.GridHelper(2, 8, 0x3a3170, 0x261f52);
  floor.position.y = -1;
  world.add(box, floor);

  const pointMat = new THREE.ShaderMaterial({
    uniforms: { uSize: { value: 6 }, uPR: { value: pr } },
    vertexShader: POINT_VERT, fragmentShader: POINT_FRAG, transparent: true, depthWrite: false,
  });
  let cloudPoints = null, trail = null, trailDots = null, marker = null, drop = null;
  const ring = ringTexture();
  let labels = [];          // {node, pos}
  let trailWorld = [], trailData = [];
  let showTrail = true;
  let syncRotateBtn = null;

  const addLabel = (text, pos, cls = "") => {
    const node = el("span", { class: `cloud-label ${cls}`, text });
    labelLayer.append(node);
    labels.push({ node, pos: pos.clone() });
    return node;
  };
  const clearLabels = () => { labels.forEach((l) => l.node.remove()); labels = []; };

  function disposeObj(o) {
    if (!o) return;
    world.remove(o);
    o.geometry?.dispose?.();
    o.material?.dispose?.();
  }

  function setData({ cloud, point, trajectory, ticker }) {
    [cloudPoints, trail, trailDots, marker, drop].forEach(disposeObj);
    clearLabels();

    const rx = { lo: 0, hi: 100, step: 25 };
    const ry = niceRange(cloud.map((c) => c[1]), [point.ext, ...trajectory.map((t) => t.ext)], 20);
    const rz = niceRange(cloud.map((c) => c[2]), [point.accel, ...trajectory.map((t) => t.accel)], 20);
    const map = (r, e, a) => new THREE.Vector3(
      ((r - rx.lo) / (rx.hi - rx.lo)) * 2 - 1,
      ((e - ry.lo) / (ry.hi - ry.lo)) * 2 - 1,
      ((a - rz.lo) / (rz.hi - rz.lo)) * 2 - 1,
    );
    const inside = (v) => Math.abs(v.x) <= 1 && Math.abs(v.y) <= 1 && Math.abs(v.z) <= 1;

    // reference cloud (points outside the plotted range are left out, not clamped)
    const pos = [], col = [], alp = [];
    for (const [r, e, a, s] of cloud) {
      const v = map(r, e, a);
      if (!inside(v)) continue;
      pos.push(v.x, v.y, v.z);
      col.push(...cloudColor(s));
      alp.push(0.22 + 0.7 * (s / 100));
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
    g.setAttribute("aAlpha", new THREE.Float32BufferAttribute(alp, 1));
    cloudPoints = new THREE.Points(g, pointMat);
    world.add(cloudPoints);

    // 60-day path
    trailData = trajectory;
    trailWorld = trajectory.map((t) => map(t.rsi, t.ext, t.accel));
    const tCols = trajectory.flatMap((t) => cloudColor(t.score ?? 0).map((c) => Math.min(1, c * 1.15 + 0.05)));
    const tg = new THREE.BufferGeometry().setFromPoints(trailWorld);
    tg.setAttribute("color", new THREE.Float32BufferAttribute(tCols, 3));
    trail = new THREE.Line(tg, new THREE.LineBasicMaterial({ vertexColors: true, linewidth: 2 }));
    const dg = new THREE.BufferGeometry().setFromPoints(trailWorld);
    dg.setAttribute("color", new THREE.Float32BufferAttribute(tCols, 3));
    dg.setAttribute("aAlpha", new THREE.Float32BufferAttribute(trailWorld.map(() => 1), 1));
    trailDots = new THREE.Points(dg, new THREE.ShaderMaterial({ uniforms: { uSize: { value: 7 }, uPR: { value: pr } }, vertexShader: POINT_VERT, fragmentShader: POINT_FRAG, transparent: true, depthWrite: false }));
    trail.visible = trailDots.visible = showTrail;
    world.add(trail, trailDots);

    // today's marker + drop line to the floor
    const now = trailWorld[trailWorld.length - 1] || map(point.rsi, point.ext, point.accel);
    marker = new THREE.Sprite(new THREE.SpriteMaterial({ map: ring, depthTest: false, transparent: true }));
    marker.scale.setScalar(0.17);
    marker.position.copy(now);
    marker.renderOrder = 10;
    world.add(marker);
    drop = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints([now, new THREE.Vector3(now.x, -1, now.z)]),
      new THREE.LineBasicMaterial({ color: 0xece9f7, transparent: true, opacity: 0.45 }),
    );
    world.add(drop);

    // labels
    const fmtTick = (v, d) => num(v, d);
    for (let i = 0; i <= 4; i++) {
      const fx = rx.lo + ((rx.hi - rx.lo) * i) / 4;
      addLabel(fmtTick(fx, 0), map(fx, ry.lo, rz.hi).add(new THREE.Vector3(0, -0.09, 0.09)));
      const fy = ry.lo + ((ry.hi - ry.lo) * i) / 4;
      addLabel(signed(fy, 0) + "%", map(rx.lo, fy, rz.hi).add(new THREE.Vector3(-0.12, 0, 0.12)));
      const fz = rz.lo + ((rz.hi - rz.lo) * i) / 4;
      addLabel(signed(fz, 0), map(rx.hi, ry.lo, fz).add(new THREE.Vector3(0.12, -0.09, 0)));
    }
    addLabel("RSI (14-day)", new THREE.Vector3(0, -1.2, 1.2), "axis");
    addLabel("Price vs 200-day average", new THREE.Vector3(-1.0, 1.22, 1.0), "axis");
    addLabel("Acceleration (points)", new THREE.Vector3(1.25, -1.2, 0), "axis");
    addLabel(`${ticker} today`, now.clone().add(new THREE.Vector3(0, 0.14, 0)), "now");
    if (trailWorld.length) addLabel(`${trailData.length} days ago`, trailWorld[0].clone().add(new THREE.Vector3(-0.12, -0.1, 0)));

    return { plotted: pos.length / 3, total: cloud.length, ranges: { rsi: rx, ext: ry, accel: rz } };
  }

  // ---- interaction: nearest point on the 60-day path ----
  const tmp = new THREE.Vector3();
  function nearestTrail(clientX, clientY) {
    if (!showTrail || !trailWorld.length) return null;
    const r = canvas.getBoundingClientRect();
    let best = null, bestD = 22;
    trailWorld.forEach((p, i) => {
      tmp.copy(p).applyMatrix4(world.matrixWorld).project(camera);
      const sx = (tmp.x * 0.5 + 0.5) * r.width + r.left, sy = (-tmp.y * 0.5 + 0.5) * r.height + r.top;
      const d = Math.hypot(sx - clientX, sy - clientY);
      if (d < bestD) { bestD = d; best = i; }
    });
    return best;
  }
  canvas.addEventListener("pointermove", (e) => {
    const i = nearestTrail(e.clientX, e.clientY);
    if (i == null) { tip.hidden = true; return; }
    const t = trailData[i], r = host.getBoundingClientRect();
    tip.replaceChildren(
      el("div", { text: date(t.date) }),
      el("div", {}, `RSI ${num(t.rsi, 1)}`),
      el("div", {}, `Price vs 200-day ${signed(t.ext, 1)}%`),
      el("div", {}, `Acceleration ${signed(t.accel, 1)} pts`),
      el("div", {}, el("b", { text: `Score ${num(t.score, 0)}` })),
    );
    tip.hidden = false;
    const x = Math.min(e.clientX - r.left + 14, r.width - tip.offsetWidth - 8);
    tip.style.left = `${Math.max(8, x)}px`;
    tip.style.top = `${Math.max(8, e.clientY - r.top - tip.offsetHeight - 12)}px`;
  });
  canvas.addEventListener("pointerleave", () => { tip.hidden = true; });

  // ---- sizing, loop, labels ----
  function resize() {
    const w = host.clientWidth, h = host.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(host);
  resize();

  let raf = 0, visible = true;
  const v = new THREE.Vector3();
  function placeLabels() {
    const w = host.clientWidth, h = host.clientHeight;
    for (const { node, pos } of labels) {
      v.copy(pos).applyMatrix4(world.matrixWorld).project(camera);
      const hide = v.z > 1 || Math.abs(v.x) > 1.05 || Math.abs(v.y) > 1.05;
      node.style.display = hide ? "none" : "";
      if (!hide) { node.style.left = `${(v.x * 0.5 + 0.5) * w}px`; node.style.top = `${(-v.y * 0.5 + 0.5) * h}px`; }
    }
  }
  function loop() {
    raf = requestAnimationFrame(loop);
    if (!visible || document.hidden) return;
    controls.update();
    renderer.render(scene, camera);
    placeLabels();
  }
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; });
  io.observe(host);
  loop();

  return {
    setData,
    resetView() { camera.position.copy(HOME); controls.target.set(0, 0, 0); controls.update(); },
    setAutoRotate(on) { controls.autoRotate = on; },
    get autoRotate() { return controls.autoRotate; },
    onRotateChange(fn) { syncRotateBtn = fn; },
    setTrail(on) { showTrail = on; if (trail) trail.visible = trailDots.visible = on; labels.forEach((l) => { if (l.node.classList.contains("now")) l.node.style.visibility = "visible"; }); },
    destroy() {
      cancelAnimationFrame(raf); ro.disconnect(); io.disconnect(); controls.dispose();
      [cloudPoints, trail, trailDots, marker, drop].forEach(disposeObj);
      ring.dispose(); pointMat.dispose(); renderer.dispose(); renderer.forceContextLoss(); canvas.remove(); clearLabels();
    },
  };
}

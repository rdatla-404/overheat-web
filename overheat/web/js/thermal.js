// The thermal orb: a sphere shown as an infrared thermogram. Its temperature is the score.
import * as THREE from "../vendor/three.module.min.js";
import { reducedMotion } from "./format.js";

const NOISE = /* glsl */ `
vec3 mod289(vec3 x){return x-floor(x*(1.0/289.0))*289.0;}
vec4 mod289(vec4 x){return x-floor(x*(1.0/289.0))*289.0;}
vec4 permute(vec4 x){return mod289(((x*34.0)+10.0)*x);}
vec4 taylorInvSqrt(vec4 r){return 1.79284291400159-0.85373472095314*r;}
float snoise(vec3 v){
  const vec2 C=vec2(1.0/6.0,1.0/3.0); const vec4 D=vec4(0.0,0.5,1.0,2.0);
  vec3 i=floor(v+dot(v,C.yyy)); vec3 x0=v-i+dot(i,C.xxx);
  vec3 g=step(x0.yzx,x0.xyz); vec3 l=1.0-g; vec3 i1=min(g.xyz,l.zxy); vec3 i2=max(g.xyz,l.zxy);
  vec3 x1=x0-i1+C.xxx; vec3 x2=x0-i2+C.yyy; vec3 x3=x0-D.yyy;
  i=mod289(i);
  vec4 p=permute(permute(permute(i.z+vec4(0.0,i1.z,i2.z,1.0))+i.y+vec4(0.0,i1.y,i2.y,1.0))+i.x+vec4(0.0,i1.x,i2.x,1.0));
  float n_=0.142857142857; vec3 ns=n_*D.wyz-D.xzx;
  vec4 j=p-49.0*floor(p*ns.z*ns.z); vec4 x_=floor(j*ns.z); vec4 y_=floor(j-7.0*x_);
  vec4 x=x_*ns.x+ns.yyyy; vec4 y=y_*ns.x+ns.yyyy; vec4 h=1.0-abs(x)-abs(y);
  vec4 b0=vec4(x.xy,y.xy); vec4 b1=vec4(x.zw,y.zw);
  vec4 s0=floor(b0)*2.0+1.0; vec4 s1=floor(b1)*2.0+1.0; vec4 sh=-step(h,vec4(0.0));
  vec4 a0=b0.xzyw+s0.xzyw*sh.xxyy; vec4 a1=b1.xzyw+s1.xzyw*sh.zzww;
  vec3 p0=vec3(a0.xy,h.x); vec3 p1=vec3(a0.zw,h.y); vec3 p2=vec3(a1.xy,h.z); vec3 p3=vec3(a1.zw,h.w);
  vec4 norm=taylorInvSqrt(vec4(dot(p0,p0),dot(p1,p1),dot(p2,p2),dot(p3,p3)));
  p0*=norm.x;p1*=norm.y;p2*=norm.z;p3*=norm.w;
  vec4 m=max(0.5-vec4(dot(x0,x0),dot(x1,x1),dot(x2,x2),dot(x3,x3)),0.0); m=m*m;
  return 105.0*dot(m*m,vec4(dot(p0,x0),dot(p1,x1),dot(p2,x2),dot(p3,x3)));
}`;

const IRONBOW = /* glsl */ `
vec3 ironbow(float t){
  t=clamp(t,0.0,1.0);
  vec3 c0=vec3(0.106,0.078,0.282); vec3 c1=vec3(0.165,0.106,0.431); vec3 c2=vec3(0.420,0.122,0.659);
  vec3 c3=vec3(0.753,0.149,0.478); vec3 c4=vec3(0.937,0.353,0.165); vec3 c5=vec3(1.0,0.710,0.180); vec3 c6=vec3(1.0,0.953,0.769);
  if(t<0.18) return mix(c0,c1,t/0.18);
  if(t<0.36) return mix(c1,c2,(t-0.18)/0.18);
  if(t<0.52) return mix(c2,c3,(t-0.36)/0.16);
  if(t<0.68) return mix(c3,c4,(t-0.52)/0.16);
  if(t<0.84) return mix(c4,c5,(t-0.68)/0.16);
  return mix(c5,c6,(t-0.84)/0.16);
}`;

const SPHERE_VERT = /* glsl */ `
uniform float uTime; uniform float uHeat;
varying vec3 vN; varying vec3 vP;
${NOISE}
void main(){
  float n = snoise(position*1.8 + vec3(0.0,0.0,uTime*0.15));
  vec3 p = position + normal * n * (0.006 + 0.02*uHeat);
  vP = position; vN = normalize(normalMatrix * normal);
  gl_Position = projectionMatrix * modelViewMatrix * vec4(p,1.0);
}`;

const SPHERE_FRAG = /* glsl */ `
precision highp float;
uniform float uTime; uniform float uHeat; uniform float uLevels;
varying vec3 vN; varying vec3 vP;
${NOISE}
${IRONBOW}
void main(){
  vec3 N = normalize(vN);
  float facing = clamp(dot(N, vec3(0.0,0.0,1.0)), 0.0, 1.0);
  float n = 0.5 + 0.5*(0.62*snoise(vP*1.6 + vec3(0.0,0.0,uTime*0.10)) + 0.38*snoise(vP*3.4 - vec3(uTime*0.07,0.0,0.0)));
  float t = uHeat * (0.60 + 0.58*n) * (0.70 + 0.40*facing);
  t += 0.10 * uHeat * pow(facing,3.0) * n;
  t = clamp(t, 0.0, 1.0);
  float f = t * uLevels;
  float edge = clamp(fwidth(f)*1.6, 0.03, 0.5);
  float q = (floor(f) + smoothstep(1.0-edge, 1.0, fract(f))) / uLevels;
  vec3 col = ironbow(q);
  col *= 0.965 + 0.035*sin(gl_FragCoord.y*1.7);
  gl_FragColor = vec4(col, 1.0);
}`;

const GLOW_FRAG = /* glsl */ `
precision highp float;
uniform float uHeat; varying vec2 vUv;
${IRONBOW}
void main(){
  float r = length(vUv-0.5)*2.0;
  float g = pow(max(0.0,1.0-r),2.4) * (0.18 + 0.62*uHeat);
  gl_FragColor = vec4(ironbow(0.28+0.62*uHeat), g);
}`;

export function createOrb(container) {
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
  } catch {
    container.classList.add("no-webgl");
    return { setHeat() {}, setScanning() {}, destroy() {} };
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0x000000, 0);
  container.append(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 20);
  camera.position.set(0, 0, 4.4);

  const uniforms = { uTime: { value: 0 }, uHeat: { value: 0.3 }, uLevels: { value: 14 } };
  const sphere = new THREE.Mesh(
    new THREE.SphereGeometry(1, 128, 96),
    new THREE.ShaderMaterial({ uniforms, vertexShader: SPHERE_VERT, fragmentShader: SPHERE_FRAG }),
  );
  const glow = new THREE.Mesh(
    new THREE.PlaneGeometry(4.2, 4.2),
    new THREE.ShaderMaterial({
      uniforms: { uHeat: uniforms.uHeat },
      vertexShader: "varying vec2 vUv; void main(){ vUv=uv; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0);} ",
      fragmentShader: GLOW_FRAG,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    }),
  );
  glow.position.z = -0.6;
  scene.add(glow, sphere);

  let heat = 0.3, target = 0.3, scanning = false, running = false, visible = true, last = 0, time = 0;
  const still = reducedMotion();

  function resize() {
    const w = container.clientWidth, h = container.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    draw();
  }
  function draw() {
    uniforms.uHeat.value = heat;
    uniforms.uTime.value = time;
    sphere.rotation.y = still ? 0.6 : time * 0.05;
    renderer.render(scene, camera);
  }
  function frame(now) {
    if (!running) return;
    const dt = Math.min(0.05, (now - last) / 1000 || 0.016);
    last = now;
    if (!still) time += dt;
    const goal = scanning ? 0.26 + 0.12 * Math.sin(time * 3.2) : target;
    heat += (goal - heat) * (1 - Math.exp(-dt * (scanning ? 6 : 2.6)));
    draw();
    if (still && !scanning && Math.abs(goal - heat) < 0.002) { heat = goal; draw(); running = false; return; }
    requestAnimationFrame(frame);
  }
  function start() {
    if (running || !visible || document.hidden) return;
    running = true;
    last = performance.now();
    requestAnimationFrame(frame);
  }

  const ro = new ResizeObserver(resize);
  ro.observe(container);
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; if (visible) start(); else running = false; });
  io.observe(container);
  const onVis = () => (document.hidden ? (running = false) : start());
  document.addEventListener("visibilitychange", onVis);
  resize();
  start();

  return {
    /** score in 0..100 */
    setHeat(score) { target = Math.min(1, Math.max(0, score / 100)); scanning = false; start(); },
    setScanning(on) { scanning = on; start(); },
    destroy() {
      running = false; ro.disconnect(); io.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      renderer.dispose(); renderer.forceContextLoss(); renderer.domElement.remove();
    },
  };
}

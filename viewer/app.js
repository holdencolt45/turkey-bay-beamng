// Turkey Bay OHV viewer.
// Data frame: east meters, north meters, up meters from terrain zero (NAVD88 − 107).
// Three.js frame, the only conversion: (east, up, −north). North is −Z.
import * as THREE from "./vendor/three.module.js";

const UP = new THREE.Vector3(0, 1, 0);
const NORTH = new THREE.Vector3(0, 0, -1);
const EYE_M = 1.5;
const LINE_LIFT = 0.45;

const canvas = document.getElementById("canvas");
const statusEl = document.getElementById("status");
const layersEl = document.getElementById("layers");
const infoEl = document.getElementById("info");
const exagInput = document.getElementById("exag");
const exagLabel = document.getElementById("exag-label");
const driveBtn = document.getElementById("drive");
const driveBox = document.getElementById("drive-box");
const alongInput = document.getElementById("along");
const driveReadout = document.getElementById("drive-readout");
const northArrow = document.getElementById("north-arrow");
const scaleBar = document.getElementById("scale-bar");
const scaleLabel = document.getElementById("scale-label");
const footEl = document.getElementById("foot");

const renderer = new THREE.WebGLRenderer({
  canvas,
  antialias: true,
  preserveDrawingBuffer: true,
});
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x9bb7c9);

const camera = new THREE.PerspectiveCamera(55, 1, 0.15, 40000);
camera.up.copy(UP);

const hemi = new THREE.HemisphereLight(0xc5d7e8, 0x6a5a44, 0.45);
scene.add(hemi);
const ambient = new THREE.AmbientLight(0xffffff, 0.42);
scene.add(ambient);
const sun = new THREE.DirectionalLight(0xfff4e0, 0.9);
scene.add(sun);
scene.add(sun.target);

const view = document.getElementById("view");
const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();

let manifest = null;
let heights = null;
let terrain = null;
let water = null;
let exaggeration = 1;
let span = 4095;
let samples = 1025;

const orbit = {
  target: new THREE.Vector3(),
  theta: 0.35,
  phi: 1.02,
  radius: 5200,
};
const lookTarget = new THREE.Vector3();

const groups = {};
const materials = {};
let selected = null;
let drive = null;

function place(out, east, north, up) {
  out.set(east, up, -north);
  return out;
}

function resize() {
  const w = view.clientWidth || 1;
  const h = view.clientHeight || 1;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}

function placeOrbit() {
  const phi = orbit.phi;
  const theta = orbit.theta;
  const radius = orbit.radius;
  const sinPhi = Math.sin(phi);
  camera.position.set(
    orbit.target.x + radius * sinPhi * Math.sin(theta),
    orbit.target.y + radius * Math.cos(phi),
    orbit.target.z + radius * sinPhi * Math.cos(theta),
  );
  camera.up.copy(UP);
  camera.lookAt(orbit.target);
  lookTarget.copy(orbit.target);
  drive = null;
  driveBtn.setAttribute("aria-pressed", "false");
  driveBtn.textContent = "Drive height";
  driveBox.hidden = true;
}

function setOverview() {
  exaggeration = 1;
  exagInput.value = "1";
  applyExaggeration();
  const mid = span * 0.5;
  let ground = 30;
  if (heights) {
    const j = (samples - 1) >> 1;
    const i = j;
    ground = heights[j * samples + i];
  }
  place(orbit.target, mid, mid, ground);
  orbit.theta = 0.35;
  orbit.phi = 1.02;
  orbit.radius = 5400;
  placeOrbit();
  updateReadouts();
}

function surfaceRadios() {
  return document.querySelectorAll('input[name="surface"]');
}

function setSurface(name) {
  if (!terrain) return;
  const map = name === "landcover" ? terrain.userData.landcover : terrain.userData.naip;
  if (map) terrain.material.map = map;
  terrain.material.needsUpdate = true;
  for (const input of surfaceRadios()) input.checked = input.value === name;
}

function layerOn(id, on) {
  const group = groups[id];
  if (group) group.visible = on;
  const input = layersEl.querySelector(`input[data-layer="${id}"]`);
  if (input && !input.disabled) input.checked = on;
}

function formatM(value) {
  if (value == null || Number.isNaN(value)) return "";
  if (Math.abs(value) >= 1000) return `${(value / 1000).toFixed(2)} km`;
  return `${Math.round(value)} m`;
}

function showInfo(feature) {
  if (!feature) {
    infoEl.innerHTML = '<p class="muted">Click a trail for its number, name, and attributes.</p>';
    return;
  }
  const title = feature.trail_number || feature.name || feature.id || "Feature";
  const rows = [];
  const add = (label, value) => {
    if (value == null || value === "") return;
    rows.push(`<dt>${label}</dt><dd>${value}</dd>`);
  };
  add("Name", feature.name);
  add("Number", feature.trail_number);
  add("Kind", feature.kind || feature.role);
  add("Class", feature.trail_class);
  add("Surface", feature.surface);
  add("Road", feature.highway);
  add("Length", feature.length_m != null ? formatM(feature.length_m) : "");
  if (feature.width_est_m != null) {
    const method = feature.width_method ? ` (${feature.width_method})` : "";
    add("Width", `${Number(feature.width_est_m).toFixed(1)} m${method}`);
  }
  if (feature.max_grade_pct != null) add("Max grade", `${feature.max_grade_pct}%`);
  add("Source", feature.source);
  if (feature.acres != null) add("Acres", Number(feature.acres).toFixed(0));
  infoEl.innerHTML = `<h2>${title}</h2><dl>${rows.join("")}</dl>`;
}

function selectFeature(feature) {
  if (selected && selected.mesh) selected.mesh.material = selected.material;
  selected = null;
  if (!feature) {
    showInfo(null);
    return;
  }
  const mesh = feature.mesh;
  if (mesh) {
    selected = { feature, mesh, material: mesh.material };
    mesh.material = materials.selected;
  } else {
    selected = { feature, mesh: null, material: null };
  }
  showInfo(feature);
}

function pointAt(xyz, distance) {
  const n = xyz.length / 3;
  let walked = 0;
  for (let i = 1; i < n; i++) {
    const de = xyz[i * 3] - xyz[(i - 1) * 3];
    const dn = xyz[i * 3 + 1] - xyz[(i - 1) * 3 + 1];
    const step = Math.hypot(de, dn);
    if (walked + step >= distance || i === n - 1) {
      const t = step > 1e-6 ? Math.min(1, (distance - walked) / step) : 0;
      return {
        east: xyz[(i - 1) * 3] + de * t,
        north: xyz[(i - 1) * 3 + 1] + dn * t,
        z: xyz[(i - 1) * 3 + 2] + (xyz[i * 3 + 2] - xyz[(i - 1) * 3 + 2]) * t,
        te: step > 1e-6 ? de / step : 0,
        tn: step > 1e-6 ? dn / step : 1,
      };
    }
    walked += step;
  }
  const last = n - 1;
  return {
    east: xyz[last * 3],
    north: xyz[last * 3 + 1],
    z: xyz[last * 3 + 2],
    te: 0,
    tn: 1,
  };
}

function findFeature(id) {
  const all = [];
  for (const group of Object.values(groups)) {
    const list = group.userData.features || [];
    all.push(...list);
  }
  const hits = all.filter(
    (feature) => feature.trail_number === id || feature.id === id || feature.name === id,
  );
  hits.sort((a, b) => (b.length_m || 0) - (a.length_m || 0));
  return hits[0] || null;
}

function longestOhv() {
  const list = (groups.ohv && groups.ohv.userData.features) || [];
  let best = null;
  for (const feature of list) {
    if (!best || feature.length_m > best.length_m) best = feature;
  }
  return best;
}

function poseDrive() {
  if (!drive) return;
  const feature = drive.feature;
  const length = Math.max(feature.length_m || 1, 1);
  const distance = Math.min(Math.max(drive.fraction, 0), 0.98) * length;
  const here = pointAt(feature.xyz, distance);
  const ahead = pointAt(feature.xyz, Math.min(distance + 22, length * 0.995));
  // Drawn trails are map ribbons about 7 m wide. An eye on the centerline at
  // 1.5 m looks into that ribbon. Sit just off its left side, on the ground,
  // and look at the trail ahead. Left of travel in east/north is (−tn, te).
  const shoulder = 6.5;
  const eyeEast = here.east - here.tn * shoulder;
  const eyeNorth = here.north + here.te * shoulder;
  // Stay at least as high as the trail itself, so a roadside dip does not
  // drop the eye under the ribbon.
  const eyeGround = Math.max(sampleHeight(eyeEast, eyeNorth), here.z);
  const eye = new THREE.Vector3();
  const look = new THREE.Vector3();
  place(eye, eyeEast, eyeNorth, eyeGround * exaggeration + EYE_M);
  place(look, ahead.east, ahead.north, ahead.z * exaggeration + 1);
  camera.position.copy(eye);
  camera.up.copy(UP);
  camera.lookAt(look);
  lookTarget.copy(look);
  drive.here = here;
  drive.eyeGround = eyeGround;
  alongInput.value = String(Math.round(drive.fraction * 1000));
  driveReadout.textContent = `${formatM(distance)} of ${formatM(length)} · ${feature.trail_number || feature.name || ""}`;
}

function enterDrive(feature, fraction) {
  const chosen = feature || (selected && selected.feature) || longestOhv();
  if (!chosen || !chosen.xyz) return;
  selectFeature(chosen);
  drive = { feature: chosen, fraction: fraction == null ? 0.35 : fraction };
  driveBtn.setAttribute("aria-pressed", "true");
  driveBtn.textContent = "Exit drive height";
  driveBox.hidden = false;
  poseDrive();
  updateReadouts();
}

function exitDrive() {
  if (!drive) return;
  drive = null;
  placeOrbit();
  updateReadouts();
}

function nudgeDrive(meters) {
  if (!drive) return;
  const length = Math.max(drive.feature.length_m || 1, 1);
  drive.fraction = Math.min(0.98, Math.max(0, drive.fraction + meters / length));
  poseDrive();
}

function focusTrail(id) {
  const feature = findFeature(id) || longestOhv();
  if (!feature) return null;
  exitDrive();
  selectFeature(feature);
  const mid = pointAt(feature.xyz, (feature.length_m || 1) * 0.5);
  place(orbit.target, mid.east, mid.north, mid.z * exaggeration);
  // Camera sits behind the direction of travel so the view looks along the trail.
  // theta 0 puts the camera on +Z (south) looking toward −Z (north).
  orbit.theta = Math.atan2(-mid.te, mid.tn);
  orbit.phi = 1.15;
  orbit.radius = 260;
  placeOrbit();
  selectFeature(feature);
  updateReadouts();
  return feature;
}

function tangent(xyz, i) {
  const n = xyz.length / 3;
  for (let k = 1; k < n; k++) {
    const a = Math.max(0, i - k);
    const b = Math.min(n - 1, i + k);
    const de = xyz[b * 3] - xyz[a * 3];
    const dn = xyz[b * 3 + 1] - xyz[a * 3 + 1];
    const len = Math.hypot(de, dn);
    if (len > 0.05) return [de / len, dn / len];
  }
  return [1, 0];
}

function makeRibbon(feature, halfWidth, material, bind) {
  const xyz = feature.xyz;
  const n = xyz.length / 3;
  const positions = new Float32Array(n * 2 * 3);
  const ground = new Float32Array(n * 2);
  for (let i = 0; i < n; i++) {
    const east = xyz[i * 3];
    const north = xyz[i * 3 + 1];
    const z = xyz[i * 3 + 2];
    const [te, tn] = tangent(xyz, i);
    const leftEast = -tn * halfWidth;
    const leftNorth = te * halfWidth;
    const y = z * exaggeration + LINE_LIFT;
    positions[i * 6] = east + leftEast;
    positions[i * 6 + 1] = y;
    positions[i * 6 + 2] = -(north + leftNorth);
    positions[i * 6 + 3] = east - leftEast;
    positions[i * 6 + 4] = y;
    positions[i * 6 + 5] = -(north - leftNorth);
    ground[i * 2] = z;
    ground[i * 2 + 1] = z;
  }
  const index = new Uint32Array((n - 1) * 6);
  let k = 0;
  for (let i = 0; i < n - 1; i++) {
    const a = i * 2;
    const b = a + 1;
    const c = a + 2;
    const d = a + 3;
    index[k++] = a;
    index[k++] = b;
    index[k++] = d;
    index[k++] = a;
    index[k++] = d;
    index[k++] = c;
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("ground", new THREE.BufferAttribute(ground, 1));
  geometry.setIndex(new THREE.BufferAttribute(index, 1));
  const normals = new Float32Array(n * 2 * 3);
  for (let i = 0; i < n * 2; i++) normals[i * 3 + 1] = 1;
  geometry.setAttribute("normal", new THREE.BufferAttribute(normals, 3));
  geometry.computeBoundingSphere();
  const mesh = new THREE.Mesh(geometry, material);
  if (bind) {
    mesh.userData.feature = feature;
    feature.mesh = mesh;
  }
  return mesh;
}

function applyLineHeights(group) {
  if (!group) return;
  for (const mesh of group.children) {
    const pos = mesh.geometry.attributes.position;
    const ground = mesh.geometry.attributes.ground;
    if (!ground) continue;
    for (let i = 0; i < pos.count; i++) {
      pos.setY(i, ground.getX(i) * exaggeration + LINE_LIFT);
    }
    pos.needsUpdate = true;
    mesh.geometry.computeBoundingSphere();
  }
}

function applyExaggeration() {
  exaggeration = Number(exagInput.value);
  const label = exaggeration.toFixed(1);
  exagLabel.textContent = exaggeration === 1 ? "1.0× true" : `${label}×`;
  if (terrain && heights) {
    const pos = terrain.geometry.attributes.position;
    for (let i = 0; i < pos.count; i++) pos.setY(i, heights[i] * exaggeration);
    pos.needsUpdate = true;
    terrain.geometry.computeVertexNormals();
    terrain.geometry.computeBoundingSphere();
  }
  if (water) water.position.y = (manifest.frame.lake_z_m || 0.75) * exaggeration;
  for (const id of Object.keys(groups)) applyLineHeights(groups[id]);
  applyTrees();
  if (drive) poseDrive();
  else if (orbit.target) {
    // Keep the orbit target on the exaggerated ground under its XZ.
    const east = orbit.target.x;
    const north = -orbit.target.z;
    orbit.target.y = sampleHeight(east, north) * exaggeration;
    placeOrbit();
    if (selected) selectFeature(selected.feature);
  }
}

function sampleHeight(east, north) {
  if (!heights) return 0;
  const spacing = span / (samples - 1);
  const x = Math.min(Math.max(east / spacing, 0), samples - 1);
  const y = Math.min(Math.max(north / spacing, 0), samples - 1);
  const x0 = Math.floor(x);
  const y0 = Math.floor(y);
  const x1 = Math.min(x0 + 1, samples - 1);
  const y1 = Math.min(y0 + 1, samples - 1);
  const tx = x - x0;
  const ty = y - y0;
  const h00 = heights[y0 * samples + x0];
  const h10 = heights[y0 * samples + x1];
  const h01 = heights[y1 * samples + x0];
  const h11 = heights[y1 * samples + x1];
  return h00 * (1 - tx) * (1 - ty) + h10 * tx * (1 - ty) + h01 * (1 - tx) * ty + h11 * tx * ty;
}

function applyTrees() {
  const mesh = groups.trees && groups.trees.userData.mesh;
  const records = groups.trees && groups.trees.userData.records;
  if (!mesh || !records) return;
  const dummy = new THREE.Object3D();
  const count = records.length / 4;
  for (let i = 0; i < count; i++) {
    const east = records[i * 4];
    const north = records[i * 4 + 1];
    const ground = records[i * 4 + 2];
    const treeHeight = records[i * 4 + 3];
    const radius = Math.max(1.4, treeHeight * 0.16);
    dummy.position.set(east, ground * exaggeration, -north);
    dummy.scale.set(radius, Math.max(treeHeight, 0.5) * exaggeration, radius);
    dummy.rotation.set(0, 0, 0);
    dummy.updateMatrix();
    mesh.setMatrixAt(i, dummy.matrix);
  }
  mesh.instanceMatrix.needsUpdate = true;
  mesh.computeBoundingSphere();
}

function lineMaterial(color, opacity) {
  return new THREE.MeshLambertMaterial({
    color,
    transparent: opacity < 1,
    opacity,
    depthWrite: opacity > 0.9,
    side: THREE.DoubleSide,
    polygonOffset: true,
    polygonOffsetFactor: -1,
    polygonOffsetUnits: -2,
  });
}

function buildLines(id, data, halfWidth, material) {
  const group = new THREE.Group();
  group.name = id;
  const features = [];
  for (const raw of data.features || []) {
    if (!raw.xyz || raw.xyz.length < 6) continue;
    const feature = raw;
    const mesh = makeRibbon(feature, halfWidth, material, true);
    group.add(mesh);
    features.push(feature);
  }
  group.userData.features = features;
  return group;
}

function buildWidths(data) {
  const group = new THREE.Group();
  group.name = "widths";
  const features = [];
  for (const raw of data.features || []) {
    if (!raw.xyz || raw.width_est_m == null) continue;
    const half = Math.max(Number(raw.width_est_m), 2) / 2;
    const measured = raw.width_method === "cross_section";
    const mesh = makeRibbon(raw, half, measured ? materials.widthMeasured : materials.widthGuess, false);
    group.add(mesh);
    features.push(raw);
  }
  group.userData.features = features;
  return group;
}

function buildWater() {
  const z = manifest.frame.lake_z_m || 0.75;
  const geometry = new THREE.PlaneGeometry(span, span);
  const material = new THREE.MeshLambertMaterial({
    color: 0x2f6f9a,
    transparent: true,
    opacity: 0.42,
    depthWrite: false,
    polygonOffset: true,
    polygonOffsetFactor: -1,
    polygonOffsetUnits: -4,
    side: THREE.FrontSide,
  });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.set(span / 2, z * exaggeration, -span / 2);
  mesh.name = "water";
  return mesh;
}

async function loadHeight(meta) {
  const response = await fetch(meta.terrain.height);
  if (!response.ok) throw new Error(`height ${response.status}`);
  const buffer = await response.arrayBuffer();
  samples = meta.frame.samples;
  span = meta.frame.span_m;
  const count = samples * samples;
  if (buffer.byteLength < count * 2) throw new Error("height file is short");
  const viewBytes = new DataView(buffer);
  const maxHeight = meta.frame.max_height_m;
  heights = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    heights[i] = (viewBytes.getUint16(i * 2, true) * maxHeight) / 65536;
  }
  const cells = samples - 1;
  const positions = new Float32Array(count * 3);
  const uvs = new Float32Array(count * 2);
  const spacing = span / cells;
  for (let j = 0; j < samples; j++) {
    for (let i = 0; i < samples; i++) {
      const id = j * samples + i;
      const east = i * spacing;
      const north = j * spacing;
      positions[id * 3] = east;
      positions[id * 3 + 1] = heights[id] * exaggeration;
      positions[id * 3 + 2] = -north;
      uvs[id * 2] = i / cells;
      uvs[id * 2 + 1] = j / cells;
    }
  }
  const index = new Uint32Array(cells * cells * 6);
  let k = 0;
  for (let j = 0; j < cells; j++) {
    for (let i = 0; i < cells; i++) {
      const a = j * samples + i;
      const b = a + 1;
      const c = a + samples + 1;
      const d = a + samples;
      index[k++] = a;
      index[k++] = b;
      index[k++] = c;
      index[k++] = a;
      index[k++] = c;
      index[k++] = d;
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
  geometry.setIndex(new THREE.BufferAttribute(index, 1));
  geometry.computeVertexNormals();
  const material = new THREE.MeshLambertMaterial({ color: 0xffffff });
  terrain = new THREE.Mesh(geometry, material);
  terrain.name = "terrain";
  scene.add(terrain);
}

function loadTexture(url) {
  return new Promise((resolve, reject) => {
    new THREE.TextureLoader().load(
      url,
      (texture) => {
        texture.colorSpace = THREE.SRGBColorSpace;
        texture.anisotropy = Math.min(8, renderer.capabilities.getMaxAnisotropy());
        resolve(texture);
      },
      undefined,
      reject,
    );
  });
}

async function loadTrees(entry) {
  const response = await fetch(entry.file);
  if (!response.ok) throw new Error(`trees ${response.status}`);
  const buffer = await response.arrayBuffer();
  const count = buffer.byteLength / 16;
  const viewBytes = new DataView(buffer);
  const records = new Float32Array(count * 4);
  for (let i = 0; i < count * 4; i++) records[i] = viewBytes.getFloat32(i * 4, true);
  const geometry = new THREE.ConeGeometry(1, 1, 6);
  geometry.translate(0, 0.5, 0);
  const material = new THREE.MeshLambertMaterial({ color: 0xffffff });
  const mesh = new THREE.InstancedMesh(geometry, material, count);
  const color = new THREE.Color();
  for (let i = 0; i < count; i++) {
    const treeHeight = records[i * 4 + 3];
    const shade = 0.35 + 0.65 * Math.min(treeHeight / 30, 1);
    color.setRGB(0.12 * shade, 0.42 * shade, 0.16 * shade);
    mesh.setColorAt(i, color);
  }
  if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  const group = new THREE.Group();
  group.add(mesh);
  group.userData.mesh = mesh;
  group.userData.records = records;
  group.userData.features = [];
  return group;
}

function addLayerToggle(entry) {
  const label = document.createElement("label");
  if (!entry.available) label.className = "off";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.dataset.layer = entry.id;
  input.disabled = !entry.available;
  input.checked = Boolean(entry.available && entry.on);
  input.addEventListener("change", () => {
    if (groups[entry.id]) groups[entry.id].visible = input.checked;
  });
  const swatch = document.createElement("span");
  swatch.className = "swatch";
  swatch.style.background = entry.color || "#888";
  const text = document.createElement("span");
  text.textContent = entry.label;
  label.append(input, swatch, text);
  if (!entry.available && entry.note) {
    const note = document.createElement("small");
    note.textContent = entry.note;
    label.append(note);
  }
  layersEl.append(label);
}

function pickAt(event) {
  const rect = canvas.getBoundingClientRect();
  pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
  pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(pointer, camera);
  const order = ["ohv", "paved", "rides", "offtrail", "boundary"];
  for (const id of order) {
    const group = groups[id];
    if (!group || !group.visible) continue;
    const hits = raycaster.intersectObjects(group.children, false);
    if (hits.length) return hits[0].object.userData.feature || null;
  }
  return null;
}

function worldPerPixel() {
  const dist = Math.max(camera.position.distanceTo(lookTarget), 1);
  const fov = THREE.MathUtils.degToRad(camera.fov);
  const height = renderer.domElement.clientHeight || 1;
  return (2 * Math.tan(fov / 2) * dist) / height;
}

function updateReadouts() {
  camera.updateMatrixWorld(true);
  const right = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 0);
  const screenUp = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 1);
  const sx = NORTH.dot(right);
  const sy = NORTH.dot(screenUp);
  northArrow.style.transform = `rotate(${Math.atan2(sx, sy)}rad)`;

  const metersPerPx = worldPerPixel();
  const raw = 140 * metersPerPx;
  const pow = 10 ** Math.floor(Math.log10(Math.max(raw, 1e-3)));
  let nice = pow;
  for (const mult of [1, 2, 5, 10]) {
    if (mult * pow <= raw * 1.35) nice = mult * pow;
  }
  const px = nice / metersPerPx;
  scaleBar.style.width = `${px.toFixed(1)}px`;
  scaleLabel.textContent = nice >= 1000 ? `${nice / 1000} km` : `${nice} m`;
}

function onPointerDown(event) {
  if (drive && event.button === 0) return;
  canvas.setPointerCapture(event.pointerId);
  canvas.dataset.drag = event.button === 2 || event.button === 1 ? "pan" : "orbit";
  canvas.dataset.x = String(event.clientX);
  canvas.dataset.y = String(event.clientY);
  canvas.dataset.downX = String(event.clientX);
  canvas.dataset.downY = String(event.clientY);
}

function onPointerMove(event) {
  const mode = canvas.dataset.drag;
  if (!mode) return;
  const x = Number(canvas.dataset.x);
  const y = Number(canvas.dataset.y);
  const dx = event.clientX - x;
  const dy = event.clientY - y;
  canvas.dataset.x = String(event.clientX);
  canvas.dataset.y = String(event.clientY);
  if (mode === "orbit") {
    orbit.theta -= dx * 0.005;
    orbit.phi = Math.min(1.45, Math.max(0.12, orbit.phi - dy * 0.003));
    placeOrbit();
    if (selected) selectFeature(selected.feature);
  } else {
    camera.updateMatrixWorld(true);
    const right = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 0);
    const screenUp = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 1);
    const scale = worldPerPixel();
    orbit.target.addScaledVector(right, -dx * scale);
    orbit.target.addScaledVector(screenUp, dy * scale);
    placeOrbit();
    if (selected) selectFeature(selected.feature);
  }
}

function onPointerUp(event) {
  const downX = Number(canvas.dataset.downX || event.clientX);
  const downY = Number(canvas.dataset.downY || event.clientY);
  const moved = Math.hypot(event.clientX - downX, event.clientY - downY);
  const wasOrbit = canvas.dataset.drag === "orbit";
  canvas.dataset.drag = "";
  if (wasOrbit && moved < 5 && !drive) {
    const feature = pickAt(event);
    if (feature) selectFeature(feature);
  }
}

function meanColumns(i0, i1) {
  let sum = 0;
  let n = 0;
  for (let j = 0; j < samples; j++) {
    for (let i = i0; i < i1; i++) {
      sum += heights[j * samples + i];
      n += 1;
    }
  }
  return sum / n;
}

function geometricNormalY() {
  const pos = terrain.geometry.attributes.position;
  const index = terrain.geometry.index;
  const a = new THREE.Vector3().fromBufferAttribute(pos, index.getX(0));
  const b = new THREE.Vector3().fromBufferAttribute(pos, index.getX(1));
  const c = new THREE.Vector3().fromBufferAttribute(pos, index.getX(2));
  const n = new THREE.Vector3().subVectors(b, a).cross(new THREE.Vector3().subVectors(c, a));
  return n.y;
}

function selfTest() {
  const checks = [];
  const check = (name, ok, detail) => {
    checks.push({ name, ok: Boolean(ok), detail: String(detail) });
  };
  const savedExag = exaggeration;
  const savedSurface = terrain.material.map === terrain.userData.landcover ? "landcover" : "naip";
  setExaggeration(1);
  setSurface("naip");
  setOverview();

  terrain.geometry.computeBoundingBox();
  const box = terrain.geometry.boundingBox;
  check("east span", Math.abs(box.min.x) < 1 && Math.abs(box.max.x - span) < 1, `${box.min.x.toFixed(1)}..${box.max.x.toFixed(1)}`);
  check("north is -z", Math.abs(box.max.z) < 1 && Math.abs(box.min.z + span) < 1, `${box.min.z.toFixed(1)}..${box.max.z.toFixed(1)}`);
  const ny = geometricNormalY();
  check("terrain normal +y", ny > 0, `ny=${ny.toFixed(3)}`);
  const pos = terrain.geometry.attributes.position;
  check("SW height matches bin", Math.abs(pos.getY(0) - heights[0]) < 1e-3, `${pos.getY(0).toFixed(2)}`);
  const west = meanColumns(0, Math.floor(samples / 10));
  const east = meanColumns(samples - Math.floor(samples / 10), samples);
  check("lake side is lower", west + 8 < east, `west ${west.toFixed(1)} east ${east.toFixed(1)}`);
  const zSpan = heights.reduce((m, v) => Math.max(m, v), 0) - heights.reduce((m, v) => Math.min(m, v), 99);
  check("relief present", zSpan > 40, `span ${zSpan.toFixed(1)} m`);

  water.updateMatrixWorld(true);
  const waterBox = new THREE.Box3().setFromObject(water);
  check(
    "water covers the square",
    Math.abs(waterBox.min.x) < 2 && Math.abs(waterBox.max.x - span) < 2 && Math.abs(waterBox.max.z) < 2 && Math.abs(waterBox.min.z + span) < 2,
    `${waterBox.min.x.toFixed(0)},${waterBox.min.z.toFixed(0)} .. ${waterBox.max.x.toFixed(0)},${waterBox.max.z.toFixed(0)}`,
  );

  // Camera due south of the center looks north, so the arrow points up the screen.
  place(orbit.target, span / 2, span / 2, 40);
  orbit.theta = 0;
  orbit.phi = 1.0;
  orbit.radius = 2500;
  placeOrbit();
  updateReadouts();
  const angle = rotationRadians(northArrow);
  check("north arrow points up when looking north", Math.abs(Math.atan2(Math.sin(angle), Math.cos(angle))) < 0.2, `angle ${angle.toFixed(3)}`);
  const barPx = parseFloat(scaleBar.style.width);
  check("scale bar", barPx > 40 && barPx < 500, `${scaleLabel.textContent} / ${barPx.toFixed(0)} px`);

  const feature = focusTrail("YQMYM04") || focusTrail("BQ7B7303");
  check("focus trail", Boolean(feature), feature ? feature.trail_number : "none");
  if (feature) {
    const fwd = new THREE.Vector3();
    camera.getWorldDirection(fwd);
    fwd.y = 0;
    fwd.normalize();
    const mid = pointAt(feature.xyz, feature.length_m * 0.5);
    const travel = new THREE.Vector3(mid.te, 0, -mid.tn).normalize();
    check("close-up looks along the trail", fwd.dot(travel) > 0.8, `dot ${fwd.dot(travel).toFixed(2)}`);
    const aim = new THREE.Vector3();
    place(aim, mid.east, mid.north, mid.z * exaggeration + LINE_LIFT);
    raycaster.set(camera.position, aim.clone().sub(camera.position).normalize());
    const hits = raycaster.intersectObject(feature.mesh, false);
    check("ray hits the focused trail", hits.length > 0, `hits ${hits.length}`);
  }

  setSurface("landcover");
  check("land-cover map", terrain.material.map === terrain.userData.landcover, terrain.material.map ? "set" : "missing");
  setSurface("naip");
  check("photo map", terrain.material.map === terrain.userData.naip, "set");

  setExaggeration(2);
  check("exaggeration doubles height", Math.abs(pos.getY(0) - heights[0] * 2) < 1e-2, `${pos.getY(0).toFixed(2)}`);
  setExaggeration(savedExag);

  const trail = findFeature("YQMYM04");
  if (trail) {
    enterDrive(trail, 0.4);
    const got = camera.position.y;
    const expect = drive.eyeGround * exaggeration + EYE_M;
    check("drive eye is 1.5 m up", Math.abs(got - expect) < 0.05, `y ${got.toFixed(3)} expect ${expect.toFixed(3)}`);
    const dir = new THREE.Vector3();
    camera.getWorldDirection(dir);
    dir.y = 0;
    dir.normalize();
    const travel = new THREE.Vector3(drive.here.te, 0, -drive.here.tn).normalize();
    check("drive looks along the trail", dir.dot(travel) > 0.8, `dot ${dir.dot(travel).toFixed(3)}`);
    const atRibbon = new THREE.Vector3();
    place(atRibbon, drive.here.east, drive.here.north, drive.here.z * exaggeration + LINE_LIFT);
    raycaster.set(camera.position, atRibbon.clone().sub(camera.position).normalize());
    const driveHits = raycaster.intersectObject(trail.mesh, false);
    check("drive ray hits the trail", driveHits.length > 0, `hits ${driveHits.length}`);
    exitDrive();
  }

  layerOn("ohv", false);
  check("trails can hide", groups.ohv && groups.ohv.visible === false, String(groups.ohv && groups.ohv.visible));
  layerOn("ohv", true);

  setSurface(savedSurface);
  setOverview();
  const failed = checks.filter((item) => !item.ok);
  return { ok: failed.length === 0, failed: failed.length, checks };
}

function rotationRadians(element) {
  const transform = getComputedStyle(element).transform;
  if (!transform || transform === "none") return 0;
  const values = transform.match(/matrix\(([^)]+)\)/);
  if (!values) return 0;
  const parts = values[1].split(",").map(Number);
  return Math.atan2(parts[1], parts[0]);
}

function setExaggeration(value) {
  exagInput.value = String(value);
  applyExaggeration();
}

function projectFeature(feature, fraction) {
  const at = pointAt(feature.xyz, (feature.length_m || 1) * fraction);
  const world = new THREE.Vector3();
  place(world, at.east, at.north, at.z * exaggeration + LINE_LIFT);
  world.project(camera);
  const rect = canvas.getBoundingClientRect();
  return {
    x: (world.x * 0.5 + 0.5) * rect.width + rect.left,
    y: (-world.y * 0.5 + 0.5) * rect.height + rect.top,
    ndcZ: world.z,
  };
}

canvas.addEventListener("pointerdown", onPointerDown);
canvas.addEventListener("pointermove", onPointerMove);
canvas.addEventListener("pointerup", onPointerUp);
canvas.addEventListener("pointercancel", () => {
  canvas.dataset.drag = "";
});
canvas.addEventListener("contextmenu", (event) => event.preventDefault());
canvas.addEventListener(
  "wheel",
  (event) => {
    event.preventDefault();
    if (drive) {
      nudgeDrive(event.deltaY * 0.08);
      return;
    }
    orbit.radius = Math.min(14000, Math.max(12, orbit.radius * Math.exp(event.deltaY * 0.001)));
    placeOrbit();
    if (selected) selectFeature(selected.feature);
  },
  { passive: false },
);

exagInput.addEventListener("input", () => {
  const fraction = drive ? drive.fraction : null;
  const feature = drive ? drive.feature : null;
  applyExaggeration();
  if (feature) enterDrive(feature, fraction);
});
alongInput.addEventListener("input", () => {
  if (!drive) return;
  drive.fraction = Number(alongInput.value) / 1000;
  poseDrive();
});
driveBtn.addEventListener("click", () => {
  if (drive) exitDrive();
  else enterDrive(selected && selected.feature, 0.35);
});
window.addEventListener("keydown", (event) => {
  if (!drive) return;
  if (event.key === "Escape") exitDrive();
  if (event.key === "ArrowRight" || event.key === "ArrowUp") nudgeDrive(12);
  if (event.key === "ArrowLeft" || event.key === "ArrowDown") nudgeDrive(-12);
});
for (const input of surfaceRadios()) {
  input.addEventListener("change", () => {
    if (input.checked) setSurface(input.value);
  });
}
window.addEventListener("resize", resize);

function frame() {
  requestAnimationFrame(frame);
  updateReadouts();
  sun.position.set(span * 0.5 + 800, 1800, -span * 0.5 + 600);
  sun.target.position.set(span * 0.5, 40, -span * 0.5);
  renderer.render(scene, camera);
}

async function main() {
  resize();
  frame();
  const response = await fetch("layers.json");
  if (!response.ok) throw new Error("layers.json");
  manifest = await response.json();
  footEl.textContent = `${manifest.frame.crs} · SW ${manifest.frame.origin_sw_easting} E, ${manifest.frame.origin_sw_northing} N · heights above ${manifest.frame.z_offset_navd88_m} m NAVD88`;
  await loadHeight(manifest);
  const naipUrl = manifest.terrain.naip;
  const coverUrl = manifest.terrain.landcover;
  const [naip, cover] = await Promise.all([
    naipUrl ? loadTexture(naipUrl) : Promise.resolve(null),
    coverUrl ? loadTexture(coverUrl) : Promise.resolve(null),
  ]);
  terrain.userData.naip = naip;
  terrain.userData.landcover = cover;
  terrain.material.map = naip || cover;
  terrain.material.needsUpdate = true;
  const photoRadio = document.querySelector('input[value="naip"]');
  const coverRadio = document.querySelector('input[value="landcover"]');
  if (!naip && photoRadio) photoRadio.disabled = true;
  if (!cover && coverRadio) coverRadio.disabled = true;

  materials.ohv = lineMaterial(0xe37b1a, 1);
  materials.paved = lineMaterial(0xd5d8de, 1);
  materials.boundary = lineMaterial(0xffffff, 1);
  materials.camp = lineMaterial(0x7ec8ff, 1);
  materials.rides = lineMaterial(0x3dff8a, 1);
  materials.offtrail = lineMaterial(0xff4ad8, 0.9);
  materials.selected = lineMaterial(0xfff1a8, 1);
  materials.widthMeasured = lineMaterial(0xffb000, 0.55);
  materials.widthGuess = lineMaterial(0x9aa0a6, 0.28);

  const jsonCache = new Map();
  async function loadJson(url) {
    if (!jsonCache.has(url)) {
      jsonCache.set(
        url,
        fetch(url).then((res) => {
          if (!res.ok) throw new Error(url);
          return res.json();
        }),
      );
    }
    return jsonCache.get(url);
  }

  for (const entry of manifest.layers) {
    addLayerToggle(entry);
    if (!entry.available) continue;
    try {
      if (entry.kind === "water") {
        water = buildWater();
        const group = new THREE.Group();
        group.add(water);
        group.userData.features = [];
        groups.water = group;
      } else if (entry.kind === "trees") {
        groups.trees = await loadTrees(entry);
        applyTrees();
      } else if (entry.kind === "widths") {
        const data = await loadJson(entry.file);
        groups.widths = buildWidths(data);
      } else if (entry.kind === "lines") {
        const data = await loadJson(entry.file);
        let material = materials.ohv;
        let half = 3.5;
        if (entry.id === "paved") {
          material = materials.paved;
          half = 8;
        } else if (entry.id === "boundary") {
          material = materials.boundary;
          half = 7;
        } else if (entry.id === "rides") {
          material = materials.rides;
          half = 3;
        } else if (entry.id === "offtrail") {
          material = materials.offtrail;
          half = 2.5;
        }
        groups[entry.id] = buildLines(entry.id, data, half, material);
        if (entry.id === "boundary") {
          for (const mesh of groups.boundary.children) {
            if (mesh.userData.feature && mesh.userData.feature.role === "campground") {
              mesh.material = materials.camp;
            }
          }
        }
      }
      if (groups[entry.id]) {
        groups[entry.id].visible = Boolean(entry.on);
        scene.add(groups[entry.id]);
      }
    } catch (error) {
      entry.available = false;
      const input = layersEl.querySelector(`input[data-layer="${entry.id}"]`);
      if (input) {
        input.disabled = true;
        input.checked = false;
        input.parentElement.classList.add("off");
      }
      console.error(entry.id, error);
    }
  }

  setOverview();
  statusEl.textContent = `${samples - 1} cells across ${span.toFixed(0)} m · lake at ${manifest.frame.lake_z_m} m`;
  window.__viewer = {
    ready: true,
    selfTest,
    setOverview,
    focusTrail,
    driveTrail: (id, fraction) => enterDrive(findFeature(id) || longestOhv(), fraction),
    exitDrive,
    setSurface,
    setLayer: layerOn,
    setExaggeration,
    projectFeature,
    infoText: () => infoEl.innerText,
  };
}

main().catch((error) => {
  console.error(error);
  statusEl.textContent = `Could not load the map: ${error.message || error}`;
  window.__viewer = { ready: false, error: String(error) };
});

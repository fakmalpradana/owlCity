// 3D viewer with two sources, one camera.
//
// Datasets imported through citydb-tool have a 3D Tiles cache: the real LOD2 or
// LOD3 surfaces from the source CityGML, loaded as glTF. Datasets without one
// fall back to extruding the derived footprint by its derived height.
//
// Per-building colour comes from the tile's own feature ids: pg2b3dm writes one
// primitive with a _FEATURE_ID_0 vertex attribute and an EXT_structural_metadata
// property table holding building_key. Reading it is what lets a highlight from
// chat land on the right walls and roof.
//
// ponytail: hand-rolled orbit instead of vendoring OrbitControls, and every tile
// is loaded at once instead of streaming by geometric error. These datasets are
// a handful of tiles; add a tile-streaming renderer when one stops fitting.
import * as THREE from "./vendor/three.module.min.js";
import { GLTFLoader } from "./vendor/GLTFLoader.js";

const BASE = new THREE.Color(0x4a5568);
const PICKED = new THREE.Color(0xf0b23c);
const HIGHLIGHT = new THREE.Color(0x4c9ffe);

// 3D Tiles content is glTF, so its node transform rotates the ECEF coordinates
// pg2b3dm wrote into glTF's Y-up convention; a viewer is expected to undo that
// before applying the tile transform. Skipping it leaves "up" pointing sideways,
// and a 225 m tower renders as a 225 m horizontal slab.
const Y_UP_TO_ECEF = new THREE.Matrix4().set(
  1, 0, 0, 0,
  0, 0, -1, 0,
  0, 1, 0, 0,
  0, 0, 0, 1,
);

// The tools address a split building as "logical:<base>" and a whole one as
// "<base>"; a tile only ever carries the base. One rule, stated once.
const baseKey = (id) => String(id ?? "").replace(/^logical:/, "");

// glTF component types we need to read a string property table.
const UINT8 = 5121;
const UINT32 = 5125;

function readAccessor(json, buffer, index) {
  const accessor = json.accessors[index];
  const view = json.bufferViews[accessor.bufferView];
  const offset = (view.byteOffset ?? 0) + (accessor.byteOffset ?? 0);
  const Type = accessor.componentType === UINT8 ? Uint8Array : Uint32Array;
  return new Type(buffer, offset, accessor.count);
}

function readBufferView(json, buffer, index) {
  const view = json.bufferViews[index];
  return new Uint8Array(buffer, view.byteOffset ?? 0, view.byteLength);
}

// EXT_structural_metadata stores strings as one blob plus an offsets array.
function readStringProperty(json, buffer, property, count) {
  const values = readBufferView(json, buffer, property.values);
  const offsets = new Uint32Array(
    buffer,
    json.bufferViews[property.stringOffsets].byteOffset ?? 0,
    count + 1,
  );
  const decoder = new TextDecoder();
  const strings = [];
  for (let i = 0; i < count; i += 1) {
    strings.push(decoder.decode(values.subarray(offsets[i], offsets[i + 1])));
  }
  return strings;
}

// The property table lives in the glb JSON chunk, which GLTFLoader does not
// expose, so read the container directly. Cheap: header plus two chunk lengths.
function featureKeysOf(glb) {
  const header = new DataView(glb);
  const jsonLength = header.getUint32(12, true);
  const json = JSON.parse(new TextDecoder().decode(new Uint8Array(glb, 20, jsonLength)));
  const binaryOffset = 20 + jsonLength + 8;
  const metadata = json.extensions?.EXT_structural_metadata;
  const table = metadata?.propertyTables?.[0];
  if (!table?.properties?.building_key) return null;
  const binary = glb.slice(binaryOffset);
  return {
    keys: readStringProperty(json, binary, table.properties.building_key, table.count),
    readFeatureIds: (accessorIndex) => readAccessor(json, binary, accessorIndex),
  };
}

export function createViewer(container, onPick) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0b0e12);

  const camera = new THREE.PerspectiveCamera(50, 1, 1, 20000);
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  container.append(renderer.domElement);

  scene.add(new THREE.HemisphereLight(0xbfd4ff, 0x20262e, 1.1));
  const sun = new THREE.DirectionalLight(0xffffff, 1.5);
  sun.position.set(-0.6, 1, 0.4);
  scene.add(sun);

  let grid = null;
  let meshes = [];
  // Extruded mode: one mesh per building. Tiled mode: one mesh per tile, with a
  // vertex colour per feature. Both keep the same buildingId vocabulary.
  let tiled = false;
  // Tiles carry no height; the derived numbers come from app.building_profile.
  let tileHeights = new Map();
  const target = new THREE.Vector3();
  const orbit = { azimuth: -0.9, elevation: 0.65, distance: 600 };

  function place() {
    camera.position.set(
      target.x + orbit.distance * Math.cos(orbit.elevation) * Math.sin(orbit.azimuth),
      target.y + orbit.distance * Math.sin(orbit.elevation),
      target.z + orbit.distance * Math.cos(orbit.elevation) * Math.cos(orbit.azimuth),
    );
    camera.lookAt(target);
  }

  function resize() {
    const { clientWidth: width, clientHeight: height } = container;
    if (!width || !height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }

  function render() {
    resize();
    place();
    renderer.render(scene, camera);
  }

  // Orbit, zoom, and pick. Threshold keeps a small drag from counting as a click.
  let dragging = null;
  renderer.domElement.addEventListener("pointerdown", (event) => {
    dragging = { x: event.clientX, y: event.clientY, moved: 0 };
    renderer.domElement.setPointerCapture(event.pointerId);
  });
  renderer.domElement.addEventListener("pointermove", (event) => {
    if (!dragging) return;
    const dx = event.clientX - dragging.x;
    const dy = event.clientY - dragging.y;
    dragging.moved += Math.abs(dx) + Math.abs(dy);
    dragging.x = event.clientX;
    dragging.y = event.clientY;
    orbit.azimuth -= dx * 0.005;
    orbit.elevation = Math.max(0.05, Math.min(1.5, orbit.elevation + dy * 0.005));
    render();
  });
  renderer.domElement.addEventListener("pointerup", (event) => {
    const wasClick = dragging && dragging.moved < 6;
    dragging = null;
    if (!wasClick) return;
    const rect = renderer.domElement.getBoundingClientRect();
    const pointer = new THREE.Vector2(
      ((event.clientX - rect.left) / rect.width) * 2 - 1,
      -((event.clientY - rect.top) / rect.height) * 2 + 1,
    );
    const raycaster = new THREE.Raycaster();
    raycaster.setFromCamera(pointer, camera);
    const hit = raycaster.intersectObjects(meshes, false)[0];
    const info = hit ? pickInfo(hit) : null;
    paintPicked(info ? info.buildingId : null);
    onPick(info);
  });
  renderer.domElement.addEventListener("wheel", (event) => {
    event.preventDefault();
    orbit.distance = Math.max(5, Math.min(20000, orbit.distance * (1 + event.deltaY * 0.001)));
    render();
  }, { passive: false });
  addEventListener("resize", render);

  let picked = null;
  let highlighted = new Set();

  function pickInfo(hit) {
    if (!tiled) return hit.object.userData;
    // In a tile the hit face belongs to one feature; its vertex carries the id.
    const featureIds = hit.object.userData.featureIds;
    const keys = hit.object.userData.keys;
    const buildingId = keys[featureIds[hit.face.a]];
    return {
      buildingId,
      logicalName: buildingId,
      heightM: tileHeights.get(buildingId) ?? null,
    };
  }

  function colorOf(id) {
    if (id === picked) return PICKED;
    return highlighted.has(id) ? HIGHLIGHT : BASE;
  }

  function repaint() {
    for (const mesh of meshes) {
      if (!tiled) {
        mesh.material.color.copy(colorOf(mesh.userData.buildingId));
        continue;
      }
      const { featureIds, keys } = mesh.userData;
      const colors = mesh.geometry.getAttribute("color");
      // One colour lookup per feature, then written per vertex: the per-feature
      // count is in the hundreds, the vertex count in the hundreds of thousands.
      const perFeature = keys.map((key) => colorOf(key));
      for (let i = 0; i < featureIds.length; i += 1) {
        const color = perFeature[featureIds[i]] ?? BASE;
        colors.setXYZ(i, color.r, color.g, color.b);
      }
      colors.needsUpdate = true;
    }
    render();
  }

  function paintPicked(id) {
    picked = id;
    repaint();
  }

  function clear() {
    for (const mesh of meshes) {
      mesh.geometry.dispose();
      mesh.material.dispose();
      scene.remove(mesh);
    }
    meshes = [];
    if (grid) { scene.remove(grid); grid.dispose?.(); grid = null; }
    picked = null;
    highlighted = new Set();
    tiled = false;
    tileHeights = new Map();
  }

  function fitTo(span) {
    grid = new THREE.GridHelper(Math.max(span * 1.4, 100), 28, 0x2a323d, 0x1b222b);
    scene.add(grid);
    target.set(0, 0, 0);
    orbit.distance = span * 0.9;
    orbit.elevation = 0.45;
  }

  function load(data) {
    clear();
    for (const building of data.buildings) {
      const shape = new THREE.Shape(
        building.ring.map(([x, y]) => new THREE.Vector2(x, y)),
      );
      const geometry = new THREE.ExtrudeGeometry(shape, {
        depth: Math.max(building.heightM ?? 1, 0.5),
        bevelEnabled: false,
      });
      // Footprints are XY in metres; rotate so the extrusion points up (+Y).
      geometry.rotateX(-Math.PI / 2);
      const mesh = new THREE.Mesh(
        geometry,
        new THREE.MeshLambertMaterial({ color: BASE.clone() }),
      );
      mesh.userData = {
        buildingId: building.buildingId,
        logicalName: building.logicalName,
        heightM: building.heightM,
      };
      meshes.push(mesh);
      scene.add(mesh);
    }
    fitTo(Math.max(...(data.extentM ?? [400]), 100));
    render();
    return meshes.length;
  }

  // Tile vertices are ECEF metres offset by the tileset transform, so "up" is
  // the ellipsoid normal at the site, not any global axis. Without this basis
  // the whole city renders on a tilted plane.
  function localFrame(translation) {
    const origin = new THREE.Vector3(translation[12], translation[13], translation[14]);
    const A = 6378137.0;         // WGS84 semi-major axis
    const B = 6356752.314245;    // WGS84 semi-minor axis
    const up = new THREE.Vector3(origin.x / (A * A), origin.y / (A * A), origin.z / (B * B))
      .normalize();
    const east = new THREE.Vector3(0, 0, 1).cross(up).normalize();
    const north = new THREE.Vector3().crossVectors(up, east).normalize();
    // Rows east/up/-north: ENU straight into the viewer's Y-up, right-handed.
    return new THREE.Matrix4().set(
      east.x, east.y, east.z, 0,
      up.x, up.y, up.z, 0,
      -north.x, -north.y, -north.z, 0,
      0, 0, 0, 1,
    );
  }

  // Tiles are ECEF metres around the tileset transform. Recentre on the model so
  // the same orbit camera works, and rotate into the local ENU frame.
  async function loadTiles(baseUrl, manifest, heights = new Map()) {
    clear();
    tiled = true;
    tileHeights = heights;
    const loader = new GLTFLoader();
    const centre = new THREE.Vector3();
    let buildings = new Set();

    for (const path of manifest.content) {
      const glb = await (await fetch(`${baseUrl}/${path}`)).arrayBuffer();
      const table = featureKeysOf(glb);
      const gltf = await loader.parseAsync(glb.slice(0), "");
      gltf.scene.updateMatrixWorld(true);
      gltf.scene.traverse((node) => {
        if (!node.isMesh) return;
        const geometry = node.geometry.clone();
        // Node transform first (glTF Y-up), then back to ECEF for the ENU basis.
        geometry.applyMatrix4(node.matrixWorld);
        geometry.applyMatrix4(Y_UP_TO_ECEF);
        const ids = geometry.getAttribute("_feature_id_0");
        if (!table || !ids) return;
        // getX, not .array: pg2b3dm interleaves POSITION, NORMAL and the feature
        // id, and .array on an interleaved attribute is the whole buffer.
        const featureIds = new Uint32Array(ids.count);
        for (let i = 0; i < ids.count; i += 1) featureIds[i] = ids.getX(i);
        geometry.setAttribute(
          "color",
          new THREE.BufferAttribute(new Float32Array(ids.count * 3), 3),
        );
        const mesh = new THREE.Mesh(
          geometry,
          new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }),
        );
        mesh.userData = { featureIds, keys: table.keys };
        for (const key of table.keys) buildings.add(key);
        meshes.push(mesh);
        scene.add(mesh);
      });
    }
    if (!meshes.length) return 0;

    // ECEF -> local: shift by the model centre, then rotate into the ENU frame.
    const box = new THREE.Box3();
    for (const mesh of meshes) box.expandByObject(mesh);
    box.getCenter(centre);
    const toLocal = localFrame(manifest.transform)
      .multiply(new THREE.Matrix4().makeTranslation(-centre.x, -centre.y, -centre.z));
    for (const mesh of meshes) {
      mesh.geometry.applyMatrix4(toLocal);
      mesh.geometry.computeVertexNormals();
    }
    const local = new THREE.Box3();
    for (const mesh of meshes) local.expandByObject(mesh);
    const size = local.getSize(new THREE.Vector3());
    fitTo(Math.max(size.x, size.z, 50));
    grid.position.y = local.min.y;
    repaint();
    return buildings.size;
  }

  function highlight(ids) {
    highlighted = new Set(tiled ? [...ids].map(baseKey) : ids);
    picked = null;
    repaint();
    if (!tiled) {
      return meshes.filter((mesh) => highlighted.has(mesh.userData.buildingId)).length;
    }
    const matched = new Set();
    for (const mesh of meshes) {
      for (const key of mesh.userData.keys) if (highlighted.has(key)) matched.add(key);
    }
    return matched.size;
  }

  return { load, loadTiles, highlight, clear, render, count: () => meshes.length };
}

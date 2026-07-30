// Minimal 3D viewer: extrudes CityGML footprints by their derived height.
//
// ponytail: hand-rolled orbit instead of vendoring OrbitControls, and extruded
// footprints instead of a 3D Tiles pipeline. Swap in real LOD2/LOD3 meshes when
// the citydb-tool geometry path lands.
import * as THREE from "./vendor/three.module.min.js";

const BASE = 0x4a5568;
const PICKED = 0xf0b23c;
const HIGHLIGHT = 0x4c9ffe;

export function createViewer(container, onPick) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0b0e12);
  scene.fog = new THREE.Fog(0x0b0e12, 400, 1600);

  const camera = new THREE.PerspectiveCamera(50, 1, 1, 8000);
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  container.append(renderer.domElement);

  scene.add(new THREE.HemisphereLight(0xbfd4ff, 0x20262e, 1.1));
  const sun = new THREE.DirectionalLight(0xffffff, 1.5);
  sun.position.set(-0.6, 1, 0.4);
  scene.add(sun);

  let grid = null;
  let meshes = [];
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
    paintPicked(hit ? hit.object.userData.buildingId : null);
    onPick(hit ? hit.object.userData : null);
  });
  renderer.domElement.addEventListener("wheel", (event) => {
    event.preventDefault();
    orbit.distance = Math.max(30, Math.min(4000, orbit.distance * (1 + event.deltaY * 0.001)));
    render();
  }, { passive: false });
  addEventListener("resize", render);

  let picked = null;
  let highlighted = new Set();

  function colorOf(id) {
    if (id === picked) return PICKED;
    return highlighted.has(id) ? HIGHLIGHT : BASE;
  }

  function repaint() {
    for (const mesh of meshes) mesh.material.color.setHex(colorOf(mesh.userData.buildingId));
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
        new THREE.MeshLambertMaterial({ color: BASE }),
      );
      mesh.userData = {
        buildingId: building.buildingId,
        logicalName: building.logicalName,
        heightM: building.heightM,
      };
      meshes.push(mesh);
      scene.add(mesh);
    }
    const span = Math.max(...(data.extentM ?? [400]), 100);
    grid = new THREE.GridHelper(span * 1.4, 28, 0x2a323d, 0x1b222b);
    scene.add(grid);
    target.set(0, 0, 0);
    orbit.distance = span * 1.1;
    render();
    return meshes.length;
  }

  function highlight(ids) {
    highlighted = new Set(ids);
    picked = null;
    repaint();
    return meshes.filter((mesh) => highlighted.has(mesh.userData.buildingId)).length;
  }

  return { load, highlight, clear, render, count: () => meshes.length };
}

/* OwlCity 3D viewer, on CesiumJS with an OpenStreetMap basemap.
 *
 * Cesium replaced a hand-written three.js renderer that did the same two jobs:
 * draw 3D Tiles, and fall back to extruded footprints for datasets that have no
 * tiles yet. Cesium does both natively and georeferences them, so the buildings
 * now sit on a real map instead of floating over a grid — and the file is a
 * third of the size of the code it replaced, with three vendored libraries
 * (three.js, GLTFLoader, BufferGeometryUtils) deleted.
 *
 * The public interface is unchanged, so index.html did not have to move:
 *   createViewer(container, onPick) ->
 *     { load, loadTiles, highlight, clear, render, count, setTheme }
 */

const BASE_DAY = window.Cesium.Color.fromCssColorString("#8c98a8");
const BASE_NIGHT = window.Cesium.Color.fromCssColorString("#7f8ea3");
const PICKED = window.Cesium.Color.fromCssColorString("#f0932c");
const HIGHLIGHT = window.Cesium.Color.fromCssColorString("#2f7de1");

// Tool results name buildings as "logical:xyz"; the tiles carry the bare key.
const baseKey = (id) => String(id ?? "").replace(/^logical:/, "");

// pg2b3dm writes this into EXT_structural_metadata for every feature.
const FEATURE_KEY = "building_key";

export function createViewer(container, onPick) {
  const Cesium = window.Cesium;

  const viewer = new Cesium.Viewer(container, {
    // Our own OSM layer, so Cesium never reaches for an Ion asset and the app
    // needs no access token.
    baseLayer: new Cesium.ImageryLayer(
      new Cesium.OpenStreetMapImageryProvider({
        url: "https://tile.openstreetmap.org/",
        // OSM has no tiles past z19. Without this cap Cesium keeps asking for
        // deeper levels as the camera descends, every request 404s, and the
        // basemap goes blank exactly when you zoom in to look at a building.
        maximumLevel: 19,
      }),
    ),
    // Ellipsoid, not Ion world terrain: the models carry their own elevation and
    // terrain would be one more network dependency.
    terrainProvider: new Cesium.EllipsoidTerrainProvider(),
    baseLayerPicker: false,
    geocoder: false,
    homeButton: false,
    sceneModePicker: false,
    navigationHelpButton: false,
    fullscreenButton: false,
    animation: false,
    timeline: false,
    // Our own panel shows the picked building; Cesium's would cover the map.
    infoBox: false,
    selectionIndicator: false,
    // The credit container stays: OSM's licence requires attribution.
  });

  viewer.scene.globe.depthTestAgainstTerrain = false;
  viewer.scene.skyAtmosphere.show = true;

  let tileset = null;
  let buildingCount = 0;
  let dark = false;
  let picked = null;
  let highlighted = new Set();
  // Bumped whenever the colours change, so tileVisible only recolours a tile
  // when something actually moved. It fires every frame for every visible tile.
  let generation = 0;

  const baseColor = () => (dark ? BASE_NIGHT : BASE_DAY);

  function colorFor(key) {
    if (key && key === picked) return PICKED;
    return key && highlighted.has(key) ? HIGHLIGHT : baseColor();
  }

  function paintTile(tile) {
    if (tile._owlGeneration === generation) return;
    tile._owlGeneration = generation;
    const content = tile.content;
    for (let i = 0; i < content.featuresLength; i += 1) {
      const feature = content.getFeature(i);
      feature.color = colorFor(baseKey(feature.getProperty(FEATURE_KEY)));
    }
  }

  function repaint() {
    generation += 1;
    for (const entity of viewer.entities.values) {
      if (!entity.polygon) continue;
      entity.polygon.material = colorFor(entity.id).withAlpha(0.92);
    }
    viewer.scene.requestRender();
  }

  // --- picking ---------------------------------------------------------------

  const handler = new Cesium.ScreenSpaceEventHandler(viewer.scene.canvas);
  handler.setInputAction((movement) => {
    const hit = viewer.scene.pick(movement.position);
    let key = null;
    let heightM = null;
    if (hit instanceof Cesium.Cesium3DTileFeature) {
      key = baseKey(hit.getProperty(FEATURE_KEY));
      heightM = heights.get(key) ?? null;
    } else if (Cesium.defined(hit) && typeof hit.id === "string") {
      key = hit.id;
      heightM = heights.get(key) ?? null;
    } else if (Cesium.defined(hit) && hit.id && typeof hit.id.id === "string") {
      key = hit.id.id;
      heightM = heights.get(key) ?? null;
    }
    picked = key;
    repaint();
    onPick(key ? { buildingId: key, logicalName: key, heightM } : null);
  }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

  // Heights never come from the geometry: they are the derived numbers in
  // app.building_profile, which is the only figure the Copilot is allowed to cite.
  let heights = new Map();

  // --- loading ---------------------------------------------------------------

  /** Put the camera a sensible distance from a point, looking down at 45°. */
  function lookAt([longitude, latitude], extentM) {
    // Far enough that the whole extent fits, with a floor so a single building
    // does not put the camera inside its own roof.
    // 1.1x rather than 1.6x: these are 3-30 m buildings, and framing the whole
    // extent from too far up renders them as specks on the basemap.
    const range = Math.max(extentM * 1.1, 260);
    // setView, not flyTo. A camera flight is a tween, and tweens only advance
    // while the clock animates — which `animation: false` turns off. flyTo
    // therefore did nothing at all and the camera sat at Cesium's default view
    // over North America. setView has no such dependency.
    viewer.camera.setView({
      destination: Cesium.Cartesian3.fromDegrees(longitude, latitude, range),
      orientation: {
        heading: Cesium.Math.toRadians(20),
        pitch: Cesium.Math.toRadians(-45),
        roll: 0,
      },
    });
  }

  function clear() {
    viewer.entities.removeAll();
    if (tileset) {
      viewer.scene.primitives.remove(tileset);
      tileset = null;
    }
    heights = new Map();
    highlighted = new Set();
    picked = null;
    buildingCount = 0;
  }

  /** Extruded footprints, for datasets that have no 3D Tiles yet. */
  function load(data) {
    clear();
    const buildings = data?.buildings ?? [];
    const anchor = data?.originWgs84;
    if (!buildings.length || !anchor) return 0;

    // The rings are metres relative to `origin`. Placing them in an east-north-up
    // frame at the origin's real position is exact at the centre and off by
    // centimetres at the edge of a district, which no viewer can show.
    const frame = Cesium.Transforms.eastNorthUpToFixedFrame(
      Cesium.Cartesian3.fromDegrees(anchor[0], anchor[1], 0),
    );

    for (const building of buildings) {
      const key = baseKey(building.buildingId);
      if (building.heightM != null) heights.set(key, building.heightM);
      const positions = building.ring.map((point) =>
        Cesium.Matrix4.multiplyByPoint(
          frame, new Cesium.Cartesian3(point[0], point[1], 0), new Cesium.Cartesian3(),
        ),
      );
      if (positions.length < 3) continue;
      viewer.entities.add({
        id: key,
        polygon: {
          hierarchy: new Cesium.PolygonHierarchy(positions),
          height: 0,
          // A footprint with no derived height still has to be visible.
          extrudedHeight: building.heightM ?? 3,
          material: baseColor().withAlpha(0.92),
          outline: true,
          outlineColor: Cesium.Color.fromCssColorString("#00000055"),
        },
      });
      buildingCount += 1;
    }
    // Not viewer.flyTo(entities): that waits for the polygon visualizers to
    // exist and quietly gives up if they are not ready within a few seconds,
    // which left the camera parked in space. The dataset extent already tells
    // us where to stand.
    lookAt(anchor, Math.max(data.extentM?.[0] ?? 0, data.extentM?.[1] ?? 0));
    return buildingCount;
  }

  /** The real CityGML surfaces, as 3D Tiles built by pg2b3dm. */
  async function loadTiles(tilesUrl, _manifest, derivedHeights) {
    clear();
    heights = new Map(
      [...(derivedHeights ?? new Map())].map(([key, value]) => [baseKey(key), value]),
    );
    tileset = await Cesium.Cesium3DTileset.fromUrl(`${tilesUrl}/tileset.json`);
    viewer.scene.primitives.add(tileset);
    tileset.tileVisible.addEventListener(paintTile);
    await viewer.zoomTo(tileset);
    buildingCount = heights.size;
    return buildingCount;
  }

  function highlight(ids) {
    highlighted = new Set((ids ?? []).map(baseKey));
    picked = null;
    repaint();
    return highlighted.size;
  }

  function setTheme(isDark) {
    dark = isDark;
    repaint();
  }

  return {
    load,
    loadTiles,
    highlight,
    clear,
    // Cesium drives its own render loop; kept so index.html need not care.
    render: () => viewer.scene.requestRender(),
    count: () => buildingCount,
    setTheme,
  };
}

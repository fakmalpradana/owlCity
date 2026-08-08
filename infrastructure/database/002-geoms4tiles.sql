-- Flat, tileable view of the city model for pg2b3dm.
--
-- 3DCityDB keeps LOD2 geometry on the boundary-surface features, not on the
-- building, so a tile builder reading citydb.geometry_data straight sees walls
-- and roofs with no idea which building they belong to. This view resolves each
-- surface back to its owning building and exposes the same key the Copilot's
-- tools answer with, so a highlight from chat can find its triangles.
--
-- building_key is the building name with the _FLOOR/_WALL/_ROOF suffix removed:
-- the one grouping rule, shared with scripts/derive_building_heights.py.
--
-- Owned by owlcity_tool. It is a read-only projection: dropping and recreating
-- it costs nothing and loses nothing.
CREATE OR REPLACE VIEW citydb.geoms4tiles AS
WITH owner AS (
    SELECT gd.id AS geometry_id,
           gd.geometry,
           COALESCE(parent.id, f.id) AS building_id,
           COALESCE(parent.objectid, f.objectid) AS building_objectid,
           COALESCE(parent.lineage, f.lineage) AS lineage,
           o.classname
      FROM citydb.geometry_data gd
      JOIN citydb.feature f ON f.id = gd.feature_id
      JOIN citydb.objectclass o ON o.id = f.objectclass_id
      LEFT JOIN citydb.property b ON b.val_feature_id = f.id AND b.name = 'boundary'
      LEFT JOIN citydb.feature parent ON parent.id = b.feature_id
     WHERE gd.geometry IS NOT NULL AND f.termination_date IS NULL
)
SELECT w.geometry_id AS id,
       -- pg2b3dm expects 4326 and converts to ECEF itself.
       ST_Transform(w.geometry, 4326) AS geom,
       w.lineage,
       w.classname,
       w.building_objectid AS objectid,
       regexp_replace(
           COALESCE((SELECT n.val_string FROM citydb.property n
                      WHERE n.feature_id = w.building_id AND n.name = 'name'
                        AND n.parent_id IS NULL LIMIT 1), w.building_objectid),
           '_(FLOOR|WALL|ROOF)$', '') AS building_key
  FROM owner w;

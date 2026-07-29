import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from station_collapse.impact import IMPACT_INPUT_COLUMNS
from station_collapse.impact_data import (
    FreightHub,
    LineFeature,
    N13_ELIGIBLE_WIDTH_CODES,
    RailContext,
    _a33_rings,
    _angle_difference,
    _canonical_source_digest,
    _facility_road_connection,
    _freight_service_evidence,
    _line_features_from_geojson_archives,
    _line_crosses_ring,
    _load_hospitals,
    _load_ports,
    _load_shelters,
    _n13_meshes_for_station,
    _normalize_freight_name,
    _official_timetable_line,
    _parallel_coverage_ratio,
    _parse_current_freight_names,
    fourth_mesh_centroid,
    point_to_segment_distance_m,
    primary_mesh_code,
    verify_source_lock,
    write_indicator_csv,
)


class ImpactDataTest(unittest.TestCase):
    def test_primary_and_fourth_mesh_coordinates(self):
        self.assertEqual(primary_mesh_code(35.681236, 139.767125), "5339")
        lat, lon = fourth_mesh_centroid("533946111")
        self.assertTrue(35.0 < lat < 36.0)
        self.assertTrue(139.0 < lon < 140.0)

    def test_mesh_validation_rejects_invalid_codes(self):
        for code in ("", "5339461", "53394610", "533946110", "abcdefghi"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                fourth_mesh_centroid(code)

    def test_point_to_segment_distance(self):
        distance = point_to_segment_distance_m(
            35.0,
            139.0,
            (138.99, 35.01),
            (139.01, 35.01),
        )
        self.assertAlmostEqual(distance, 1112, delta=10)

    def test_parallel_angle_is_direction_independent(self):
        self.assertEqual(_angle_difference(10, 170), 20)
        self.assertEqual(_angle_difference(10, 190), 0)
        self.assertEqual(_angle_difference(0, 90), 90)

    def test_hazard_intersection_detects_crossing_and_containment(self):
        ring = ((0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0), (0.0, 0.0))
        self.assertTrue(_line_crosses_ring(((-1.0, 1.0), (3.0, 1.0)), ring))
        self.assertTrue(_line_crosses_ring(((0.5, 0.5), (1.5, 1.5)), ring))
        self.assertFalse(_line_crosses_ring(((-2.0, -2.0), (-1.0, -1.0)), ring))
        self.assertFalse(_line_crosses_ring(((-2.0, 0.0), (-1.0, 0.0)), ring))

    def test_a33_parser_preserves_curve_children_until_surface(self):
        xml = b'''<?xml version="1.0" encoding="UTF-8"?>
<Dataset xmlns:gml="http://schemas.opengis.net/gml/3.2.1"
 xmlns:xlink="http://www.w3.org/1999/xlink">
 <gml:Curve gml:id="curve-1"><gml:segments><gml:LineStringSegment>
  <gml:posList>35 139 35 140 36 140 35 139</gml:posList>
 </gml:LineStringSegment></gml:segments></gml:Curve>
 <gml:Surface gml:id="surface-1"><gml:patches><gml:PolygonPatch>
  <gml:exterior><gml:Ring><gml:curveMember xlink:href="#curve-1"/></gml:Ring></gml:exterior>
 </gml:PolygonPatch></gml:patches></gml:Surface>
</Dataset>'''
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        archive = Path(temporary.name) / "a33.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("A33.xml", xml)
        self.assertEqual(
            _a33_rings(archive),
            [((139.0, 35.0), (140.0, 35.0), (140.0, 36.0), (139.0, 35.0))],
        )

    def test_freight_service_requires_a_nearby_hub_on_the_same_line(self):
        context = RailContext(
            next_distance_m={},
            adjacent_station_ids={},
            bearing_degrees={},
            station_lines={"JRE_0001": ("東北線",)},
            line_geometries={},
            route_restricted_fallback_station_ids=(),
        )
        station = {"station_id": "JRE_0001", "lat": "35", "lon": "139"}
        hubs = (
            FreightHub("新幹線貨物", "31", 35.0, 139.001, True, "東北新幹線"),
            FreightHub("遠方貨物", "31", 36.0, 140.0, True, "東北線"),
        )
        self.assertEqual(_freight_service_evidence(station, hubs, context)[0], 0)

        local = FreightHub("近隣貨物", "31", 35.0, 139.001, True, "東北線")
        has_service, evidence, distance = _freight_service_evidence(
            station, (*hubs, local), context
        )
        self.assertEqual(has_service, 1)
        self.assertIn("近隣貨物", evidence)
        self.assertLess(distance, 3_000)

    def test_official_non_jr_east_freight_line_is_not_reassigned_by_proximity(self):
        context = RailContext(
            next_distance_m={},
            adjacent_station_ids={},
            bearing_degrees={},
            station_lines={"JRE_0001": ("東北線",)},
            line_geometries={
                "東北線": (((139.0, 35.0), (140.0, 35.0)),),
                "中央線": (((139.0, 36.0), (140.0, 36.0)),),
            },
            route_restricted_fallback_station_ids=(),
        )
        third_sector = FreightHub(
            "貨物駅A", "31", 35.0, 139.5, True, "青い森鉄道線"
        )
        jr_east = FreightHub("貨物駅B", "31", 35.0, 139.5, True, "東北線")
        station = {"station_id": "JRE_0001", "lat": "35", "lon": "139.5"}
        has_service, evidence, _ = _freight_service_evidence(
            station, (third_sector, jr_east), context
        )
        self.assertEqual(has_service, 1)
        self.assertIn("貨物駅B", evidence)

    def test_n13_width_codes_and_parallel_coverage_match_the_spec(self):
        self.assertEqual(N13_ELIGIBLE_WIDTH_CODES, {"3", "4", "5"})
        short = _parallel_coverage_ratio(
            35.0,
            139.0,
            35.0,
            139.01,
            ((139.0, 35.0), (139.003, 35.0)),
        )
        long = _parallel_coverage_ratio(
            35.0,
            139.0,
            35.0,
            139.01,
            ((138.999, 35.0), (139.011, 35.0)),
        )
        self.assertLess(short, 0.5)
        self.assertAlmostEqual(long, 1.0)

    def test_freight_connection_requires_one_road_feature_near_both_ends(self):
        station = {"station_id": "JRE_0001", "lat": "35", "lon": "139"}
        facility = {"name": "港", "lat": 35.0, "lon": 139.03}

        def line(coordinates):
            return LineFeature(
                coordinates=coordinates,
                properties={},
                min_lon=min(point[0] for point in coordinates),
                max_lon=max(point[0] for point in coordinates),
                min_lat=min(point[1] for point in coordinates),
                max_lat=max(point[1] for point in coordinates),
            )

        disconnected = {
            "13": (
                line(((138.99, 35.0), (139.005, 35.0))),
                line(((139.025, 35.0), (139.04, 35.0))),
            )
        }
        self.assertEqual(
            _facility_road_connection(station, (facility,), disconnected),
            (float("inf"), ""),
        )
        connected = {
            "13": (line(((138.99, 35.0), (139.04, 35.0))),)
        }
        distance, evidence = _facility_road_connection(
            station, (facility,), connected
        )
        self.assertLess(distance, 5_000)
        self.assertIn("same-important-logistics-road", evidence)

    def test_n10_loader_excludes_uncommissioned_lines(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        features = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"N01_009": "供用中"},
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[139, 35], [140, 35]],
                    },
                },
                {
                    "type": "Feature",
                    "properties": {"N01_009": "事業中"},
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[139, 36], [140, 36]],
                    },
                },
            ],
        }
        with zipfile.ZipFile(directory / "n10_02.zip", "w") as archive:
            archive.writestr("n10.geojson", json.dumps(features))
        with patch("station_collapse.impact_data.PREFECTURE_CODES", ("02",)):
            loaded = _line_features_from_geojson_archives(directory, "n10")
        self.assertEqual(len(loaded["02"]), 1)

    def test_shelters_are_deduplicated_and_missing_municipality_is_supplemented(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        raw = root / "raw"
        reference = root / "reference"
        raw.mkdir()
        reference.mkdir()
        (raw / "shelters.csv").write_text(
            "都道府県名及び市町村名,施設・場所名,緯度,経度\n"
            "青森県青森市,避難所A,35,139\n"
            "青森県青森市,避 難所A,35,139\n",
            encoding="utf-8",
        )
        (reference / "impact_shelter_supplement.csv").write_text(
            "municipality,facility_name,address,lat,lon,source_url,coordinate_source\n"
            "新潟県阿賀町,避難所B,住所,37,139.4,https://example.test,GSI\n",
            encoding="utf-8",
        )
        (reference / "impact_shelter_missing_municipalities.csv").write_text(
            "municipality,station_ids,source_url\n"
            "新潟県阿賀町,JRE_0001,https://example.test\n",
            encoding="utf-8",
        )
        points, metrics = _load_shelters(raw, reference)
        self.assertEqual(len(points), 2)
        self.assertEqual(metrics["shelter_duplicate_rows_removed"], 1)
        self.assertEqual(metrics["shelter_supplement_count"], 1)

    def test_invalid_hospital_coordinate_uses_only_a_pinned_correction(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        raw = root / "raw"
        reference = root / "reference"
        raw.mkdir()
        reference.mkdir()
        hospital_csv = (
            "ID,都道府県コード,正式名称,所在地,所在地座標（緯度）,所在地座標（経度）\n"
            "0001,02,病院A,青森県青森市,0,0\n"
        )
        with zipfile.ZipFile(raw / "hospitals.zip", "w") as archive:
            archive.writestr("hospitals.csv", hospital_csv)
        (reference / "impact_hospital_coordinate_corrections.csv").write_text(
            "id,name,address,lat,lon,source_url\n"
            "0001,病院A,青森県青森市,40.8,140.7,https://example.test\n",
            encoding="utf-8",
        )
        points, corrected = _load_hospitals(raw, reference)
        self.assertEqual(points, [{"lat": 40.8, "lon": 140.7}])
        self.assertEqual(corrected, 1)

    def test_ports_include_non_international_strategic_classes(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        raw = Path(temporary.name)
        xml = '''<?xml version="1.0" encoding="UTF-8"?>
<Dataset xmlns:gml="http://www.opengis.net/gml/3.2"
 xmlns:xlink="http://www.w3.org/1999/xlink">
 <gml:Point gml:id="point-1"><gml:pos>35 139</gml:pos></gml:Point>
 <PortAndHarbor><position xlink:href="#point-1"/><portName>地方港</portName>
 <portAndHarborType1>3</portAndHarborType1></PortAndHarbor>
</Dataset>'''
        with zipfile.ZipFile(raw / "c02.zip", "w") as archive:
            archive.writestr("C02-14-g.xml", xml)
        self.assertEqual(_load_ports(raw)[0]["name"], "地方港")

    def test_source_lock_detects_raw_file_tampering(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        raw = root / "raw"
        raw.mkdir()
        station_master = root / "stations.csv"
        station_master.write_text("station_id\nJRE_0001\n", encoding="utf-8")
        source_path = raw / "source.bin"
        source_path.write_bytes(b"official snapshot")
        reference_path = root / "reference.csv"
        reference_path.write_bytes(b"pinned correction")
        source = {
            "filename": "source.bin",
            "url": "https://example.test/source.bin",
            "sha256": hashlib.sha256(b"official snapshot").hexdigest(),
            "size_bytes": len(b"official snapshot"),
        }
        (raw / "manifest.json").write_text(
            json.dumps({"sources": [source]}), encoding="utf-8"
        )
        lock = {
            "station_master_sha256": hashlib.sha256(
                station_master.read_bytes()
            ).hexdigest(),
            "reference_files": {
                "reference.csv": hashlib.sha256(
                    reference_path.read_bytes()
                ).hexdigest()
            },
            "manifests": {
                "manifest.json": {
                    "source_count": 1,
                    "sources_sha256": _canonical_source_digest([source]),
                }
            },
        }
        lock_path = root / "lock.json"
        lock_path.write_text(json.dumps(lock), encoding="utf-8")
        self.assertEqual(
            verify_source_lock(station_master, raw, lock_path),
            {"source.bin": source["sha256"]},
        )
        alternate_reference = root / "alternate-reference"
        alternate_reference.mkdir()
        (alternate_reference / "reference.csv").write_bytes(b"tampered correction")
        with self.assertRaisesRegex(ValueError, "source lock"):
            verify_source_lock(
                station_master,
                raw,
                lock_path,
                reference_directory=alternate_reference,
            )
        source_path.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "size does not match"):
            verify_source_lock(station_master, raw, lock_path)

    def test_n13_mesh_margin_includes_station_mesh(self):
        meshes = _n13_meshes_for_station(35.681236, 139.767125)
        self.assertIn("5339", meshes)
        self.assertGreaterEqual(len(meshes), 1)

    def test_freight_name_normalization(self):
        self.assertEqual(_normalize_freight_name("盛岡貨物\nターミナル"), "盛岡貨物")
        self.assertEqual(_normalize_freight_name("東青森駅"), "東青森")

    def test_timetable_line_parser_accepts_spacing_but_not_index_entry(self):
        document = (
            "索引 盛岡貨物ターミナル 20 "
            "\u00a0盛 岡 貨 物 タ ー ミ ナ ル\u00a0 ( 東 北 線 ) 2018"
        )
        self.assertEqual(
            _official_timetable_line(document, "盛岡貨物ターミナル"), "東北線"
        )

    def test_freight_table_does_not_carry_target_prefecture_into_other_regions(self):
        document = """<table>
        <tr><th>都道府県</th><th>駅名</th></tr>
        <tr><td>青森県</td><td>八戸貨物</td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
        <tr><td>北海道</td><td>札幌貨物ターミナル</td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
        <tr><td>北旭川</td><td>住所</td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
        </table>"""
        self.assertEqual(_parse_current_freight_names(document), {"八戸貨物": True})

    def test_indicator_writer_uses_fixed_columns_and_refuses_overwrite(self):
        row = {column: 0 for column in IMPACT_INPUT_COLUMNS}
        row["station_id"] = "JRE_0001"
        row["distance_to_parallel_road_m"] = ""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        output = Path(temporary.name) / "impact_indicators.csv"
        self.assertEqual(write_indicator_csv(output, [row]), 1)
        with self.assertRaises(FileExistsError):
            write_indicator_csv(output, [row])


if __name__ == "__main__":
    unittest.main()

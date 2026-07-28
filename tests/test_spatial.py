import unittest

from station_collapse.spatial import haversine_m, spatial_join


class SpatialJoinTest(unittest.TestCase):
    def test_haversine_known_latitude_distance(self):
        self.assertAlmostEqual(haversine_m(35.0, 139.0, 35.001, 139.0), 111.2, delta=0.2)

    def test_counts_and_sums_points_inside_radius(self):
        stations = [{"station_id": "JRE_0001", "lat": 35.0, "lon": 139.0}]
        points = [
            {"lat": 35.001, "lon": 139.0, "population": 10},
            {"lat": 35.01, "lon": 139.0, "population": 20},
        ]

        result = spatial_join(stations, points, 500, value_field="population")

        self.assertEqual(
            result,
            [{"station_id": "JRE_0001", "count": 1, "value_sum": 10.0}],
        )

    def test_emits_zero_for_station_with_no_nearby_points(self):
        result = spatial_join(
            [{"station_id": "JRE_0001", "lat": 35.0, "lon": 139.0}],
            [{"lat": 36.0, "lon": 140.0}],
            500,
        )
        self.assertEqual(result[0]["count"], 0)

    def test_rejects_missing_coordinates(self):
        with self.assertRaisesRegex(ValueError, "lat"):
            spatial_join(
                [{"station_id": "JRE_0001", "lat": 35.0, "lon": 139.0}],
                [{"lon": 139.0}],
                500,
            )


if __name__ == "__main__":
    unittest.main()

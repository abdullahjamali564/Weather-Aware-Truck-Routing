from datetime import datetime, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from .views import (
    classify_condition,
    classify_metric_condition,
    osrm_routes,
    rank_routes,
    sample_checkpoints,
    summarize_route,
)


ARRIVAL_WEATHER = {'wind': 0, 'rain': 0, 'snow': 0}
HOURLY_FORECAST = [
    {'hour': hour, 'wind': 90 if hour == 24 else 0, 'rain': 0, 'snow': 0}
    for hour in range(49)
]


class RiskRuleTests(SimpleTestCase):
    def test_wind_speed_over_fifty_four_is_no_travel(self):
        self.assertEqual(classify_condition(55, 0, 0, 20000), 'No Travel')

    def test_heavy_load_reduces_wind_threshold(self):
        self.assertEqual(classify_condition(45, 0, 0, 30001), 'No Travel')
        self.assertEqual(classify_condition(35, 0, 0, 40001), 'Severe')
        self.assertEqual(classify_condition(54.5, 0, 0, 30001), 'No Travel')

    def test_rain_is_ranked_above_low_conditions(self):
        self.assertEqual(classify_condition(20, 0.25, 0, 20000), 'High')
        self.assertEqual(classify_condition(20, 1.01, 0, 20000), 'No Travel')

    def test_metric_weather_and_load_preserve_original_thresholds(self):
        self.assertEqual(classify_metric_condition(88.51392, 0, 0, 10000), 'No Travel')
        self.assertEqual(classify_metric_condition(72.42048, 0, 0, 14000), 'No Travel')
        self.assertEqual(classify_metric_condition(40, 25.4, 0, 10000), 'Severe')
        self.assertEqual(classify_metric_condition(40, 25.401, 0, 10000), 'No Travel')
        self.assertEqual(classify_metric_condition(20, 0, 7.7, 10000), 'No Travel')

    def test_exact_load_cutoff_does_not_apply_heavy_load_rule(self):
        self.assertEqual(classify_metric_condition(72.42048, 0, 0, 30000 * 0.45359237), 'Severe')

    @patch('api.views.weather_at', return_value={'arrival': ARRIVAL_WEATHER, 'forecast': HOURLY_FORECAST})
    def test_checkpoint_intervals_follow_the_three_required_mile_choices(self, _weather_at):
        route = {
            'geometry': {'coordinates': [[0, 0], [2, 0]]},
            'duration': 3600,
        }
        expected = {10: [10, 20, 30], 25: [25, 50, 75], 50: [50, 100]}
        for interval, expected_miles in expected.items():
            with self.subTest(interval=interval):
                checkpoints = sample_checkpoints(
                    route,
                    interval_miles=interval,
                    departure=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    forecast_start=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    load_kg=1000,
                )
                self.assertEqual([point['mile'] for point in checkpoints[:len(expected_miles)]], expected_miles)
                self.assertGreater(checkpoints[-1]['mile'], expected_miles[-1])
        self.assertEqual(len(checkpoints[0]['forecast']), 49)
        self.assertEqual(checkpoints[0]['forecast'][24]['risk'], 'No Travel')

    def test_route_risk_totals_include_the_first_checkpoint_segment(self):
        route = {'distance': 30000, 'duration': 3600, 'geometry': {'coordinates': []}}
        checkpoints = [
            {'mile': 10, 'risk': 'High'},
            {'mile': 20, 'risk': 'Severe'},
            {'mile': 30, 'risk': 'Low'},
        ]
        summary = summarize_route(route, checkpoints, 0)
        self.assertEqual(summary['highMiles'], 10)
        self.assertEqual(summary['severeMiles'], 10)

    def test_route_ranking_uses_each_required_tie_breaker_in_order(self):
        routes = [
            {'id': 0, 'severeMiles': 0, 'highMiles': 5, 'averageRisk': 3, 'durationMinutes': 100},
            {'id': 1, 'severeMiles': 1, 'highMiles': 0, 'averageRisk': 1, 'durationMinutes': 1},
            {'id': 2, 'severeMiles': 0, 'highMiles': 2, 'averageRisk': 4, 'durationMinutes': 2},
            {'id': 3, 'severeMiles': 0, 'highMiles': 2, 'averageRisk': 3, 'durationMinutes': 4},
            {'id': 4, 'severeMiles': 0, 'highMiles': 2, 'averageRisk': 3, 'durationMinutes': 3},
        ]
        ranked = rank_routes(routes)
        self.assertEqual([route['id'] for route in ranked], [4, 3, 2, 0, 1])
        self.assertTrue(ranked[0]['recommended'])
        self.assertEqual([route['rank'] for route in ranked], [1, 2, 3, 4, 5])

    @patch('api.views.route_via')
    @patch('api.views.requests.get')
    def test_router_fills_missing_alternatives_with_valid_via_routes(self, get, route_via):
        routes = [
            {'distance': 10000, 'geometry': {'coordinates': [[0, 0], [0.1, 0]]}},
            {'distance': 20000, 'geometry': {'coordinates': [[0, 0], [0, 0.1], [0.1, 0]]}},
            {'distance': 30000, 'geometry': {'coordinates': [[0, 0], [0.1, 0.2], [0.1, 0]]}},
        ]
        get.return_value.json.return_value = {'routes': routes[:2]}
        route_via.return_value = [routes[2]]

        result = osrm_routes((0, 0), (0.1, 0.1))

        self.assertEqual(len(result), 3)
        self.assertEqual([route['distance'] for route in result], [10000, 20000, 30000])

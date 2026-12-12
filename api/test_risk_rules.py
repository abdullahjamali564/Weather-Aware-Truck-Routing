import json
from datetime import datetime, timezone
from unittest.mock import patch

import requests
from django.core.cache import cache
from django.test import SimpleTestCase

from .views import (
    classify_condition,
    classify_metric_condition,
    fetch_weather_forecasts,
    geocode,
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
    def test_wind_threshold_boundaries(self):
        cases = (
            (24.999, 'Low'),
            (25, 'Moderate'),
            (34.999, 'Moderate'),
            (35, 'High'),
            (44.999, 'High'),
            (45, 'Severe'),
            (54.999, 'Severe'),
            (55, 'No Travel'),
        )
        for wind, expected in cases:
            with self.subTest(wind=wind):
                self.assertEqual(classify_condition(wind, 0, 0, 20000), expected)

    def test_load_wind_cutoffs_are_strict(self):
        self.assertEqual(classify_condition(45, 0, 0, 30000), 'Severe')
        self.assertEqual(classify_condition(45, 0, 0, 30000.001), 'No Travel')
        self.assertEqual(classify_condition(35, 0, 0, 40000), 'High')
        self.assertEqual(classify_condition(35, 0, 0, 40000.001), 'Severe')

    def test_rain_threshold_boundaries(self):
        self.assertEqual(classify_condition(20, 0.099, 0, 20000), 'Low')
        self.assertEqual(classify_condition(20, 0.10, 0, 20000), 'Moderate')
        self.assertEqual(classify_condition(20, 0.25, 0, 20000), 'High')
        self.assertEqual(classify_condition(20, 0.50, 0, 20000), 'Severe')
        self.assertEqual(classify_condition(20, 1.00, 0, 20000), 'Severe')
        self.assertEqual(classify_condition(20, 1.001, 0, 20000), 'No Travel')

    def test_snow_threshold_boundaries(self):
        self.assertEqual(classify_condition(20, 0, 0.499, 20000), 'Low')
        self.assertEqual(classify_condition(20, 0, 0.50, 20000), 'Moderate')
        self.assertEqual(classify_condition(20, 0, 1.00, 20000), 'High')
        self.assertEqual(classify_condition(20, 0, 2.00, 20000), 'Severe')
        self.assertEqual(classify_condition(20, 0, 3.00, 20000), 'Severe')
        self.assertEqual(classify_condition(20, 0, 3.001, 20000), 'No Travel')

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

    @patch('api.views.fetch_weather_forecasts', side_effect=lambda samples: [None] * len(samples))
    @patch('api.views.weather_at', return_value={'arrival': ARRIVAL_WEATHER, 'forecast': HOURLY_FORECAST})
    def test_checkpoint_intervals_follow_the_three_required_mile_choices(self, _weather_at, _fetch_weather):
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

    @patch('api.views.requests.get')
    @patch('api.views.cache')
    def test_weather_forecasts_are_batched_and_cached(self, weather_cache, get):
        hourly = {'time': ['2026-01-01T00:00'], 'windspeed_10m': [10], 'rain': [0], 'snowfall': [0]}
        weather_cache.get.side_effect = [None, None, hourly, hourly]
        get.return_value.json.return_value = [{'hourly': hourly}, {'hourly': hourly}]
        samples = [
            ([68.419321, 30.687871], 10, datetime(2026, 1, 1, tzinfo=timezone.utc)),
            ([68.5, 31.0], 20, datetime(2026, 1, 1, tzinfo=timezone.utc)),
        ]

        forecasts = fetch_weather_forecasts(samples)

        self.assertEqual(len(forecasts), 2)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs['params']['latitude'], '30.688,31.000')
        self.assertEqual(get.call_args.kwargs['params']['longitude'], '68.419,68.500')
        self.assertEqual(weather_cache.set.call_count, 2)
        self.assertEqual(fetch_weather_forecasts(samples), [hourly, hourly])
        self.assertEqual(get.call_count, 1)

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
        self.assertEqual(osrm_routes((0, 0), (0.1, 0.1)), result)
        self.assertEqual(get.call_count, 1)

    @patch('api.views.requests.get')
    def test_geocoding_results_are_cached_case_insensitively(self, get):
        get.return_value.json.return_value = [{'lon': '73.05', 'lat': '31.55'}]

        self.assertEqual(geocode('Lahore'), (73.05, 31.55))
        self.assertEqual(geocode('lahore'), (73.05, 31.55))

        self.assertEqual(get.call_count, 1)


class RouteEndpointHardeningTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def post_route(self, payload):
        return self.client.post(
            '/api/routes/',
            data=json.dumps(payload),
            content_type='application/json',
        )

    def test_rejects_non_text_locations_and_unbounded_or_non_finite_loads(self):
        base_payload = {
            'origin': 'Lahore',
            'destination': 'Islamabad',
            'departure': '2026-12-12T20:00',
            'loadWeight': '18000',
        }
        cases = (
            ({**base_payload, 'origin': 10}, 'must be text'),
            ({**base_payload, 'origin': 'x' * 121}, '120 characters'),
            ({**base_payload, 'loadWeight': 'NaN'}, 'Load weight'),
            ({**base_payload, 'loadWeight': 'inf'}, 'Load weight'),
            ({**base_payload, 'loadWeight': '100001'}, 'Load weight'),
        )
        for payload, expected_error in cases:
            with self.subTest(payload=payload):
                response = self.post_route(payload)
                self.assertEqual(response.status_code, 400)
                self.assertIn(expected_error, response.json()['error'])

    def test_rejects_oversized_request_body(self):
        response = self.client.post(
            '/api/routes/',
            data=' ' * 16_385,
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 413)

    @patch('api.views.ROUTE_RATE_LIMIT', 1)
    def test_rate_limit_returns_429_and_retry_after(self):
        payload = {'origin': '', 'destination': '', 'departure': '', 'loadWeight': '1'}

        self.assertEqual(self.post_route(payload).status_code, 400)
        limited_response = self.post_route(payload)

        self.assertEqual(limited_response.status_code, 429)
        self.assertEqual(limited_response['Retry-After'], '60')

    @patch('api.views.geocode', side_effect=requests.Timeout('provider detail'))
    def test_provider_errors_are_logged_but_not_returned_to_the_client(self, _geocode):
        payload = {
            'origin': 'Lahore',
            'destination': 'Islamabad',
            'departure': '2026-12-12T20:00',
            'loadWeight': '18000',
        }

        response = self.post_route(payload)

        self.assertEqual(response.status_code, 502)
        self.assertNotIn('provider detail', response.content.decode())

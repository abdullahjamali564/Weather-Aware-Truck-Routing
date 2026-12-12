import hashlib
import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests
from django.core.cache import cache
from django.conf import settings
from django.http import FileResponse
from django.http import JsonResponse
from django.http import Http404
from django.utils import timezone
from django.views import View
from django.views.decorators.csrf import csrf_exempt


logger = logging.getLogger(__name__)

RISK_ORDER = {'Low': 1, 'Moderate': 2, 'High': 3, 'Severe': 4, 'No Travel': 5}
RISK_COLORS = {
    'Low': '#16a34a',
    'Moderate': '#eab308',
    'High': '#f97316',
    'Severe': '#dc2626',
    'No Travel': '#7e22ce',
}
KG_PER_POUND = 0.45359237
MM_PER_INCH = 25.4
CM_PER_INCH = 2.54
FORECAST_HOURS = 48
WEATHER_BATCH_SIZE = 50
WEATHER_CACHE_SECONDS = 900
GEOCODE_CACHE_SECONDS = 86400
ROUTE_CACHE_SECONDS = 900
ROUTE_RATE_LIMIT = 10
ROUTE_RATE_WINDOW_SECONDS = 60
MAX_REQUEST_BODY_BYTES = 16_384
MAX_LOCATION_LENGTH = 120
MAX_LOAD_KG = 100_000
WEATHER_URL = 'https://api.open-meteo.com/v1/forecast'


class RouteNotFoundError(Exception):
    pass


def health_check(request):
    return JsonResponse({'status': 'ok'})


def frontend_index(request):
    index_file = settings.FRONTEND_DIST / 'index.html'
    if not index_file.is_file():
        raise Http404('Frontend build is missing')
    return FileResponse(index_file.open('rb'), content_type='text/html')


def is_route_rate_limited(request):
    client_ip = request.META.get('REMOTE_ADDR', 'unknown')
    cache_key = 'route-rate:' + hashlib.sha256(client_ip.encode('utf-8')).hexdigest()
    if cache.add(cache_key, 1, timeout=ROUTE_RATE_WINDOW_SECONDS):
        return False
    try:
        return cache.incr(cache_key) > ROUTE_RATE_LIMIT
    except ValueError:
        return not cache.add(cache_key, 1, timeout=ROUTE_RATE_WINDOW_SECONDS)


def haversine_miles(a, b):
    lat1, lon1 = math.radians(a[1]), math.radians(a[0])
    lat2, lon2 = math.radians(b[1]), math.radians(b[0])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 3958.7613 * 2 * math.atan2(math.sqrt(h), math.sqrt(1 - h))


def geocode(query):
    cache_key = 'geocode-v1:' + hashlib.sha256(query.casefold().encode('utf-8')).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    response = requests.get(
        'https://nominatim.openstreetmap.org/search',
        params={'q': query, 'format': 'json', 'limit': 1},
        headers={'User-Agent': 'WeatherAwareTruckRouting/1.0'},
        timeout=12,
    )
    response.raise_for_status()
    data = response.json()
    if not data:
        raise RouteNotFoundError('Location not found')
    coordinates = float(data[0]['lon']), float(data[0]['lat'])
    cache.set(cache_key, coordinates, GEOCODE_CACHE_SECONDS)
    return coordinates


def osrm_routes(origin, destination):
    coordinates_key = f'{origin[0]:.5f},{origin[1]:.5f};{destination[0]:.5f},{destination[1]:.5f}'
    cache_key = 'routes-v1:' + hashlib.sha256(coordinates_key.encode('ascii')).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    coords = f'{origin[0]},{origin[1]};{destination[0]},{destination[1]}'
    response = requests.get(
        f'https://router.project-osrm.org/route/v1/driving/{coords}',
        params={'alternatives': '3', 'steps': 'false', 'overview': 'full', 'geometries': 'geojson'},
        timeout=15,
    )
    response.raise_for_status()
    routes = response.json().get('routes', [])
    if not routes:
        raise RouteNotFoundError('No route found')

    distinct_routes = []
    for route in routes:
        if not any(same_route(route, existing) for existing in distinct_routes):
            distinct_routes.append(route)

    if len(distinct_routes) < 3:
        waypoints = alternate_waypoints(origin, destination)
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [
                executor.submit(route_via, origin, waypoint, destination)
                for waypoint in waypoints
            ]
            for future in futures:
                try:
                    alternatives = future.result()
                except requests.RequestException:
                    continue
                for route in alternatives:
                    if not any(same_route(route, existing) for existing in distinct_routes):
                        distinct_routes.append(route)
                    if len(distinct_routes) == 3:
                        break
                if len(distinct_routes) == 3:
                    break

    if len(distinct_routes) < 3:
        raise RouteNotFoundError(
            f'The routing service found only {len(distinct_routes)} distinct routes. '
            'Try a different origin or destination.'
        )
    routes = distinct_routes[:3]
    cache.set(cache_key, routes, ROUTE_CACHE_SECONDS)
    return routes


def alternate_waypoints(origin, destination):
    mean_latitude = math.radians((origin[1] + destination[1]) / 2)
    east = (destination[0] - origin[0]) * math.cos(mean_latitude)
    north = destination[1] - origin[1]
    length = math.hypot(east, north)
    if not length:
        return []

    perpendicular_east = -north / length
    perpendicular_north = east / length
    offsets_km = (30, 55)
    waypoints = []
    for offset in offsets_km:
        for direction in (1, -1):
            lat = (origin[1] + destination[1]) / 2
            lon = (origin[0] + destination[0]) / 2
            lat += direction * perpendicular_north * offset / 110.574
            lon += direction * perpendicular_east * offset / (111.320 * math.cos(mean_latitude))
            waypoints.append((lon, lat))
    return waypoints


def route_via(origin, waypoint, destination):
    coords = ';'.join(
        f'{point[0]},{point[1]}' for point in (origin, waypoint, destination)
    )
    response = requests.get(
        f'https://router.project-osrm.org/route/v1/driving/{coords}',
        params={'alternatives': 'false', 'steps': 'false', 'overview': 'full', 'geometries': 'geojson'},
        timeout=15,
    )
    response.raise_for_status()
    return response.json().get('routes', [])


def same_route(first, second):
    if abs(first['distance'] - second['distance']) > 3000:
        return False

    def route_samples(route):
        coords = route['geometry']['coordinates']
        total = sum(haversine_miles(coords[i], coords[i + 1]) for i in range(len(coords) - 1))
        return [interpolate_sample(coords, total * fraction, 0) for fraction in (0.25, 0.5, 0.75)]

    return all(
        haversine_miles(a, b) < 1.5
        for a, b in zip(route_samples(first), route_samples(second))
    )


def classify_condition(wind, rain, snow, load_lbs):
    if wind >= 55:
        return 'No Travel'
    if 45 <= wind < 55 and load_lbs > 30000:
        return 'No Travel'
    if 35 <= wind < 45 and load_lbs > 40000:
        return 'Severe'

    levels = []
    if wind >= 45:
        levels.append('Severe')
    elif wind >= 35:
        levels.append('High')
    elif wind >= 25:
        levels.append('Moderate')
    else:
        levels.append('Low')

    if rain > 1:
        levels.append('No Travel')
    elif rain >= 0.50:
        levels.append('Severe')
    elif rain >= 0.25:
        levels.append('High')
    elif rain >= 0.10:
        levels.append('Moderate')
    else:
        levels.append('Low')

    if snow > 3:
        levels.append('No Travel')
    elif snow >= 2:
        levels.append('Severe')
    elif snow >= 1:
        levels.append('High')
    elif snow >= 0.5:
        levels.append('Moderate')
    else:
        levels.append('Low')

    return max(levels, key=lambda level: RISK_ORDER[level])


def classify_metric_condition(wind_kmh, rain_mm_per_hour, snow_cm_per_hour, load_kg):
    return classify_condition(
        round(wind_kmh / 1.609344, 8),
        round(rain_mm_per_hour / MM_PER_INCH, 8),
        round(snow_cm_per_hour / CM_PER_INCH, 8),
        round(load_kg / KG_PER_POUND, 8),
    )


def fetch_weather_forecasts(samples):
    hourly_by_location = {}
    missing = {}
    for point, _, _ in samples:
        latitude, longitude = round(point[1], 3), round(point[0], 3)
        key = f'weather-v1:{latitude:.3f}:{longitude:.3f}'
        if key not in hourly_by_location and key not in missing:
            cached = cache.get(key)
            if cached is None:
                missing[key] = (latitude, longitude)
            else:
                hourly_by_location[key] = cached

    locations = list(missing.items())
    for start in range(0, len(locations), WEATHER_BATCH_SIZE):
        batch = locations[start:start + WEATHER_BATCH_SIZE]
        response = requests.get(
            WEATHER_URL,
            params={
                'latitude': ','.join(f'{latitude:.3f}' for _, (latitude, _) in batch),
                'longitude': ','.join(f'{longitude:.3f}' for _, (_, longitude) in batch),
                'hourly': 'windspeed_10m,rain,snowfall',
                'wind_speed_unit': 'kmh',
                'precipitation_unit': 'mm',
                'forecast_days': 3,
                'timezone': 'Asia/Karachi',
            },
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        forecasts = [payload] if isinstance(payload, dict) else payload
        if len(forecasts) != len(batch):
            raise requests.RequestException('Weather service returned an unexpected number of locations')
        for (key, _), forecast_data in zip(batch, forecasts):
            hourly = forecast_data.get('hourly', {})
            if not hourly.get('time'):
                raise requests.RequestException('Weather service returned no hourly forecast')
            hourly_by_location[key] = hourly
            cache.set(key, hourly, WEATHER_CACHE_SECONDS)

    return [
        hourly_by_location[f'weather-v1:{round(point[1], 3):.3f}:{round(point[0], 3):.3f}']
        for point, _, _ in samples
    ]


def weather_at(hourly, arrival, forecast_start):
    times = hourly.get('time', [])
    if not times:
        raise requests.RequestException('Weather service returned no hourly forecast')

    def forecast_values(target):
        target_hour = timezone.localtime(target).replace(minute=0, second=0, microsecond=0).replace(tzinfo=None)
        closest = min(
            range(len(times)),
            key=lambda i: abs(datetime.fromisoformat(times[i]) - target_hour),
        )
        if abs(datetime.fromisoformat(times[closest]) - target_hour) > timedelta(hours=1):
            raise requests.RequestException('Requested time is outside the available weather forecast')
        return {
            'wind': float(hourly['windspeed_10m'][closest] or 0),
            'rain': float(hourly['rain'][closest] or 0),
            'snow': float(hourly['snowfall'][closest] or 0),
        }

    return {
        'arrival': forecast_values(arrival),
        'forecast': [
            {'hour': hour, **forecast_values(forecast_start + timedelta(hours=hour))}
            for hour in range(FORECAST_HOURS + 1)
        ],
    }


def interpolate_sample(coords, target_miles, cumulative_miles):
    remaining = target_miles - cumulative_miles
    if remaining <= 0:
        return coords[0]
    for index in range(len(coords) - 1):
        segment = haversine_miles(coords[index], coords[index + 1])
        if remaining <= segment:
            ratio = remaining / segment
            return [
                coords[index][0] + (coords[index + 1][0] - coords[index][0]) * ratio,
                coords[index][1] + (coords[index + 1][1] - coords[index][1]) * ratio,
            ]
        remaining -= segment
    return coords[-1]


def sample_checkpoints(route, interval_miles, departure, forecast_start, load_kg):
    coords = route['geometry']['coordinates']
    total = 0
    for index in range(len(coords) - 1):
        total += haversine_miles(coords[index], coords[index + 1])

    duration = route['duration']
    target = interval_miles
    samples = []

    while target < total:
        point = interpolate_sample(coords, target, 0)
        fraction = target / total if total else 0
        arrival = departure + timedelta(seconds=duration * fraction)
        samples.append((point, target, arrival))
        target += interval_miles

    samples.append((coords[-1], total, departure + timedelta(seconds=duration)))
    hourly_results = fetch_weather_forecasts(samples)

    checkpoints = []
    for (point, distance_miles, arrival), hourly in zip(samples, hourly_results):
        result = weather_at(hourly, arrival, forecast_start)
        weather = result['arrival']
        risk = classify_metric_condition(weather['wind'], weather['rain'], weather['snow'], load_kg)
        forecast = []
        for condition in result['forecast']:
            forecast_risk = classify_metric_condition(
                condition['wind'], condition['rain'], condition['snow'], load_kg
            )
            forecast.append({
                **condition,
                'risk': forecast_risk,
                'color': RISK_COLORS[forecast_risk],
            })
        checkpoints.append({
            'mile': round(distance_miles, 1),
            'lat': point[1],
            'lon': point[0],
            'eta': arrival.isoformat(),
            'weather': weather,
            'risk': risk,
            'color': RISK_COLORS[risk],
            'forecast': forecast,
        })
    return checkpoints


def summarize_route(route, checkpoints, route_index):
    duration_hours = route['duration'] / 3600
    severe_miles = sum(
        max(0, checkpoints[index]['mile'] - (checkpoints[index - 1]['mile'] if index else 0))
        for index in range(len(checkpoints))
        if checkpoints[index]['risk'] in ('Severe', 'No Travel')
    )
    high_miles = sum(
        max(0, checkpoints[index]['mile'] - (checkpoints[index - 1]['mile'] if index else 0))
        for index in range(len(checkpoints))
        if checkpoints[index]['risk'] == 'High'
    )
    total_miles = checkpoints[-1]['mile']
    average_risk = sum(
        RISK_ORDER[checkpoint['risk']]
        * (checkpoint['mile'] - (checkpoints[index - 1]['mile'] if index else 0))
        for index, checkpoint in enumerate(checkpoints)
    ) / total_miles
    return {
        'id': route_index,
        'name': f'Route {route_index + 1}',
        'distanceMiles': round(route['distance'] / 1609.344, 1),
        'durationMinutes': round(route['duration'] / 60),
        'durationHours': round(duration_hours, 1),
        'severeMiles': round(severe_miles, 1),
        'highMiles': round(high_miles, 1),
        'averageRisk': round(average_risk, 2),
        'checkpoints': checkpoints,
        'geometry': route['geometry']['coordinates'],
    }


def rank_routes(routes):
    ranked = sorted(
        routes,
        key=lambda route: (
            route['severeMiles'],
            route['highMiles'],
            route['averageRisk'],
            route['durationMinutes'],
        ),
    )
    for rank, route in enumerate(ranked, start=1):
        route['rank'] = rank
        route['recommended'] = rank == 1
    return ranked


@csrf_exempt
def route_plan_view(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if is_route_rate_limited(request):
        response = JsonResponse(
            {'error': 'Too many route requests. Please wait a minute and try again.'},
            status=429,
        )
        response['Retry-After'] = str(ROUTE_RATE_WINDOW_SECONDS)
        return response
    return RoutePlanView().dispatch(request)


class RoutePlanView(View):
    def post(self, request):
        if len(request.body) > MAX_REQUEST_BODY_BYTES:
            return JsonResponse({'error': 'Request is too large.'}, status=413)

        try:
            data = json.loads(request.body)
            if not isinstance(data, dict):
                raise ValueError('Request must be a JSON object')
            origin_text = data['origin']
            destination_text = data['destination']
            if not isinstance(origin_text, str) or not isinstance(destination_text, str):
                raise ValueError('Origin and destination must be text')
            origin_text = origin_text.strip()
            destination_text = destination_text.strip()
            departure_text = data['departure']
            if not origin_text or not destination_text:
                raise ValueError('Origin and destination are required')
            if len(origin_text) > MAX_LOCATION_LENGTH or len(destination_text) > MAX_LOCATION_LENGTH:
                raise ValueError(f'Locations must be {MAX_LOCATION_LENGTH} characters or fewer')
            if not isinstance(departure_text, str) or len(departure_text) > 40:
                raise ValueError('Enter a valid departure date and time')
            departure = datetime.fromisoformat(departure_text.replace('Z', '+00:00'))
            if timezone.is_naive(departure):
                departure = timezone.make_aware(departure, timezone.get_current_timezone())
            load_kg = float(data['loadWeight'])
            interval = int(data.get('interval', 25))
            if interval not in (10, 25, 50):
                raise ValueError('Checkpoint interval must be 10, 25, or 50 miles')
            if not math.isfinite(load_kg) or not 0 < load_kg <= MAX_LOAD_KG:
                raise ValueError(f'Load weight must be greater than zero and no more than {MAX_LOAD_KG:,} kg')
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            return JsonResponse({'error': str(exc)}, status=400)

        try:
            origin = geocode(origin_text)
            destination = geocode(destination_text)
            routes = osrm_routes(origin, destination)
            forecast_start = timezone.localtime(timezone.now()).replace(
                minute=0, second=0, microsecond=0
            )
            results = [
                summarize_route(
                    route,
                    sample_checkpoints(route, interval, departure, forecast_start, load_kg),
                    index,
                )
                for index, route in enumerate(routes)
            ]
            ranked = rank_routes(results)

            return JsonResponse({
                'origin': {'name': origin_text, 'lon': origin[0], 'lat': origin[1]},
                'destination': {'name': destination_text, 'lon': destination[0], 'lat': destination[1]},
                'routes': ranked,
                'recommendedId': ranked[0]['id'],
                'forecastStart': forecast_start.isoformat(),
            })
        except RouteNotFoundError:
            logger.info('Route plan could not be completed for an unmatched location or route')
            return JsonResponse(
                {'error': 'Could not find a suitable route. Check the locations and try again.'},
                status=400,
            )
        except requests.RequestException as exc:
            logger.warning('Route planning provider request failed: %s', exc)
            return JsonResponse(
                {'error': 'A routing or weather service is temporarily unavailable. Please try again.'},
                status=502,
            )
        except Exception:
            logger.exception('Unexpected error while planning a route')
            return JsonResponse(
                {'error': 'Could not calculate routes right now. Please try again later.'},
                status=500,
            )

# Create your views here.

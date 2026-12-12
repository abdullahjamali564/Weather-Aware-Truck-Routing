# Weather-Aware Truck Routing

React and Django application with a Pakistan-focused default trip. It defaults to Lahore–Islamabad, uses PKT and metric weather/load entry, and reports route distances and checkpoint intervals in miles as specified by the assessment.

The app accepts origin and destination locations and generates three distinct routes with OSRM, adding API-routed waypoint alternatives when the router returns fewer than three. Metric weather and load inputs are converted to the assessment's original mph, inches/hour, and pound thresholds before risk classification.

Weather is sampled every 10, 25, or 50 miles at each checkpoint's estimated truck arrival time. Route ranking is ordered by severe miles, high-only miles, mile-weighted average risk, then duration. The map shows every route and its checkpoints; the selected route's checkpoint readings follow the 0–48 hour forecast slider. Route risk totals remain based on checkpoint arrival weather.

## Run locally

Install Python dependencies from the repository root:

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 manage.py migrate
py -3.12 manage.py runserver
```

In a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

## Verify

```powershell
py -3.12 manage.py test
cd frontend
npm run lint
npm run build
```

## APIs

The backend uses public, keyless services:

- Nominatim for geocoding
- OSRM for route alternatives
- Open-Meteo for hourly forecast weather

No API keys are required. Routing and weather requests are made from the Django backend.
Route planning is limited to 10 requests per client IP per minute. Location names are limited to 120 characters and load weight to 100,000 kg. Geocoding results are cached for 24 hours; routes and weather forecasts are cached for 15 minutes. The production file cache is shared between workers on one host; configure a shared Django cache backend before deploying multiple application instances so rate limits and cached results are shared across them.

The route search can be cancelled in the interface. External provider failures are logged by Django and returned as generic user-facing errors.

## Live application

The production application is hosted on Vercel: [Weather-Aware Truck Routing](https://weather-aware-truck-routing-teal-iota.vercel.app/).

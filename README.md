# Weather-Aware Truck Routing

React and Django application with a Pakistan-focused default trip. It defaults to Lahore–Islamabad, uses PKT and metric weather/load entry, and reports route distances and checkpoint intervals in miles as specified by the assessment.

The app accepts origin and destination locations and generates three distinct routes with OSRM, adding API-routed waypoint alternatives when the router returns fewer than three. Metric weather and load inputs are converted to the assessment's original mph, inches/hour, and pound thresholds before risk classification.

Weather is sampled every 10, 25, or 50 miles at each checkpoint's estimated truck arrival time. Route ranking is ordered by severe miles, high-only miles, mile-weighted average risk, then duration. The map shows every route and its checkpoints; the selected route's details remain visible below. Its 0–48 hour slider changes the corridor heatmap using hourly Open-Meteo forecasts.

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

## Live application

The production application is hosted on Vercel: [Weather-Aware Truck Routing](https://weather-aware-truck-routing-teal-iota.vercel.app/).

## Deploy on Render

The repository includes a Dockerfile and `render.yaml` blueprint. Push the project to a GitHub repository, then create a new Render Blueprint and select that repository. Render builds the React app, collects Django static assets, creates a generated Django secret, and starts the Django/Gunicorn service. The `/api/health/` endpoint is used for health checks.

The free Render service may sleep when idle. Public geocoding, routing, and forecast APIs are subject to their own availability and rate limits.

## 5–10 minute walkthrough

The steps below are a recording outline; record the Loom video separately and include its link with the submission.

1. Introduce the Lahore–Islamabad trip and show departure (PKT), load weight (kg), and each mile-based sampling interval.
2. Calculate and compare all three routes; point out the recommendation order and travel-time tie-breaker.
3. Select each route to show its checkpoints, arrival ETAs, weather readings, and risk classifications.
4. Move the corridor heatmap slider from Now through +48h and explain that these hourly map colors are separate from the route's arrival-time risk totals.
5. Briefly explain the imperial assessment thresholds and their conversions from metric input/weather values.

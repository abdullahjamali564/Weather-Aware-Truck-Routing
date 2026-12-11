import { Fragment, useEffect, useMemo, useState } from 'react'
import axios from 'axios'
import { Circle, CircleMarker, MapContainer, Polyline, TileLayer, Tooltip, useMap } from 'react-leaflet'
import './App.css'

const API_URL = '/api/routes/'
const PAKISTAN_CENTER = [30.3753, 69.3451]
const ROUTE_COLORS = ['#3157d5', '#e0782f', '#16845f']

function pakistanLocalDateTime() {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Karachi',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(new Date())
  const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]))
  return `${values.year}-${values.month}-${values.day}T${values.hour}:${values.minute}`
}

function formatEta(value) {
  if (!value) return '--'
  return new Intl.DateTimeFormat('en-PK', {
    timeZone: 'Asia/Karachi',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(value))
}

function formatForecastTime(value) {
  if (!value) return 'Waiting for route'
  return new Intl.DateTimeFormat('en-PK', {
    timeZone: 'Asia/Karachi',
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(value))
}

function FitRouteBounds({ routes }) {
  const map = useMap()

  useEffect(() => {
    const coordinates = routes.flatMap((route) => route.geometry.map(([lon, lat]) => [lat, lon]))
    if (coordinates.length) {
      map.fitBounds(coordinates, { padding: [36, 36], maxZoom: 9 })
    }
  }, [map, routes])

  return null
}

function App() {
  const [form, setForm] = useState({
    origin: 'Lahore, Pakistan',
    destination: 'Islamabad, Pakistan',
    departure: pakistanLocalDateTime(),
    loadWeight: '18000',
    interval: 25,
  })
  const [result, setResult] = useState({ origin: null, destination: null, routes: [], recommendedId: null })
  const [selectedId, setSelectedId] = useState(null)
  const [forecastHour, setForecastHour] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const selectedRoute = useMemo(
    () => result.routes.find((route) => route.id === selectedId) || result.routes[0] || null,
    [result, selectedId],
  )

  const update = (field) => (event) => setForm((current) => ({ ...current, [field]: event.target.value }))

  const submit = async (event) => {
    event.preventDefault()
    setLoading(true)
    setError('')
    try {
      const response = await axios.post(API_URL, form)
      setResult(response.data)
      setSelectedId(response.data.recommendedId)
      setForecastHour(0)
    } catch (requestError) {
      setError(requestError.response?.data?.error || 'Could not calculate routes. Check your connection and try again.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand"><span className="brand-mark">T</span> RouteWatch <span className="country-badge">Pakistan</span></div>
        <div className="status"><span className="status-dot"></span> Pakistan · PKT</div>
      </header>
      <main>
        <aside className="sidebar">
          <div className="panel-heading"><p className="eyebrow">Pakistan trip planner</p><h1>Plan a safer route</h1></div>
          <form onSubmit={submit}>
            <label>Origin<input value={form.origin} onChange={update('origin')} required /></label>
            <label>Destination<input value={form.destination} onChange={update('destination')} required /></label>
            <div className="form-row">
              <label>Departure · PKT<input type="datetime-local" value={form.departure} onChange={update('departure')} required /></label>
              <label>Load weight<div className="weight-input"><input type="number" min="1" step="1" value={form.loadWeight} onChange={update('loadWeight')} required /><span>kg</span></div></label>
            </div>
            <div className="intervals"><span>Weather sampling</span>{[10, 25, 50].map((interval) => <button type="button" key={interval} className={Number(form.interval) === interval ? 'active' : ''} onClick={() => setForm((current) => ({ ...current, interval }))}>{interval} mi</button>)}</div>
            <button className="calculate" type="submit" disabled={loading}>{loading ? 'Calculating...' : 'Calculate routes'} <span>→</span></button>
            {error && <p className="error">{error}</p>}
          </form>
          <div className="risk-key"><p>Risk level</p><div><span className="key-dot low"></span>Low</div><div><span className="key-dot moderate"></span>Moderate</div><div><span className="key-dot high"></span>High</div><div><span className="key-dot severe"></span>Severe</div><div><span className="key-dot no-travel"></span>No Travel</div></div>
          <details className="risk-rules">
            <summary>Risk & load thresholds</summary>
            <p>Wind: &lt;25 / 25–34 / 35–44 / 45–54 / ≥55 mph</p>
            <p>Rain: &lt;0.10 / 0.10–0.25 / 0.25–0.50 / 0.50–1.00 / &gt;1.00 in/hr</p>
            <p>Snow: &lt;0.5 / 0.5–1.0 / 1.0–2.0 / 2.0–3.0 / &gt;3.0 in/hr</p>
            <p>Heavy loads: &gt;30,000 lb at 45–54 mph means No Travel; &gt;40,000 lb at 35–44 mph means Severe.</p>
          </details>
        </aside>
        <section className="workspace">
          <div className="map-wrap">
            <MapContainer center={PAKISTAN_CENTER} zoom={5} scrollWheelZoom className="map">
              <FitRouteBounds routes={result.routes} />
              <TileLayer attribution='Tiles &copy; Esri — Sources: Esri, TomTom, Garmin, FAO, NOAA, USGS, OpenStreetMap contributors, and the GIS User Community' url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}" />
              {result.routes.filter((route) => route.id !== selectedRoute?.id).map((route) => {
                const routeColor = ROUTE_COLORS[route.id % ROUTE_COLORS.length]
                const positions = route.geometry.map(([lon, lat]) => [lat, lon])
                return <Polyline key={route.id} positions={positions} pathOptions={{ color: routeColor, weight: 4, opacity: 0.65, dashArray: '7 7' }} eventHandlers={{ click: () => setSelectedId(route.id) }} />
              })}
              {result.routes.flatMap((route) => route.checkpoints.map((checkpoint, index) => {
                const active = route.id === selectedRoute?.id
                const forecast = checkpoint.forecast?.[forecastHour]
                const risk = forecast?.risk || checkpoint.risk
                const color = forecast?.color || checkpoint.color
                const weather = forecast || checkpoint.weather
                return (
                  <Fragment key={`${route.id}-${checkpoint.mile}-${index}`}>
                    <Circle center={[checkpoint.lat, checkpoint.lon]} radius={active ? 16000 : 10000} pathOptions={{ color, fillColor: color, fillOpacity: active ? 0.2 : 0.1, opacity: 0, weight: 0 }} />
                    <CircleMarker center={[checkpoint.lat, checkpoint.lon]} radius={active ? 7 : 5} pathOptions={{ color: '#fff', fillColor: color, fillOpacity: active ? 1 : 0.75, weight: 2 }}>
                      <Tooltip><strong>{route.name} · {risk} risk · {forecastHour}h forecast</strong><br />Mile {checkpoint.mile} · ETA {formatEta(checkpoint.eta)} PKT<br />Wind {weather.wind} km/h · Rain {weather.rain} mm/hr</Tooltip>
                    </CircleMarker>
                  </Fragment>
                )
              }))}
              {selectedRoute && (
                <Fragment key={`selected-route-${selectedRoute.id}`}>
                  <Polyline
                    positions={selectedRoute.geometry.map(([lon, lat]) => [lat, lon])}
                    pathOptions={{ color: '#fff', weight: 10, opacity: 0.95, lineCap: 'round', lineJoin: 'round', interactive: false }}
                  />
                  <Polyline
                    positions={selectedRoute.geometry.map(([lon, lat]) => [lat, lon])}
                    pathOptions={{ color: ROUTE_COLORS[selectedRoute.id % ROUTE_COLORS.length], weight: 6, opacity: 1, lineCap: 'round', lineJoin: 'round' }}
                    eventHandlers={{ click: () => setSelectedId(selectedRoute.id) }}
                  />
                </Fragment>
              )}
            </MapContainer>
            <div className="forecast-control"><div className="forecast-title"><span>Corridor heatmap</span><strong>{forecastHour === 0 ? 'Now' : `+${forecastHour}h`}</strong></div><input aria-label="Forecast hour" type="range" min="0" max="48" value={forecastHour} onChange={(event) => setForecastHour(Number(event.target.value))} /><div className="forecast-ticks"><span>Now</span><span>+12h</span><span>+24h</span><span>+36h</span><span>+48h</span></div><div className="forecast-at">Forecast · {formatForecastTime(result.forecastStart ? new Date(new Date(result.forecastStart).getTime() + forecastHour * 3600000).toISOString() : null)} PKT</div></div>
          </div>
          <div className="route-section">
            <div className="route-header"><div><p className="eyebrow">Recommended routes</p><h2>{result.routes.length ? `${result.routes.length} options found` : 'Routes will appear here'}</h2></div><span className="route-date">Risk totals use checkpoint arrival weather</span></div>
            {result.routes.length ? <div className="route-grid">
              {result.routes.map((route) => (
                <button key={route.id} className={`route-card ${route.id === selectedRoute?.id ? 'selected' : ''}`} style={route.id === selectedRoute?.id ? { borderColor: ROUTE_COLORS[route.id % ROUTE_COLORS.length] } : undefined} onClick={() => setSelectedId(route.id)}>
                  <div className="route-card-top"><div className="route-name"><span className={`rank rank-${route.rank}`} style={{ backgroundColor: ROUTE_COLORS[route.id % ROUTE_COLORS.length], color: '#fff' }}>{route.rank}</span><div><strong>{route.name}</strong><small>{route.distanceMiles} mi · {route.durationHours} hr</small></div></div>{route.recommended && <span className="best">Best route</span>}</div>
                  <div className="risk-stats"><div><small>Severe mi</small><strong>{route.severeMiles}</strong></div><div><small>High mi</small><strong>{route.highMiles}</strong></div><div><small>Avg. risk</small><strong>{route.averageRisk}</strong></div></div>
                </button>
              ))}
            </div> : <div className="empty-routes">Enter origin and destination locations, then calculate route alternatives.</div>}
          </div>
          {selectedRoute && <div className="checkpoint-panel">
            <div className="checkpoint-heading"><h3>{selectedRoute.name} checkpoints</h3><span>{selectedRoute.checkpoints.length} weather points</span></div>
            <div className="checkpoint-list">{selectedRoute.checkpoints.map((checkpoint, index) => (
              <div className="checkpoint" key={`${checkpoint.mile}-${index}`}><div className="checkpoint-mile"><span style={{ background: checkpoint.color }}></span><strong>{checkpoint.mile} mi</strong></div><div className="checkpoint-info"><strong>{checkpoint.risk}</strong><small>ETA {formatEta(checkpoint.eta)} PKT</small></div><div className="weather-info"><span>Wind <b>{checkpoint.weather.wind} km/h</b></span><span>Rain <b>{checkpoint.weather.rain} mm/hr</b></span></div></div>
            ))}</div>
          </div>}
        </section>
      </main>
    </div>
  )
}

export default App

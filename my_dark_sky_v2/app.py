timport os
import json
import time
import math
import urllib.error
from datetime import datetime, timedelta
from flask import Flask, render_template, request, jsonify, redirect, url_for
import urllib.request
import urllib.parse

app = Flask(__name__)

# ── CONFIG ──────────────────────────────────────────────────────────────────
API_KEY   = os.environ.get("OPENWEATHER_API_KEY", "YOUR_API_KEY_HERE")
BASE_URL  = "https://api.openweathermap.org/data/2.5"
GEO_URL   = "https://api.openweathermap.org/geo/1.0"
CACHE_TTL = 300          # 5 minutes
CACHE_DIR = os.path.join(os.path.dirname(__file__), ".cache")
os.makedirs(CACHE_DIR, exist_ok=True)


# ── FILE-BASED CACHE ─────────────────────────────────────────────────────────
def _cache_path(key: str) -> str:
    safe = key.replace("/", "_").replace(":", "_").replace(",", "_")
    return os.path.join(CACHE_DIR, f"{safe}.json")


def cache_get(key: str):
    path = _cache_path(key)
    try:
        with open(path, "r") as f:
            entry = json.load(f)
        if time.time() < entry["expires_at"]:
            return entry["data"]
        os.remove(path)   # expired – delete
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        pass
    return None


def cache_set(key: str, data):
    path = _cache_path(key)
    entry = {"data": data, "expires_at": time.time() + CACHE_TTL}
    try:
        with open(path, "w") as f:
            json.dump(entry, f)
    except OSError:
        pass   # If we can't write cache, just continue


# ── HELPERS ──────────────────────────────────────────────────────────────────
class WeatherAPIError(Exception):
    """Raised when the OpenWeather API returns an error response."""


class NetworkError(Exception):
    """Raised when a network/timeout error occurs."""


def fetch_json(url: str) -> dict:
    """Fetch JSON from a URL with specific error handling."""
    try:
        with urllib.request.urlopen(url, timeout=8) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        # API returned 4xx / 5xx
        try:
            body = json.loads(e.read().decode())
            msg  = body.get("message", str(e))
        except Exception:
            msg = str(e)
        raise WeatherAPIError(f"API error {e.code}: {msg}")
    except urllib.error.URLError as e:
        raise NetworkError(f"Network error: {e.reason}")
    except TimeoutError:
        raise NetworkError("Request timed out. Please try again.")
    except json.JSONDecodeError as e:
        raise WeatherAPIError(f"Invalid JSON response: {e}")


def get_weather_by_city(city: str):
    key    = f"weather:{city.lower()}"
    cached = cache_get(key)
    if cached:
        return cached, True
    url  = (f"{BASE_URL}/weather?q={urllib.parse.quote(city)}"
            f"&appid={API_KEY}&units=imperial")
    data = fetch_json(url)
    cache_set(key, data)
    return data, False


def get_forecast_by_city(city: str):
    key    = f"forecast:{city.lower()}"
    cached = cache_get(key)
    if cached:
        return cached, True
    url  = (f"{BASE_URL}/forecast?q={urllib.parse.quote(city)}"
            f"&appid={API_KEY}&units=imperial&cnt=40")
    data = fetch_json(url)
    cache_set(key, data)
    return data, False


def get_weather_by_coords(lat: float, lon: float):
    key    = f"weather:{lat:.2f},{lon:.2f}"
    cached = cache_get(key)
    if cached:
        return cached, True
    url  = (f"{BASE_URL}/weather?lat={lat}&lon={lon}"
            f"&appid={API_KEY}&units=imperial")
    data = fetch_json(url)
    cache_set(key, data)
    return data, False


def get_forecast_by_coords(lat: float, lon: float):
    key    = f"forecast:{lat:.2f},{lon:.2f}"
    cached = cache_get(key)
    if cached:
        return cached, True
    url  = (f"{BASE_URL}/forecast?lat={lat}&lon={lon}"
            f"&appid={API_KEY}&units=imperial&cnt=40")
    data = fetch_json(url)
    cache_set(key, data)
    return data, False


def get_historical_weather(lat: float, lon: float, dt: int):
    key    = f"historical:{lat:.2f},{lon:.2f}:{dt}"
    cached = cache_get(key)
    if cached:
        return cached, True
    url  = (f"https://api.openweathermap.org/data/3.0/onecall/timemachine"
            f"?lat={lat}&lon={lon}&dt={dt}&appid={API_KEY}&units=imperial")
    data = fetch_json(url)
    cache_set(key, data)
    return data, False


def process_weather(data: dict, forecast_data: dict = None):
    """Normalise raw API data into a clean dict for templates."""
    if not data or "main" not in data:
        return None

    w         = data.get("weather", [{}])[0]
    wind_deg  = data.get("wind", {}).get("deg", 0)
    directions = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    wind_dir  = directions[round(wind_deg / 45) % 8]

    result = {
        "city":        data.get("name", "Unknown"),
        "country":     data.get("sys", {}).get("country", ""),
        "temp":        round(data["main"]["temp"]),
        "feels_like":  round(data["main"]["feels_like"]),
        "temp_min":    round(data["main"]["temp_min"]),
        "temp_max":    round(data["main"]["temp_max"]),
        "humidity":    data["main"]["humidity"],
        "pressure":    data["main"]["pressure"],
        "description": w.get("description", "").title(),
        "icon":        w.get("icon", "01d"),
        "icon_code":   w.get("id", 800),
        "wind_speed":  round(data.get("wind", {}).get("speed", 0)),
        "wind_dir":    wind_dir,
        "visibility":  round(data.get("visibility", 0) / 1609.34, 1),
        "dew_point":   round(data["main"]["temp"] - ((100 - data["main"]["humidity"]) / 5)),
        "uv_index":    0,
        "sunrise":     datetime.fromtimestamp(data.get("sys", {}).get("sunrise", 0)).strftime("%I:%M %p"),
        "sunset":      datetime.fromtimestamp(data.get("sys", {}).get("sunset", 0)).strftime("%I:%M %p"),
        "lat":         data.get("coord", {}).get("lat", 0),
        "lon":         data.get("coord", {}).get("lon", 0),
        "timestamp":   datetime.now().strftime("%B %d, %Y %I:%M %p"),
    }

    result["hourly"] = []
    result["daily"]  = []

    if forecast_data and "list" in forecast_data:
        seen_dates = {}
        for item in forecast_data["list"][:8]:
            dt = datetime.fromtimestamp(item["dt"])
            result["hourly"].append({
                "time":   dt.strftime("%I %p").lstrip("0"),
                "temp":   round(item["main"]["temp"]),
                "icon":   item["weather"][0]["icon"],
                "desc":   item["weather"][0]["description"].title(),
                "precip": round(item.get("pop", 0) * 100),
            })

        for item in forecast_data["list"]:
            dt       = datetime.fromtimestamp(item["dt"])
            date_str = dt.strftime("%Y-%m-%d")
            if date_str not in seen_dates and dt.hour in (11, 12, 13, 14, 15):
                seen_dates[date_str] = True
                result["daily"].append({
                    "day":     dt.strftime("%a"),
                    "date":    dt.strftime("%b %d"),
                    "temp_hi": round(item["main"]["temp_max"]),
                    "temp_lo": round(item["main"]["temp_min"]),
                    "icon":    item["weather"][0]["icon"],
                    "desc":    item["weather"][0]["description"].title(),
                    "precip":  round(item.get("pop", 0) * 100),
                })
            if len(result["daily"]) >= 7:
                break

    return result


# ── ROUTES ───────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/weather")
def weather():
    city     = request.args.get("city", "").strip()
    date_str = request.args.get("date", "")

    if not city:
        return redirect(url_for("index"))

    try:
        weather_data, from_cache = get_weather_by_city(city)
        forecast_data, _         = get_forecast_by_city(city)
    except WeatherAPIError as e:
        return render_template("index.html", error=f"⚠ {str(e)}")
    except NetworkError as e:
        return render_template("index.html", error=f"🌐 {str(e)}")

    processed = process_weather(weather_data, forecast_data)
    if not processed:
        return render_template("index.html", error="⚠ Could not process weather data.")

    historical = None
    if date_str:
        try:
            target_dt = datetime.strptime(date_str, "%Y-%m-%d")
            ts        = int(target_dt.timestamp())
            hist_raw, _ = get_historical_weather(processed["lat"], processed["lon"], ts)
            if "data" in hist_raw:
                h = hist_raw["data"][0]
                historical = {
                    "date":        target_dt.strftime("%B %d, %Y"),
                    "temp":        round(h.get("temp", 0)),
                    "feels_like":  round(h.get("feels_like", 0)),
                    "humidity":    h.get("humidity", 0),
                    "description": h.get("weather", [{}])[0].get("description", "").title(),
                    "icon":        h.get("weather", [{}])[0].get("icon", "01d"),
                    "wind_speed":  round(h.get("wind_speed", 0)),
                }
            else:
                historical = {
                    "error": "Historical data requires an OpenWeather paid plan.",
                    "date":  target_dt.strftime("%B %d, %Y"),
                }
        except WeatherAPIError as e:
            historical = {"error": str(e), "date": date_str}
        except NetworkError as e:
            historical = {"error": str(e), "date": date_str}
        except ValueError:
            historical = {"error": "Invalid date format.", "date": date_str}

    return render_template(
        "weather.html",
        weather=processed,
        historical=historical,
        selected_date=date_str,
        from_cache=from_cache,
        city=city,
    )


@app.route("/weather/current-location")
def current_location():
    """Redirects to homepage — JS geolocation handles the actual location detection."""
    return render_template("index.html", use_geolocation=True)


@app.route("/api/weather")
def api_weather():
    """JSON endpoint used by browser geolocation JS."""
    lat  = request.args.get("lat", type=float)
    lon  = request.args.get("lon", type=float)
    city = request.args.get("city", "")

    try:
        if lat is not None and lon is not None:
            w, cached = get_weather_by_coords(lat, lon)
            f, _      = get_forecast_by_coords(lat, lon)
        elif city:
            w, cached = get_weather_by_city(city)
            f, _      = get_forecast_by_city(city)
        else:
            return jsonify({"error": "Provide lat/lon or city"}), 400
    except WeatherAPIError as e:
        return jsonify({"error": str(e)}), 502
    except NetworkError as e:
        return jsonify({"error": str(e)}), 503

    processed = process_weather(w, f)
    if not processed:
        return jsonify({"error": "City not found"}), 404

    processed["from_cache"] = cached
    return jsonify(processed)


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=8080)

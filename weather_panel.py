#!/usr/bin/env python3
"""Weather Panel: a small US weather app for the XFCE panel and the system tray.

Uses the National Weather Service (api.weather.gov), which is free and needs
no account. Run it with one of these commands:

    weather_panel.py panel     Output for the xfce4-genmon-plugin (Generic Monitor)
    weather_panel.py tray      System tray icon, for desktops other than XFCE
    weather_panel.py use tray|panel   Choose the tray icon or the XFCE panel item
    weather_panel.py popup     Open the forecast window
    weather_panel.py settings  Open the settings window
    weather_panel.py setup     Set your location in the terminal
    weather_panel.py test      Print the current weather in the terminal
    weather_panel.py sources   Compare nearby sources for the current temperature
    weather_panel.py update    Download and install the newest version
    weather_panel.py notify-test   Send a sample desktop notification

Settings live in ~/.config/weather-panel/config.ini
"""

import configparser
import datetime as dt
import fcntl
import html
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

APP_NAME = "Weather Panel"
VERSION = "1.5"
DONATE_URL = "https://ko-fi.com/futureflow"
UPDATE_URL = "https://raw.githubusercontent.com/Triqstr/weather-panel/main/weather_panel.py"
SCRIPT_PATH = os.path.abspath(__file__)

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "weather-panel")
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "weather-panel")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.ini")
CACHE_FILE = os.path.join(CACHE_DIR, "weather.json")
LOCATION_FILE = os.path.join(CACHE_DIR, "location.json")
NOTIFIED_FILE = os.path.join(CACHE_DIR, "notified.json")

NWS = "https://api.weather.gov"

# The warmer/colder trend looks this many days past today, and ignores
# changes in the daily high smaller than this many °F.
TREND_DAYS = 3
TREND_MIN_CHANGE_F = 5

DEFAULT_CONFIG = """\
# Weather Panel settings. You can also change these from the forecast
# window's Settings button.

[location]
# US ZIP code. If you set a ZIP code, it is used to find your location.
zip =
# City and two-letter state. Used for the name shown in the window, and to
# find your location when no ZIP code is set.
city =
state =
# Optional: exact coordinates. These override the ZIP code and city.
latitude =
longitude =

[display]
# F or C
units = F
# Thresholds are in the units above. Below low = cold, above high = hot.
low_threshold = 40
high_threshold = 85
# yes = compare the "feels like" temperature (wind chill / heat index)
# against the thresholds. no = use the actual temperature.
use_feels_like = yes
# Colors on the panel. Leave normal_color empty to use your theme's color.
cold_color = #4FA3FF
hot_color = #FF5A36
normal_color =
# Text size on the panel in points (0 = your theme's size).
panel_font_size = 0
# Text size in the forecast and settings windows, in percent (100 = normal).
window_text_scale = 100

[notifications]
# Desktop notification when rain, sleet, freezing rain or snow is expected.
precip_alerts = yes
# How many hours ahead to look.
precip_hours = 2
# Minimum chance of precipitation (percent) before you are notified.
precip_min_chance = 40
# Don't repeat a notification for the same kind of precipitation for this many hours.
precip_repeat_hours = 3
# Official National Weather Service watches, warnings and advisories.
nws_alerts = yes

[source]
# Where the "now" temperature comes from. The forecast always comes from the
# National Weather Service.
#   auto          the closest fit for your location (recommended)
#   station:KXXX  a nearby NWS weather station, e.g. station:KCLE
#   open-meteo    a computer-model estimate for your exact spot
#   nws-grid      the NWS hourly forecast for your exact spot
current_source = auto
# Only use weather stations this close to you (miles).
max_distance_miles = 15

[advanced]
# How often to download new weather data, in minutes.
refresh_minutes = 10
# Where the Update app button downloads new versions from.
update_url = https://raw.githubusercontent.com/Triqstr/weather-panel/main/weather_panel.py
"""


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

def load_config():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w") as f:
            f.write(DEFAULT_CONFIG)
    cfg = configparser.ConfigParser(inline_comment_prefixes=None)
    cfg.read_string(DEFAULT_CONFIG)
    cfg.read(CONFIG_FILE)
    return cfg


def save_config(values):
    """values: {section: {key: value}}. Keeps the comments in the file."""
    load_config()
    with open(CONFIG_FILE) as f:
        lines = f.read().splitlines()
    section = None
    done = set()
    out = []
    for line in lines:
        m = re.match(r"\s*\[(.+)\]\s*$", line)
        if m:
            # Add any keys that weren't in the previous section
            if section in values:
                for k, v in values[section].items():
                    if (section, k) not in done:
                        out.append(f"{k} = {v}")
                        done.add((section, k))
            section = m.group(1).strip()
            out.append(line)
            continue
        m = re.match(r"\s*([A-Za-z_]+)\s*=", line)
        if m and section in values and m.group(1) in values[section]:
            k = m.group(1)
            out.append(f"{k} = {values[section][k]}")
            done.add((section, k))
            continue
        out.append(line)
    if section in values:
        for k, v in values[section].items():
            if (section, k) not in done:
                out.append(f"{k} = {v}")
                done.add((section, k))
    for sec, kv in values.items():
        missing = [(k, v) for k, v in kv.items() if (sec, k) not in done]
        if missing:
            out.append("")
            out.append(f"[{sec}]")
            out.extend(f"{k} = {v}" for k, v in missing)
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, CONFIG_FILE)
    # Location or thresholds may have changed: start fresh.
    for path in (LOCATION_FILE, CACHE_FILE):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def cfg_float(cfg, section, key, default):
    try:
        return float(cfg.get(section, key))
    except (ValueError, configparser.Error):
        return default


def cfg_bool(cfg, section, key, default=True):
    try:
        return cfg.getboolean(section, key)
    except (ValueError, configparser.Error):
        return default


def units(cfg):
    u = cfg.get("display", "units", fallback="F").strip().upper()
    return "C" if u.startswith("C") else "F"


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def http_json(url, retries=2):
    headers = {
        "User-Agent": f"(weather-panel-linux/{VERSION})",
        "Accept": "application/geo+json, application/json",
    }
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 404 or e.code == 400:
                break
        except (urllib.error.URLError, OSError, ValueError) as e:
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Could not download {url}: {last}")


def c_to_f(c):
    return None if c is None else c * 9 / 5 + 32


def to_units(f, u):
    if f is None:
        return None
    return (f - 32) * 5 / 9 if u == "C" else f


def fmt_temp(f, u, with_unit=True):
    v = to_units(f, u)
    if v is None:
        return "--°"
    return f"{round(v)}°{u}" if with_unit else f"{round(v)}°"


def parse_time(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def wind_mph(text):
    """'5 to 10 mph' -> 10.0"""
    nums = re.findall(r"\d+(?:\.\d+)?", text or "")
    return float(nums[-1]) if nums else None


def wind_chill_f(t, mph):
    if t is None or mph is None or t > 50 or mph <= 3:
        return None
    v = mph ** 0.16
    return 35.74 + 0.6215 * t - 35.75 * v + 0.4275 * t * v


def heat_index_f(t, rh):
    if t is None or rh is None or t < 80:
        return None
    simple = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
    if (simple + t) / 2 < 80:
        return simple
    hi = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh
          - 6.83783e-3 * t * t - 5.481717e-2 * rh * rh + 1.22874e-3 * t * t * rh
          + 8.5282e-4 * t * rh * rh - 1.99e-6 * t * t * rh * rh)
    if rh < 13 and 80 <= t <= 112:
        hi -= ((13 - rh) / 4) * math.sqrt((17 - abs(t - 95)) / 17)
    elif rh > 85 and 80 <= t <= 87:
        hi += ((rh - 85) / 10) * ((87 - t) / 5)
    return hi


PRECIP_PATTERNS = [
    ("Freezing rain", r"freezing (rain|drizzle)|ice storm|\bglaze\b"),
    ("Sleet", r"sleet|ice pellets|wintry mix"),
    ("Snow", r"snow|flurr|blizzard|wintry mix"),
    ("Thunderstorms", r"thunder|t-storm"),
    ("Rain", r"(?<!freezing )\b(rain|showers|drizzle)\b"),
]


def precip_types(short_forecast):
    """Return the kinds of precipitation named in an NWS forecast text."""
    text = (short_forecast or "").lower()
    # "Snow Showers" is snow, not rain.
    text = re.sub(r"snow showers", "snow", text)
    return [name for name, pattern in PRECIP_PATTERNS if re.search(pattern, text)]


# --------------------------------------------------------------------------
# Location
# --------------------------------------------------------------------------

def resolve_location(cfg):
    zip_code = cfg.get("location", "zip", fallback="").strip()
    city = cfg.get("location", "city", fallback="").strip()
    state = cfg.get("location", "state", fallback="").strip().upper()
    lat = cfg.get("location", "latitude", fallback="").strip()
    lon = cfg.get("location", "longitude", fallback="").strip()
    key = f"{zip_code}|{city}|{state}|{lat}|{lon}"

    cached = read_json(LOCATION_FILE)
    if cached and cached.get("key") == key:
        return cached

    if lat and lon:
        loc = {"lat": float(lat), "lon": float(lon), "name": ", ".join(x for x in (city, state) if x)}
    elif zip_code:
        data = http_json(f"https://api.zippopotam.us/us/{urllib.parse.quote(zip_code[:5])}")
        place = data["places"][0]
        name = city or place.get("place name", "")
        st = state or place.get("state abbreviation", "")
        loc = {"lat": float(place["latitude"]), "lon": float(place["longitude"]),
               "name": ", ".join(x for x in (name, st) if x)}
    elif city:
        loc = None
        if state:
            try:
                data = http_json("https://api.zippopotam.us/us/%s/%s" % (
                    urllib.parse.quote(state.lower()), urllib.parse.quote(city.lower())))
                place = data["places"][0]
                loc = {"lat": float(place["latitude"]), "lon": float(place["longitude"]),
                       "name": f"{city}, {state}"}
            except (RuntimeError, KeyError, IndexError):
                loc = None
        if loc is None:
            data = http_json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
                {"name": city, "countryCode": "US", "count": 20, "language": "en"}))
            results = data.get("results") or []
            states = {state} if state else set()
            match = None
            for r in results:
                admin = (r.get("admin1") or "")
                if not states or admin.upper() == state or US_STATES.get(state, "").lower() == admin.lower():
                    match = r
                    break
            if match is None:
                raise RuntimeError(f"Could not find {city} {state}. Try setting a ZIP code instead.")
            loc = {"lat": match["latitude"], "lon": match["longitude"],
                   "name": ", ".join(x for x in (city, state) if x)}
    else:
        raise RuntimeError("No location set. Add your ZIP code or city in the settings.")

    loc["key"] = key
    write_json(LOCATION_FILE, loc)
    return loc


US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "PR": "Puerto Rico",
}


# --------------------------------------------------------------------------
# Weather data
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Sources for the current temperature
# --------------------------------------------------------------------------
#
# The forecast always comes from the National Weather Service. The "now"
# temperature can come from:
#   station:KXXX  a nearby NWS weather station (a real measurement)
#   open-meteo    a computer-model estimate for your exact spot, updated every 15 min
#   nws-grid      the NWS hourly forecast for your exact spot (current hour)
#   auto          the closest fit, using the rule in best_fit_rule()

OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
CLOSE_MILES = 5        # a station this close is treated as "at your location"
FRESH_MINUTES = 75     # a station reading older than this is not used by "auto"

WMO_CODES = {
    0: "Clear", 1: "Mostly Clear", 2: "Partly Cloudy", 3: "Cloudy", 45: "Fog", 48: "Freezing Fog",
    51: "Light Drizzle", 53: "Drizzle", 55: "Heavy Drizzle", 56: "Freezing Drizzle", 57: "Freezing Drizzle",
    61: "Light Rain", 63: "Rain", 65: "Heavy Rain", 66: "Freezing Rain", 67: "Freezing Rain",
    71: "Light Snow", 73: "Snow", 75: "Heavy Snow", 77: "Snow Grains", 80: "Rain Showers",
    81: "Rain Showers", 82: "Heavy Rain Showers", 85: "Snow Showers", 86: "Heavy Snow Showers",
    95: "Thunderstorms", 96: "Thunderstorms With Hail", 99: "Thunderstorms With Hail",
}


def miles_between(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nws_points(loc):
    """NWS forecast links and nearby stations for a location (cached)."""
    points = loc.get("points")
    if points and "station_list" in points:
        return points
    lat, lon = round(loc["lat"], 4), round(loc["lon"], 4)
    p = http_json(f"{NWS}/points/{lat},{lon}")["properties"]
    rel = (p.get("relativeLocation") or {}).get("properties", {})
    points = {
        "forecast": p["forecast"],
        "hourly": p["forecastHourly"],
        "stations": p["observationStations"],
        "office_city": rel.get("city", ""),
        "office_state": rel.get("state", ""),
    }
    stations = []
    for f in (http_json(points["stations"]).get("features") or [])[:25]:
        props = f.get("properties", {})
        try:
            slon, slat = f["geometry"]["coordinates"][:2]
            miles = miles_between(loc["lat"], loc["lon"], slat, slon)
        except (KeyError, TypeError, ValueError):
            continue
        stations.append({"id": props.get("stationIdentifier"), "name": props.get("name", ""), "miles": miles})
    stations.sort(key=lambda x: x["miles"])
    points["station_list"] = stations
    loc["points"] = points
    if not loc.get("name"):
        loc["name"] = ", ".join(x for x in (points["office_city"], points["office_state"]) if x)
    write_json(LOCATION_FILE, loc)
    return points


def nearby_stations(cfg, points):
    """Stations within the distance set in settings (at least the nearest one)."""
    radius = cfg_float(cfg, "source", "max_distance_miles", 15)
    stations = points.get("station_list") or []
    close = [s for s in stations if s["miles"] <= radius]
    return close or stations[:1]


def age_minutes(iso):
    return (dt.datetime.now(dt.timezone.utc) - parse_time(iso)).total_seconds() / 60


def station_reading(station):
    o = http_json(f"{NWS}/stations/{station['id']}/observations/latest", retries=1)["properties"]
    t = c_to_f((o.get("temperature") or {}).get("value"))
    if t is None:
        raise RuntimeError(f"{station['id']} has no temperature in its latest report")
    ws = (o.get("windSpeed") or {}).get("value")  # km/h
    return {
        "source_key": f"station:{station['id']}",
        "label": f"{station['id']} {station['name']}".strip(),
        "kind": "Measured at a weather station",
        "miles": station["miles"],
        "temp_f": t,
        "wind_chill_f": c_to_f((o.get("windChill") or {}).get("value")),
        "heat_index_f": c_to_f((o.get("heatIndex") or {}).get("value")),
        "wind_mph": None if ws is None else ws * 0.621371,
        "rh": (o.get("relativeHumidity") or {}).get("value"),
        "text": o.get("textDescription") or "",
        "time": o["timestamp"],
    }


def openmeteo_reading(loc):
    q = urllib.parse.urlencode({
        "latitude": round(loc["lat"], 4), "longitude": round(loc["lon"], 4),
        "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "timezone": "UTC",
    })
    c = http_json(f"{OPEN_METEO}?{q}", retries=1)["current"]
    return {
        "source_key": "open-meteo",
        "label": "Open-Meteo estimate for your exact spot",
        "kind": "Computer-model estimate, updated every 15 minutes",
        "miles": 0.0,
        "temp_f": c["temperature_2m"],
        "wind_mph": c.get("wind_speed_10m"),
        "rh": c.get("relative_humidity_2m"),
        "text": WMO_CODES.get(c.get("weather_code"), ""),
        "time": c["time"] + "+00:00" if len(c["time"]) <= 16 else c["time"],
    }


def grid_reading(hourly):
    if not hourly:
        raise RuntimeError("No hourly forecast")
    now = dt.datetime.now(dt.timezone.utc)
    h = next((x for x in hourly if parse_time(x["start"]) + dt.timedelta(hours=1) > now), hourly[0])
    return {
        "source_key": "nws-grid",
        "label": "NWS forecast for your exact spot",
        "kind": "Forecast for this hour, not a measurement",
        "miles": 0.0,
        "temp_f": h["temp_f"], "wind_mph": h["wind_mph"], "rh": h["rh"],
        "text": h["short"], "time": h["start"],
    }


def best_fit_rule(station_rows, other_rows):
    """Pick the source that fits your location best. Returns (row, reason).

    A fresh reading from a station within CLOSE_MILES is a real measurement
    at your location, so it wins. Otherwise the nearest station is far enough
    away that an estimate for your exact spot usually fits better.
    """
    fresh = [r for r in station_rows if r.get("temp_f") is not None and r["age"] <= FRESH_MINUTES]
    fresh.sort(key=lambda r: r["miles"])
    if fresh and fresh[0]["miles"] <= CLOSE_MILES:
        r = fresh[0]
        return r, (f"{r['label']} is only {r['miles']:.1f} miles away and reported "
                   f"{round(r['age'])} minutes ago, so it is a real measurement at your location.")
    nearest = fresh[0] if fresh else None
    for r in other_rows:
        if r.get("temp_f") is not None:
            if nearest:
                why = (f"The nearest station with a recent reading is {nearest['miles']:.1f} miles away, "
                       f"so an estimate for your exact spot fits better.")
            else:
                why = f"No station within range has a recent reading."
            return r, why
    if fresh:
        return fresh[0], "It is the nearest station with a recent reading."
    return None, "No source answered."


def with_age(row):
    row["age"] = age_minutes(row["time"]) if row.get("time") else 9999
    return row


def current_reading(cfg, loc, points, hourly, errors):
    choice = cfg.get("source", "current_source", fallback="auto").strip() or "auto"

    def attempt(fn, *args):
        try:
            return with_age(fn(*args))
        except Exception as e:  # one source failing should not stop the panel
            errors.append(str(e))
            return None

    if choice.startswith("station:"):
        sid = choice.split(":", 1)[1].strip().upper()
        st = next((s for s in points.get("station_list", []) if s["id"] == sid), None)
        if st:
            r = attempt(station_reading, st)
            if r and r["age"] <= 180:
                return r
            errors.append(f"Station {sid} has no recent reading, using the best fit instead.")
        else:
            errors.append(f"Station {sid} is not near your location, using the best fit instead.")
    elif choice == "open-meteo":
        r = attempt(openmeteo_reading, loc)
        if r:
            return r
    elif choice == "nws-grid":
        r = attempt(grid_reading, hourly)
        if r:
            return r

    # Automatic: same rule as the comparison, but only asks the nearest station.
    stations = nearby_stations(cfg, points)
    station_rows = []
    if stations and stations[0]["miles"] <= CLOSE_MILES:
        r = attempt(station_reading, stations[0])
        if r:
            station_rows.append(r)
    if station_rows and station_rows[0]["age"] <= FRESH_MINUTES:
        best, _ = best_fit_rule(station_rows, [])
        if best:
            return best
    others = [r for r in (attempt(openmeteo_reading, loc), attempt(grid_reading, hourly)) if r]
    if others:
        return others[0]
    for st in stations[:3]:
        r = attempt(station_reading, st)
        if r and r["age"] <= 180:
            return r
    return None


def compare_sources(cfg):
    """Ask every nearby source for its current temperature.

    Returns (rows, best_row, reason). Rows are sorted by distance.
    """
    loc = resolve_location(cfg)
    points = nws_points(loc)
    data, _ = get_weather(cfg)
    hourly = (data or {}).get("hourly") or []
    station_rows = []
    for st in nearby_stations(cfg, points)[:6]:
        try:
            station_rows.append(with_age(station_reading(st)))
        except Exception as e:
            station_rows.append({"source_key": f"station:{st['id']}", "label": f"{st['id']} {st['name']}",
                                 "kind": "Weather station", "miles": st["miles"], "temp_f": None,
                                 "age": 9999, "error": str(e)})
    other_rows = []
    for fn, arg in ((openmeteo_reading, loc), (grid_reading, hourly)):
        try:
            other_rows.append(with_age(fn(arg)))
        except Exception as e:
            other_rows.append({"source_key": "open-meteo" if fn is openmeteo_reading else "nws-grid",
                               "label": "Open-Meteo estimate" if fn is openmeteo_reading else "NWS forecast",
                               "kind": "", "miles": 0.0, "temp_f": None, "age": 9999, "error": str(e)})
    best, reason = best_fit_rule(station_rows, other_rows)
    rows = sorted(other_rows + station_rows, key=lambda r: r["miles"])
    return rows, best, reason


def source_summary(cur):
    """'KCLE Cleveland Hopkins, 6.2 mi away, reading from 3:51 PM'"""
    parts = [cur.get("label") or cur.get("source") or "Unknown source"]
    if cur.get("miles"):
        parts.append(f"{cur['miles']:.1f} mi away")
    if cur.get("time"):
        when = parse_time(cur["time"]).astimezone().strftime("%-I:%M %p")
        parts.append(f"reading from {when}" if cur.get("source_key", "").startswith("station:") else f"as of {when}")
    return ", ".join(parts)


def fetch_weather(cfg):
    loc = resolve_location(cfg)
    lat, lon = round(loc["lat"], 4), round(loc["lon"], 4)

    points = nws_points(loc)
    errors = []

    hourly = []
    try:
        for p in http_json(points["hourly"])["properties"]["periods"][:72]:
            pop = (p.get("probabilityOfPrecipitation") or {}).get("value")
            rh = (p.get("relativeHumidity") or {}).get("value")
            hourly.append({
                "start": p["startTime"],
                "temp_f": p["temperature"] if p.get("temperatureUnit", "F") == "F" else c_to_f(p["temperature"]),
                "pop": pop or 0,
                "short": p.get("shortForecast", ""),
                "wind": f"{p.get('windSpeed', '')} {p.get('windDirection', '')}".strip(),
                "wind_mph": wind_mph(p.get("windSpeed")),
                "rh": rh,
                "is_day": p.get("isDaytime", True),
            })
    except (RuntimeError, KeyError) as e:
        errors.append(str(e))

    daily = []
    try:
        for p in http_json(points["forecast"])["properties"]["periods"]:
            pop = (p.get("probabilityOfPrecipitation") or {}).get("value")
            daily.append({
                "name": p.get("name", ""),
                "start": p["startTime"],
                "is_day": p.get("isDaytime", True),
                "temp_f": p["temperature"] if p.get("temperatureUnit", "F") == "F" else c_to_f(p["temperature"]),
                "pop": pop or 0,
                "short": p.get("shortForecast", ""),
                "detail": p.get("detailedForecast", ""),
                "wind": f"{p.get('windSpeed', '')} {p.get('windDirection', '')}".strip(),
            })
    except (RuntimeError, KeyError) as e:
        errors.append(str(e))

    current = current_reading(cfg, loc, points, hourly, errors)
    if not current:
        raise RuntimeError("No weather data available. " + "; ".join(errors))

    feels = current.get("wind_chill_f") or current.get("heat_index_f")
    if feels is None:
        feels = wind_chill_f(current["temp_f"], current.get("wind_mph")) or \
            heat_index_f(current["temp_f"], current.get("rh"))
    current["feels_f"] = feels if feels is not None else current["temp_f"]

    alerts = []
    try:
        data = http_json(f"{NWS}/alerts/active?point={lat},{lon}")
        for f in data.get("features", []):
            a = f["properties"]
            alerts.append({
                "id": a.get("id") or f.get("id"),
                "event": a.get("event", "Weather alert"),
                "severity": a.get("severity", ""),
                "headline": a.get("headline") or a.get("event", ""),
                "description": a.get("description") or "",
                "instruction": a.get("instruction") or "",
                "ends": a.get("ends") or a.get("expires"),
            })
    except (RuntimeError, KeyError) as e:
        errors.append(str(e))

    location = loc.get("name") or f"{lat}, {lon}"
    return {
        "fetched": time.time(),
        "location": location,
        "current": current,
        "today_high": remember_today_high(location, daily),
        "hourly": hourly,
        "daily": daily,
        "alerts": alerts,
        "errors": errors,
    }


def local_today(daily):
    """Today's date at the forecast location, which may be in another time zone."""
    return dt.datetime.now(parse_time(daily[0]["start"]).tzinfo).date()


def daily_highs(daily):
    """{date: high} for each daytime period in the NWS daily forecast."""
    return {parse_time(p["start"]).date(): p["temp_f"] for p in daily if p["is_day"]}


def remember_today_high(location, daily):
    """Today's forecast high. NWS drops it in the evening, so keep the last one seen."""
    if not daily:
        return None
    today = local_today(daily)
    high = daily_highs(daily).get(today)
    if high is not None:
        return {"date": today.isoformat(), "temp_f": high}
    old = read_json(CACHE_FILE) or {}
    kept = old.get("today_high")
    if kept and kept["date"] == today.isoformat() and old.get("location") == location:
        return kept
    return None


def get_weather(cfg, force=False):
    """Return (data, error). Uses the cache when it is fresh enough."""
    cached = read_json(CACHE_FILE)
    max_age = max(2.0, cfg_float(cfg, "advanced", "refresh_minutes", 10)) * 60
    if cached and not force and time.time() - cached.get("fetched", 0) < max_age:
        return cached, None
    try:
        data = fetch_weather(cfg)
        write_json(CACHE_FILE, data)
        return data, None
    except Exception as e:  # network down etc. Fall back to old data.
        return cached, str(e)


def today_low_high(data):
    """High for today and low for tonight, from the NWS daily forecast."""
    high = low = None
    daily = data.get("daily", [])
    kept = data.get("today_high")
    if daily and kept and kept["date"] == local_today(daily).isoformat():
        high = kept["temp_f"]
    for p in daily[:3]:
        if p["is_day"] and high is None:
            high = p["temp_f"]
        if not p["is_day"] and low is None:
            low = p["temp_f"]
    t = data["current"]["temp_f"]
    if high is not None and t > high:
        high = t
    if low is not None and t < low:
        low = t
    return low, high


def temp_trend(cfg, data):
    """One line on whether the daily highs are getting warmer or colder, or None."""
    daily = data.get("daily", [])
    if not daily:
        return None
    today = local_today(daily)
    highs = {day: f for day, f in daily_highs(daily).items()
             if today <= day <= today + dt.timedelta(days=TREND_DAYS)}
    kept = data.get("today_high")
    if today in highs or (kept and kept["date"] == today.isoformat()):
        highs[today] = today_low_high(data)[1]  # the same high the tooltip shows
    elif highs and data["current"]["temp_f"] - highs[min(highs)] >= TREND_MIN_CHANGE_F:
        # Evening, and today's high was never seen, but it's already warmer now
        # than the next day will get, so today's high was at least this.
        highs[today] = data["current"]["temp_f"]
    days = sorted(highs.items())
    if len(days) < 2:
        return None

    # Follow the highs from the first day, starting a new step each time they
    # turn around by at least the minimum change.
    points = [days[0]]
    steps = []
    for day, f in days[1:]:
        change = f - points[-1][1]
        word = "warmer" if change > 0 else "colder"
        if steps and word == steps[-1] and change:
            points[-1] = (day, f)
        elif abs(change) >= TREND_MIN_CHANGE_F:
            steps.append(word)
            points.append((day, f))

    u = units(cfg)
    if not steps:
        low, high = min(highs.values()), max(highs.values())
        span = fmt_temp(low, u)
        if fmt_temp(high, u) != span:
            span = f"{fmt_temp(low, u, with_unit=False)} to {fmt_temp(high, u)}"
        return f"Staying about the same: highs {span} through {days[-1][0]:%A}"
    temps = ", ".join(f"{fmt_temp(f, u)} {'today' if day == today else format(day, '%A')}"
                      for day, f in points)
    return f"Getting {', then '.join(steps)}: high {temps}"


def temp_state(cfg, data):
    """'cold', 'hot' or 'normal' using the thresholds."""
    u = units(cfg)
    low = cfg_float(cfg, "display", "low_threshold", 40 if u == "F" else 4)
    high = cfg_float(cfg, "display", "high_threshold", 85 if u == "F" else 29)
    cur = data["current"]
    f = cur["feels_f"] if cfg_bool(cfg, "display", "use_feels_like") else cur["temp_f"]
    v = to_units(f, u)
    if v < low:
        return "cold"
    if v > high:
        return "hot"
    return "normal"


def upcoming_precip(cfg, data):
    """Hours in the next N hours where precipitation is likely."""
    hours = cfg_float(cfg, "notifications", "precip_hours", 2)
    min_pop = cfg_float(cfg, "notifications", "precip_min_chance", 40)
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for h in data.get("hourly", []):
        start = parse_time(h["start"])
        end = start + dt.timedelta(hours=1)
        if end <= now:
            continue
        if (start - now).total_seconds() > hours * 3600:
            break
        kinds = precip_types(h["short"])
        if kinds and h["pop"] >= min_pop:
            out.append((h, kinds))
    return out


# --------------------------------------------------------------------------
# Notifications
# --------------------------------------------------------------------------

def notify(title, body, urgency="normal", icon="weather-showers"):
    if not shutil.which("notify-send"):
        return False
    try:
        subprocess.run(["notify-send", "-a", APP_NAME, "-u", urgency, "-i", icon, title, body],
                       timeout=10, check=False)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def check_notifications(cfg, data):
    state = read_json(NOTIFIED_FILE, {}) or {}
    now = time.time()
    state = {k: v for k, v in state.items() if now - v < 3 * 86400}
    u = units(cfg)
    changed = False

    if cfg_bool(cfg, "notifications", "precip_alerts"):
        repeat = cfg_float(cfg, "notifications", "precip_repeat_hours", 3) * 3600
        by_kind = {}
        for h, kinds in upcoming_precip(cfg, data):
            for k in kinds:
                by_kind.setdefault(k, h)
        for kind, h in by_kind.items():
            key = f"precip:{kind}"
            if now - state.get(key, 0) < repeat:
                continue
            start = parse_time(h["start"]).astimezone()
            mins = (start - dt.datetime.now(start.tzinfo)).total_seconds() / 60
            when = "now" if mins <= 0 else f"around {start.strftime('%-I %p')}"
            icon = {"Snow": "weather-snow", "Sleet": "weather-snow",
                    "Freezing rain": "weather-snow", "Thunderstorms": "weather-storm"}.get(kind, "weather-showers")
            urgency = "critical" if kind in ("Freezing rain", "Sleet") else "normal"
            notify(f"{kind} expected {when}",
                   f"{h['short']}, {round(h['pop'])}% chance. Temperature {fmt_temp(h['temp_f'], u)}.",
                   urgency, icon)
            state[key] = now
            changed = True

    if cfg_bool(cfg, "notifications", "nws_alerts"):
        for a in data.get("alerts", []):
            key = f"alert:{a['id']}"
            if key in state:
                continue
            urgency = "critical" if a["severity"] in ("Extreme", "Severe") else "normal"
            body = a["headline"]
            if a["instruction"]:
                body += "\n\n" + a["instruction"][:400]
            notify(a["event"], body, urgency, "dialog-warning")
            state[key] = now
            changed = True

    if changed:
        write_json(NOTIFIED_FILE, state)


# --------------------------------------------------------------------------
# Panel output (xfce4-genmon-plugin)
# --------------------------------------------------------------------------

def weather_summary(cfg, data, precip):
    """The lines shown when you hover over the panel item, also used in the tray menu."""
    u = units(cfg)
    cur = data["current"]
    low, high = today_low_high(data)
    lines = [data["location"],
             f"{fmt_temp(cur['temp_f'], u)}, {cur.get('text') or ''}".rstrip(", "),
             f"Feels like {fmt_temp(cur['feels_f'], u)}"]
    if low is not None or high is not None:
        lines.append(f"High {fmt_temp(high, u)}  Low {fmt_temp(low, u)}")
    trend = temp_trend(cfg, data)
    if trend:
        lines.append(trend)
    for h, kinds in precip[:1]:
        t = parse_time(h["start"]).astimezone().strftime("%-I %p")
        lines.append(f"{' / '.join(kinds)} expected around {t} ({round(h['pop'])}%)")
    for a in data.get("alerts", []):
        lines.append(f"⚠ {a['event']}")
    return lines


def state_color(cfg, state):
    return {"cold": cfg.get("display", "cold_color", fallback=""),
            "hot": cfg.get("display", "hot_color", fallback="")}.get(
        state, cfg.get("display", "normal_color", fallback="")).strip()


def is_frozen(kinds):
    return any(k in ("Snow", "Sleet", "Freezing rain") for k in kinds)


def panel():
    if tray_pid():
        # The tray icon shows the temperature and sends the notifications.
        print(f"<txt></txt><tool>{html.escape(APP_NAME)} is showing in the system tray.</tool>")
        return
    cfg = load_config()
    click = f"<txtclick>python3 {SCRIPT_PATH} popup</txtclick>"
    try:
        data, err = get_weather(cfg)
    except Exception as e:
        data, err = None, str(e)
    if not data:
        msg = err or "No data yet"
        print(f"<txt>--°</txt><tool>{html.escape(APP_NAME + ': ' + msg)}</tool>{click}")
        return

    u = units(cfg)
    cur = data["current"]
    state = temp_state(cfg, data)
    color = state_color(cfg, state)
    symbol = {"cold": "❄ ", "hot": "☀ "}.get(state, "")
    alert_mark = " ⚠" if data.get("alerts") else ""
    precip = upcoming_precip(cfg, data)
    precip_mark = ""
    if precip:
        precip_mark = " ❆" if is_frozen(precip[0][1]) else " ☂"

    text = html.escape(f"{symbol}{fmt_temp(cur['temp_f'], u)}{precip_mark}{alert_mark}")
    if color:
        text = f"<span foreground='{html.escape(color)}'>{text}</span>"
    if state != "normal":
        text = f"<b>{text}</b>"
    pt = cfg_float(cfg, "display", "panel_font_size", 0)
    if pt > 0:
        text = f"<span size='{int(pt * 1024)}'>{text}</span>"

    lines = weather_summary(cfg, data, precip)
    age = int((time.time() - data["fetched"]) / 60)
    lines.append(f"Now from: {source_summary(cur)}")
    lines.append(f"Updated {age} min ago" + (" (offline, showing old data)" if err else ""))
    lines.append("Click for the forecast")
    tooltip = html.escape("\n".join(lines))
    print(f"<txt>{text}</txt><tool>{tooltip}</tool>{click}")

    if not err:
        try:
            check_notifications(cfg, data)
        except Exception:
            pass


# --------------------------------------------------------------------------
# System tray icon (desktops other than XFCE)
# --------------------------------------------------------------------------

TRAY_ICON_DIR = os.path.join(CACHE_DIR, "tray")
TRAY_LOCK_FILE = os.path.join(CACHE_DIR, "tray.lock")
TRAY_HELP_FILE = os.path.join(CACHE_DIR, "tray-help-shown")
AUTOSTART_FILE = os.path.join(os.path.dirname(CONFIG_DIR), "autostart", "weather-panel-tray.desktop")

TRAY_PACKAGES = "python3-gi python3-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1"
TRAY_MISSING = f"The tray icon needs a few more packages.\nRun: sudo apt install {TRAY_PACKAGES}"
TRAY_NORMAL_COLOR = "#2B3440"
TRAY_RAIN_COLOR = "#2E8BFF"
TRAY_SNOW_COLOR = "#FFFFFF"
TRAY_ALERT_COLOR = "#FFD21F"


def set_autostart(on):
    """Start the tray icon at login, or stop doing so."""
    if not on:
        try:
            os.remove(AUTOSTART_FILE)
        except FileNotFoundError:
            pass
        return
    # Quoting rules for Exec in .desktop files.
    path = re.sub(r'(["`$\\])', r"\\\1", SCRIPT_PATH).replace("\\", "\\\\").replace("%", "%%")
    os.makedirs(os.path.dirname(AUTOSTART_FILE), exist_ok=True)
    with open(AUTOSTART_FILE, "w") as f:
        f.write("[Desktop Entry]\n"
                "Type=Application\n"
                f"Name={APP_NAME}\n"
                "Comment=Temperature in the system tray\n"
                f'Exec=python3 "{path}" tray\n'
                "Icon=weather-few-clouds\n"
                "Terminal=false\n")


def tray_pid():
    """Process id of the running tray icon, or None."""
    try:
        with open(TRAY_LOCK_FILE) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                return int(f.read())
    except (OSError, ValueError):
        pass
    return None


def load_tray_libraries():
    """Return (Gtk, GLib, AppIndicator). Raises ImportError or ValueError if one is missing."""
    import cairo  # noqa: F401  (used by draw_tray_icon)
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    try:
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3 as AppIndicator
    except (ImportError, ValueError):
        gi.require_version("AppIndicator3", "0.1")
        from gi.repository import AppIndicator3 as AppIndicator
    return Gtk, GLib, AppIndicator


def use_display(where):
    """Show the temperature in the "tray" or on the "panel", not both.
    Returns a message if that isn't possible."""
    if where == "panel":
        set_autostart(False)
        pid = tray_pid()
        if pid:
            os.kill(pid, signal.SIGTERM)
        return None
    try:
        load_tray_libraries()
    except (ImportError, ValueError):
        return TRAY_MISSING
    set_autostart(True)
    if not tray_pid():
        subprocess.Popen([sys.executable, SCRIPT_PATH, "tray"], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return None


def tray_view(cfg, data, err):
    """What the tray shows: the icon's text, colors and marks, and the menu lines."""
    if not data:
        return {"text": "--", "background": TRAY_NORMAL_COLOR, "marks": [],
                "title": f"{APP_NAME}: no data", "lines": [err or "No data yet"]}
    precip = upcoming_precip(cfg, data)
    marks = []
    if precip:
        marks.append(TRAY_SNOW_COLOR if is_frozen(precip[0][1]) else TRAY_RAIN_COLOR)
    if data.get("alerts"):
        marks.append(TRAY_ALERT_COLOR)
    u = units(cfg)
    lines = weather_summary(cfg, data, precip)
    lines.append(f"Now from: {source_summary(data['current'])}")
    fetched = dt.datetime.fromtimestamp(data["fetched"]).strftime("%-I:%M %p")
    lines.append(f"Offline, showing data from {fetched}" if err else f"Updated {fetched}")
    return {"text": fmt_temp(data["current"]["temp_f"], u, with_unit=False),
            "background": state_color(cfg, temp_state(cfg, data)) or TRAY_NORMAL_COLOR,
            "marks": marks,
            "title": f"{fmt_temp(data['current']['temp_f'], u)} {data['location']}",
            "lines": lines}


def draw_tray_icon(path, text, background, marks):
    """Draw the temperature as large as it fits. The desktop scales it to its tray size."""
    import cairo
    size = 64
    m = re.fullmatch(r"#([0-9A-Fa-f]{6})", background) or re.fullmatch(r"#(.{6})", TRAY_NORMAL_COLOR)

    def rgb(hexa):
        return tuple(int(hexa[i:i + 2], 16) / 255 for i in (0, 2, 4))

    r, g, b = rgb(m.group(1))
    # Dark text on a light background, light text on a dark one.
    ink = (0, 0, 0) if 0.299 * r + 0.587 * g + 0.114 * b > 0.5 else (1, 1, 1)
    # There is no room for the degree sign next to three characters, e.g. 102 or -12.
    if len(text.rstrip("°")) > 2:
        text = text.rstrip("°")

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(surface)
    radius = 10
    c.new_sub_path()
    c.arc(size - radius, radius, radius, -math.pi / 2, 0)
    c.arc(size - radius, size - radius, radius, 0, math.pi / 2)
    c.arc(radius, size - radius, radius, math.pi / 2, math.pi)
    c.arc(radius, radius, radius, math.pi, 3 * math.pi / 2)
    c.close_path()
    c.clip()
    c.set_source_rgb(r, g, b)
    c.paint()

    # Marks are a strip along the bottom, split in two when there are two.
    strip = 14 if marks else 0
    for i, color in enumerate(marks):
        c.set_source_rgb(*rgb(color[1:]))
        c.rectangle(i * size / len(marks), size - strip, size / len(marks), strip)
        c.fill()
    if marks:
        c.set_source_rgb(0, 0, 0)
        c.rectangle(0, size - strip - 2, size, 2)
        c.fill()

    c.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(100)
    x, y, w, h = c.text_extents(text)[:4]
    room_w, room_h = size - 6, size - strip - 10
    scale_y = min(room_h / h, room_w / w * 1.35)  # letters may be narrowed a little
    scale_x = min(scale_y, room_w / w)
    c.translate(size / 2, (size - strip) / 2)
    c.scale(scale_x, scale_y)
    c.move_to(-x - w / 2, -y - h / 2)
    c.set_source_rgb(*ink)
    c.show_text(text)
    tmp = path + ".tmp"
    surface.write_to_png(tmp)
    os.replace(tmp, path)


def tray_icon_file(view):
    """Path of the icon for this view. Each look has its own name, because
    desktops keep showing the old picture when a file's contents change."""
    look = [view["text"].rstrip("°") or "x", view["background"], *view["marks"]]
    name = "weather-" + re.sub(r"[^0-9A-Za-z-]+", "_", "_".join(look)) + ".png"
    path = os.path.join(TRAY_ICON_DIR, name)
    if not os.path.exists(path):
        os.makedirs(TRAY_ICON_DIR, exist_ok=True)
        draw_tray_icon(path, view["text"], view["background"], view["marks"])
    return path


def mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def run_tray():
    try:
        Gtk, GLib, AppIndicator = load_tray_libraries()
    except (ImportError, ValueError):
        notify(APP_NAME, TRAY_MISSING, "normal", "dialog-error")
        print(TRAY_MISSING, file=sys.stderr)
        return 1
    if not Gtk.init_check([])[0]:
        print("The tray icon needs a graphical desktop.", file=sys.stderr)
        return 1

    # Only one tray icon at a time. The lock ends when this program ends.
    os.makedirs(CACHE_DIR, exist_ok=True)
    lock = open(TRAY_LOCK_FILE, "a")
    for _ in range(5):  # tray_pid() may hold the lock for a moment
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.2)
    else:
        print("The tray icon is already running.")
        return 0
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()

    class Tray:
        CHECK_SECONDS = 3
        REFRESH_SECONDS = 60

        def __init__(self):
            self.busy = False
            self.again = False
            self.last_refresh = 0.0
            self.script_seen = mtime(SCRIPT_PATH)
            self.files_seen = None
            self.icon = None
            self.menu = Gtk.Menu()
            forecast = self.add_item("Open forecast", lambda *_: self.open_window("popup"))
            self.menu.append(Gtk.SeparatorMenuItem())
            self.line_items = []
            self.after_lines = Gtk.SeparatorMenuItem()
            self.menu.append(self.after_lines)
            self.add_item("Refresh", lambda *_: self.refresh(force=True))
            self.add_item("Settings", lambda *_: self.open_window("settings"))
            login = Gtk.CheckMenuItem(label="Start when I log in", active=os.path.exists(AUTOSTART_FILE))
            login.connect("toggled", lambda item: set_autostart(item.get_active()))
            self.menu.append(login)
            self.add_item("Quit", lambda *_: Gtk.main_quit())
            self.menu.show_all()

            view = tray_view(load_config(), None, "Loading…")
            self.indicator = AppIndicator.Indicator.new(
                "weather-panel", tray_icon_file(view), AppIndicator.IndicatorCategory.APPLICATION_STATUS)
            self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            self.indicator.set_menu(self.menu)
            self.indicator.set_secondary_activate_target(forecast)  # middle click
            self.show(view)
            self.refresh()
            GLib.timeout_add_seconds(self.CHECK_SECONDS, self.check)
            GLib.timeout_add_seconds(15, self.explain_if_hidden)

        def add_item(self, label, callback):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", callback)
            self.menu.append(item)
            return item

        def open_window(self, mode):
            GLib.spawn_async([sys.executable, SCRIPT_PATH, mode])

        def show(self, view):
            path = tray_icon_file(view)
            if path != self.icon:
                self.indicator.set_icon_full(path, view["title"])
                self.icon = path
            self.indicator.set_title(view["title"])
            for i, text in enumerate(view["lines"]):
                if i == len(self.line_items):
                    item = Gtk.MenuItem(label=text, sensitive=False)
                    self.menu.insert(item, self.menu.get_children().index(self.after_lines))
                    self.line_items.append(item)
                item = self.line_items[i]
                if item.get_label() != text:
                    item.set_label(text)
                item.show()
            for item in self.line_items[len(view["lines"]):]:
                item.hide()

        def check(self):
            """Follow changes made by the forecast and settings windows."""
            seen = mtime(SCRIPT_PATH)
            if seen is not None and seen != self.script_seen:
                # Update app installed a new version: continue as that version.
                os.execv(sys.executable, [sys.executable, SCRIPT_PATH, "tray"])
            if (mtime(CONFIG_FILE), mtime(CACHE_FILE)) != self.files_seen or \
                    time.time() - self.last_refresh >= self.REFRESH_SECONDS:
                self.refresh()
            return True

        def refresh(self, force=False):
            if self.busy:
                self.again = self.again or force
                return
            self.busy = True
            self.last_refresh = time.time()
            # Downloading can be slow, so keep the menu usable meanwhile.
            threading.Thread(target=self.work, args=(force,), daemon=True).start()

        def work(self, force):
            config_seen = mtime(CONFIG_FILE)
            try:
                cfg = load_config()
                data, err = get_weather(cfg, force=force)
                view = tray_view(cfg, data, err)
            except Exception as e:  # e.g. a typing mistake in config.ini
                cfg, data, err = None, None, str(e)
                view = None
            if data and not err:
                try:
                    check_notifications(cfg, data)
                except Exception:
                    pass
            GLib.idle_add(self.finish, view, err, (config_seen, mtime(CACHE_FILE)))

        def finish(self, view, err, files_seen):
            self.busy = False
            self.files_seen = files_seen
            self.show(view or {"text": "--", "background": TRAY_NORMAL_COLOR, "marks": [],
                               "title": f"{APP_NAME}: problem", "lines": [err]})
            if self.again:
                self.again = False
                self.refresh(force=True)
            return False

        def explain_if_hidden(self):
            """GNOME shows no tray icons without an extension. Say so once."""
            gnome = "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
            if gnome and not self.indicator.get_property("connected") and not os.path.exists(TRAY_HELP_FILE):
                notify(f"{APP_NAME} is running, but its icon is hidden",
                       "GNOME needs the AppIndicator extension to show tray icons. On Debian and Ubuntu, "
                       "install gnome-shell-extension-appindicator, log out and in, and turn it on in the "
                       "Extensions app. Weather notifications work without it.", "normal", "dialog-information")
                with open(TRAY_HELP_FILE, "w"):
                    pass
            return False

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    Tray()
    Gtk.main()
    return 0


# --------------------------------------------------------------------------
# Terminal output
# --------------------------------------------------------------------------

def terminal_test():
    cfg = load_config()
    print(f"Settings file: {CONFIG_FILE}")
    data, err = get_weather(cfg, force=True)
    if err:
        print(f"Problem: {err}")
    if not data:
        return 1
    u = units(cfg)
    cur = data["current"]
    low, high = today_low_high(data)
    print(f"Location:   {data['location']}")
    print(f"Now:        {fmt_temp(cur['temp_f'], u)}  {cur.get('text', '')}")
    print(f"Feels like: {fmt_temp(cur['feels_f'], u)}")
    print(f"Today:      high {fmt_temp(high, u)}, low {fmt_temp(low, u)}")
    print(f"Panel:      {temp_state(cfg, data)}")
    print(f"Now from:   {source_summary(cur)}")
    for a in data["alerts"]:
        print(f"ALERT:      {a['headline']}")
    print("\nNext 12 hours:")
    for h in data["hourly"][:12]:
        t = parse_time(h["start"]).astimezone().strftime("%a %-I %p")
        kinds = ", ".join(precip_types(h["short"])) or "-"
        print(f"  {t:<10} {fmt_temp(h['temp_f'], u):>6}  {round(h['pop']):>3}%  {kinds:<18} {h['short']}")
    return 0


# --------------------------------------------------------------------------
# GTK windows (forecast popup and settings)
# --------------------------------------------------------------------------

def run_gtk(mode):
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk, GLib, Pango
    except (ImportError, ValueError):
        msg = "The forecast window needs python3-gi and gir1.2-gtk-3.0.\nRun: sudo apt install python3-gi gir1.2-gtk-3.0"
        if shutil.which("zenity"):
            subprocess.run(["zenity", "--error", "--text", msg])
        else:
            notify(APP_NAME, msg, "normal", "dialog-error")
        print(msg, file=sys.stderr)
        return 1

    from gi.repository import Gdk
    css = {"provider": None}

    def window_scale():
        return max(50.0, min(400.0, cfg_float(load_config(), "display", "window_text_scale", 100)))

    def apply_text_scale():
        """Make all text in our windows bigger or smaller."""
        screen = Gdk.Screen.get_default()
        if css["provider"] is not None:
            Gtk.StyleContext.remove_provider_for_screen(screen, css["provider"])
            css["provider"] = None
        scale = window_scale()
        if abs(scale - 100) < 1:
            return
        font = Gtk.Settings.get_default().props.gtk_font_name or "Sans 10"
        m = re.search(r"(\d+(?:\.\d+)?)\s*$", font)
        base = float(m.group(1)) if m else 10.0
        provider = Gtk.CssProvider()
        provider.load_from_data(f"* {{ font-size: {base * scale / 100:.1f}pt; }}".encode())
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        css["provider"] = provider

    apply_text_scale()

    class SettingsDialog(Gtk.Dialog):
        def __init__(self, parent):
            super().__init__(title=f"{APP_NAME} settings", transient_for=parent, modal=True)
            self.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.OK)
            self.set_default_response(Gtk.ResponseType.OK)
            cfg = load_config()
            grid = Gtk.Grid(column_spacing=12, row_spacing=8, margin=14)
            # Scroll if large text makes the settings taller than the screen.
            scroller = Gtk.ScrolledWindow()
            scroller.set_propagate_natural_height(True)
            scroller.set_propagate_natural_width(True)
            display = Gdk.Display.get_default()
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            area = monitor.get_workarea()
            scroller.set_max_content_height(int(area.height * 0.75))
            scroller.set_max_content_width(int(area.width * 0.85))
            scroller.add(grid)
            self.get_content_area().pack_start(scroller, True, True, 0)
            self.fields = {}
            row = [0]

            def heading(text):
                lbl = Gtk.Label(xalign=0)
                lbl.set_markup(f"<b>{html.escape(text)}</b>")
                grid.attach(lbl, 0, row[0], 2, 1)
                row[0] += 1

            def entry(section, key, label, width=20, hint=""):
                grid.attach(Gtk.Label(label=label, xalign=0), 0, row[0], 1, 1)
                e = Gtk.Entry(text=cfg.get(section, key, fallback=""), width_chars=width)
                if hint:
                    e.set_placeholder_text(hint)
                grid.attach(e, 1, row[0], 1, 1)
                self.fields[(section, key)] = e
                row[0] += 1

            def check(section, key, label):
                c = Gtk.CheckButton(label=label, active=cfg_bool(cfg, section, key))
                grid.attach(c, 0, row[0], 2, 1)
                self.fields[(section, key)] = c
                row[0] += 1

            heading("Location (US)")
            entry("location", "zip", "ZIP code", 8, "e.g. 44101")
            entry("location", "city", "City", 20, "e.g. Cleveland")
            entry("location", "state", "State", 4, "e.g. OH")
            heading("Panel")
            grid.attach(Gtk.Label(label="Show temperature in", xalign=0), 0, row[0], 1, 1)
            self.show_in = Gtk.ComboBoxText()
            self.show_in.append("panel", "XFCE panel item (genmon)")
            self.show_in.append("tray", "System tray icon")
            self.orig_show_in = "tray" if tray_pid() or os.path.exists(AUTOSTART_FILE) else "panel"
            self.show_in.set_active_id(self.orig_show_in)
            grid.attach(self.show_in, 1, row[0], 1, 1)
            row[0] += 1
            grid.attach(Gtk.Label(label="Units", xalign=0), 0, row[0], 1, 1)
            self.units = Gtk.ComboBoxText()
            self.units.append("F", "°F (Fahrenheit)")
            self.units.append("C", "°C (Celsius)")
            self.units.set_active_id(units(cfg))
            self.orig_units = units(cfg)
            grid.attach(self.units, 1, row[0], 1, 1)
            row[0] += 1
            entry("display", "low_threshold", "Cold below", 6)
            entry("display", "high_threshold", "Hot above", 6)
            self.orig_thresholds = {k: cfg.get("display", k, fallback="") for k in ("low_threshold", "high_threshold")}
            check("display", "use_feels_like", "Use the \"feels like\" temperature for cold and hot")

            def size_combo(key, label, choices, current):
                grid.attach(Gtk.Label(label=label, xalign=0), 0, row[0], 1, 1)
                combo = Gtk.ComboBoxText()
                for value, text in choices:
                    combo.append(value, text)
                if current not in [v for v, _ in choices]:
                    combo.append(current, current)
                combo.set_active_id(current)
                grid.attach(combo, 1, row[0], 1, 1)
                self.size_fields[key] = combo
                row[0] += 1

            self.size_fields = {}
            heading("Text size")
            pt = cfg_float(cfg, "display", "panel_font_size", 0)
            size_combo("panel_font_size", "Panel text",
                       [("0", "Theme default")] + [(str(n), f"{n} pt") for n in
                                                   (6, 7, 8, 9, 10, 11, 12, 13, 14, 16, 18, 20, 22, 24, 28, 32, 36, 40, 48)],
                       f"{pt:g}")
            sc = cfg_float(cfg, "display", "window_text_scale", 100)
            size_combo("window_text_scale", "Window text",
                       [(str(n), f"{n}%" + (" (normal)" if n == 100 else "")) for n in
                        (75, 90, 100, 110, 125, 150, 175, 200, 250, 300)],
                       f"{sc:g}")
            heading("Current temperature")
            grid.attach(Gtk.Label(label="Comes from", xalign=0), 0, row[0], 1, 1)
            self.source = Gtk.ComboBoxText()
            self.source.append("auto", "Best fit for my location (automatic)")
            self.source.append("open-meteo", "Open-Meteo estimate for my exact spot")
            self.source.append("nws-grid", "NWS forecast for my exact spot")
            loc = read_json(LOCATION_FILE) or {}
            radius = cfg_float(cfg, "source", "max_distance_miles", 15)
            listed = set()
            for st in ((loc.get("points") or {}).get("station_list") or []):
                if st["miles"] <= radius:
                    self.source.append(f"station:{st['id']}", f"Station {st['id']} {st['name']} ({st['miles']:.1f} mi)")
                    listed.add(f"station:{st['id']}")
            current_source = cfg.get("source", "current_source", fallback="auto").strip() or "auto"
            if current_source.startswith("station:") and current_source not in listed:
                self.source.append(current_source, f"Station {current_source[8:]}")
            self.source.set_active_id(current_source)
            if self.source.get_active_id() is None:
                self.source.set_active_id("auto")
            grid.attach(self.source, 1, row[0], 1, 1)
            row[0] += 1
            entry("source", "max_distance_miles", "Only stations within (miles)", 6)
            heading("Notifications")
            check("notifications", "precip_alerts", "Rain, sleet or snow coming soon")
            entry("notifications", "precip_hours", "Hours ahead to check", 6)
            entry("notifications", "precip_min_chance", "Minimum chance (%)", 6)
            check("notifications", "nws_alerts", "National Weather Service warnings and advisories")
            heading("App")
            upd = Gtk.Box(spacing=8)
            self.update_btn = Gtk.Button(label="Update app")
            self.update_btn.connect("clicked", self.on_update)
            upd.pack_start(self.update_btn, False, False, 0)
            self.update_msg = Gtk.Label(label=f"Version {VERSION}", xalign=0)
            self.update_msg.set_line_wrap(True)
            self.update_msg.set_max_width_chars(40)
            upd.pack_start(self.update_msg, True, True, 0)
            grid.attach(upd, 0, row[0], 2, 1)
            row[0] += 1
            note = Gtk.Label(xalign=0)
            note.set_markup(f"<small>More options: {html.escape(CONFIG_FILE)}</small>")
            grid.attach(note, 0, row[0], 2, 1)
            self.updated = False
            # Start at the top left, not scrolled to the first text box.
            # Long names in drop-down lists are shortened with "…".
            for w in grid.get_children():
                if isinstance(w, Gtk.ComboBoxText):
                    for cell in w.get_cells():
                        cell.set_property("ellipsize", Pango.EllipsizeMode.END)
                        cell.set_property("width-chars", 30)
            note.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            note.set_max_width_chars(50)
            self.show_all()
            self.get_widget_for_response(Gtk.ResponseType.OK).grab_focus()

            def to_top_left():
                scroller.get_hadjustment().set_value(0)
                scroller.get_vadjustment().set_value(0)
                return False
            GLib.idle_add(to_top_left)

        def on_update(self, *_):
            self.update_msg.set_text("Checking for a new version…")
            self.update_btn.set_sensitive(False)
            while Gtk.events_pending():
                Gtk.main_iteration()
            updated, msg = update_app(load_config())
            self.update_btn.set_sensitive(True)
            if updated:
                self.updated = True
                msg += " The window will restart when you close Settings."
            self.update_msg.set_text(msg)

        def save(self):
            values = {}
            for (section, key), w in self.fields.items():
                if isinstance(w, Gtk.CheckButton):
                    v = "yes" if w.get_active() else "no"
                else:
                    v = w.get_text().strip()
                    if key in ("low_threshold", "high_threshold", "precip_hours", "precip_min_chance",
                               "max_distance_miles"):
                        try:
                            float(v)
                        except ValueError:
                            return f"\"{v}\" is not a number."
                    if key == "state":
                        v = v.upper()
                    if key == "zip" and v and not re.fullmatch(r"\d{5}(-\d{4})?", v):
                        return "The ZIP code should be 5 digits."
                values.setdefault(section, {})[key] = v
            new_units = self.units.get_active_id() or "F"
            values["display"]["units"] = new_units
            values["source"]["current_source"] = self.source.get_active_id() or "auto"
            for key, combo in self.size_fields.items():
                values["display"][key] = combo.get_active_id() or ("0" if key == "panel_font_size" else "100")
            if new_units != self.orig_units:
                # Convert thresholds the user didn't change, so 40°F becomes 4°C.
                for k, orig in self.orig_thresholds.items():
                    if values["display"][k] == orig.strip():
                        f = float(orig)
                        v = (f - 32) * 5 / 9 if new_units == "C" else f * 9 / 5 + 32
                        values["display"][k] = str(round(v))
            loc = values["location"]
            if not loc["zip"] and not loc["city"]:
                return "Enter a ZIP code or a city."
            show_in = self.show_in.get_active_id()
            if show_in != self.orig_show_in:
                problem = use_display(show_in)
                if problem:
                    return problem
            save_config(values)
            return None

    class ForecastWindow(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title=APP_NAME)
            k = window_scale() / 100
            self.set_default_size(int(720 * k), int(560 * k))
            self.set_position(Gtk.WindowPosition.MOUSE)
            self.connect("key-press-event", self.on_key)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
            self.add(outer)

            self.header = Gtk.Label(xalign=0)
            self.header.set_line_wrap(True)
            outer.pack_start(self.header, False, False, 0)

            self.alert_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            outer.pack_start(self.alert_box, False, False, 0)

            self.notebook = Gtk.Notebook()
            outer.pack_start(self.notebook, True, True, 0)

            # Hourly
            self.hourly = Gtk.ListStore(str, str, str, str, str, str, str, str)
            view = Gtk.TreeView(model=self.hourly)
            for i, title in enumerate(["Time", "Temp", "Rain/Snow chance", "Type", "Conditions", "Wind"]):
                r = Gtk.CellRendererText()
                if i == 4:
                    r.set_property("ellipsize", Pango.EllipsizeMode.END)
                col = Gtk.TreeViewColumn(title, r, text=i)
                if i == 1:
                    col.add_attribute(r, "foreground", 6)
                if i == 3:
                    col.add_attribute(r, "foreground", 7)
                col.set_resizable(True)
                if i == 4:
                    col.set_expand(True)
                view.append_column(col)
            sw = Gtk.ScrolledWindow()
            sw.add(view)
            self.notebook.append_page(sw, Gtk.Label(label="Hourly"))

            # 7-day
            self.daily_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=8)
            sw2 = Gtk.ScrolledWindow()
            sw2.add(self.daily_box)
            self.notebook.append_page(sw2, Gtk.Label(label="7 days"))

            # Sources
            src = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=8)
            self.src_info = Gtk.Label(xalign=0)
            self.src_info.set_line_wrap(True)
            self.src_info.set_markup("Compare the current temperature from weather sources near you, "
                                     "and choose which one the panel uses. Click <b>Check sources</b>.")
            src.pack_start(self.src_info, False, False, 0)
            self.sources = Gtk.ListStore(str, str, str, str, str, str, str)
            self.src_view = Gtk.TreeView(model=self.sources)
            for i, title in enumerate(["", "Source", "Distance", "Now", "Reading", "Type"]):
                r = Gtk.CellRendererText()
                if i in (1, 5):
                    r.set_property("ellipsize", Pango.EllipsizeMode.END)
                col = Gtk.TreeViewColumn(title, r, text=i)
                col.set_resizable(True)
                if i in (1, 5):
                    col.set_expand(True)
                self.src_view.append_column(col)
            sw3 = Gtk.ScrolledWindow()
            sw3.add(self.src_view)
            src.pack_start(sw3, True, True, 0)
            row = Gtk.Box(spacing=6)
            for label, cb in (("Check sources", self.on_check_sources),
                              ("Use selected", self.on_use_selected),
                              ("Use best fit (automatic)", self.on_use_auto)):
                b = Gtk.Button(label=label)
                b.connect("clicked", cb)
                row.pack_start(b, False, False, 0)
            src.pack_start(row, False, False, 0)
            self.notebook.append_page(src, Gtk.Label(label="Sources"))

            buttons = Gtk.Box(spacing=6)
            self.status = Gtk.Label(xalign=0)
            buttons.pack_start(self.status, True, True, 0)
            for label, cb in (("♥ Donate", self.on_donate), ("Refresh", self.on_refresh), ("Settings", self.on_settings), ("Close", lambda *_: self.close())):
                b = Gtk.Button(label=label)
                b.connect("clicked", cb)
                buttons.pack_start(b, False, False, 0)
            outer.pack_start(buttons, False, False, 0)
            self.show_all()

        def on_key(self, _w, event):
            from gi.repository import Gdk
            if event.keyval == Gdk.KEY_Escape:
                self.close()

        def on_donate(self, *_):
            try:
                Gtk.show_uri_on_window(self, DONATE_URL, Gdk.CURRENT_TIME)
            except GLib.Error:
                self.status.set_text(f"Could not open a web browser. The donate page is {DONATE_URL}")

        def on_refresh(self, *_):
            self.load(force=True)

        def on_check_sources(self, *_):
            self.src_info.set_text("Checking nearby sources…")
            while Gtk.events_pending():
                Gtk.main_iteration()
            cfg = load_config()
            try:
                rows, best, reason = compare_sources(cfg)
            except Exception as e:
                self.src_info.set_text(f"Could not check sources: {e}")
                return
            u = units(cfg)
            chosen = cfg.get("source", "current_source", fallback="auto").strip() or "auto"
            data = read_json(CACHE_FILE) or {}
            in_use = (data.get("current") or {}).get("source_key")
            self.sources.clear()
            for r in rows:
                marks = []
                if best is not None and r is best:
                    marks.append("★")
                if r["source_key"] == in_use:
                    marks.append("✓")
                if r.get("temp_f") is None:
                    now_txt, age_txt = "—", "no reading"
                else:
                    now_txt = fmt_temp(r["temp_f"], u)
                    age_txt = f"{round(r['age'])} min ago" if r["age"] >= 1 else "just now"
                dist = "your spot" if r["miles"] == 0 else f"{r['miles']:.1f} mi"
                self.sources.append([" ".join(marks), r["label"], dist, now_txt, age_txt,
                                     r.get("kind") or r.get("error", ""), r["source_key"]])
            best_txt = f"<b>★ Best fit for your location: {html.escape(best['label'])}.</b> " if best else ""
            mode = "the best fit, chosen automatically" if chosen == "auto" else "the source you chose"
            radius = cfg_float(cfg, "source", "max_distance_miles", 15)
            self.src_info.set_markup(f"{best_txt}{html.escape(reason)}\n"
                                     f"<small>✓ = used by the panel now ({html.escape(mode)}). "
                                     f"Showing stations within {radius:g} miles.</small>")

        def on_use_selected(self, *_):
            model, it = self.src_view.get_selection().get_selected()
            if it is None:
                self.src_info.set_text("Click a source in the list first, then Use selected.")
                return
            self.set_source(model[it][6])

        def on_use_auto(self, *_):
            self.set_source("auto")

        def set_source(self, key):
            save_config({"source": {"current_source": key}})
            self.load(force=True)
            self.on_check_sources()

        def on_settings(self, *_):
            open_settings(self)
            self.load(force=True)

        def load(self, force=False):
            self.status.set_text("Loading…")
            while Gtk.events_pending():
                Gtk.main_iteration()
            cfg = load_config()
            data, err = get_weather(cfg, force=force)
            if not data:
                self.header.set_markup(f"<big>No weather data</big>\n{html.escape(err or '')}")
                self.status.set_text("")
                return
            self.show_data(cfg, data, err)

        def show_data(self, cfg, data, err):
            u = units(cfg)
            cur = data["current"]
            state = temp_state(cfg, data)
            color = {"cold": cfg.get("display", "cold_color", fallback=""),
                     "hot": cfg.get("display", "hot_color", fallback="")}.get(state, "").strip()
            temp = html.escape(fmt_temp(cur["temp_f"], u))
            if color:
                temp = f"<span foreground='{html.escape(color)}'>{temp}</span>"
            low, high = today_low_high(data)
            extra = [f"Feels like {fmt_temp(cur['feels_f'], u)}"]
            if cur.get("wind_mph") is not None:
                extra.append(f"Wind {round(cur['wind_mph'])} mph")
            if cur.get("rh") is not None:
                extra.append(f"Humidity {round(cur['rh'])}%")
            self.set_title(f"Weather: {data['location']}")
            self.header.set_markup(
                f"<b>{html.escape(data['location'])}</b>\n"
                f"<span size='xx-large' weight='bold'>{temp}</span>   "
                f"<span size='large'>{html.escape(cur.get('text') or '')}</span>\n"
                f"{html.escape('   '.join(extra))}\n"
                f"Today: high {html.escape(fmt_temp(high, u))}, low {html.escape(fmt_temp(low, u))}\n"
                f"<small>Now from: {html.escape(source_summary(cur))}</small>")

            for child in self.alert_box.get_children():
                self.alert_box.remove(child)
            for a in data.get("alerts", []):
                exp = Gtk.Expander()
                lbl = Gtk.Label(xalign=0)
                lbl.set_markup(f"<span foreground='#E0301E' weight='bold'>⚠ {html.escape(a['headline'])}</span>")
                lbl.set_line_wrap(True)
                exp.set_label_widget(lbl)
                body = Gtk.Label(label=(a["description"] + ("\n\n" + a["instruction"] if a["instruction"] else "")).strip(),
                                 xalign=0, selectable=True)
                body.set_line_wrap(True)
                body.set_max_width_chars(90)
                exp.add(body)
                self.alert_box.pack_start(exp, False, False, 0)
            self.alert_box.show_all()

            self.hourly.clear()
            cold_c = cfg.get("display", "cold_color", fallback="").strip() or None
            hot_c = cfg.get("display", "hot_color", fallback="").strip() or None
            lo_t = cfg_float(cfg, "display", "low_threshold", 40)
            hi_t = cfg_float(cfg, "display", "high_threshold", 85)
            now = dt.datetime.now(dt.timezone.utc)
            last_day = None
            for h in data.get("hourly", [])[:48]:
                start = parse_time(h["start"])
                if start + dt.timedelta(hours=1) <= now:
                    continue
                local = start.astimezone()
                day = local.strftime("%a")
                when = local.strftime("%a %-I %p") if day != last_day else local.strftime("%-I %p")
                last_day = day
                v = to_units(h["temp_f"], u)
                tcolor = cold_c if v < lo_t else hot_c if v > hi_t else None
                kinds = precip_types(h["short"])
                kcolor = None
                if kinds and h["pop"] >= 30:
                    kcolor = "#4FA3FF" if any(k in ("Snow", "Sleet", "Freezing rain") for k in kinds) else "#2E8B57"
                self.hourly.append([when, fmt_temp(h["temp_f"], u), f"{round(h['pop'])}%",
                                    " / ".join(kinds) if kinds else "", h["short"], h["wind"],
                                    tcolor, kcolor])

            for child in self.daily_box.get_children():
                self.daily_box.remove(child)
            for p in data.get("daily", []):
                lbl = Gtk.Label(xalign=0, selectable=True)
                lbl.set_line_wrap(True)
                lbl.set_max_width_chars(95)
                kinds = precip_types(p["short"])
                kind_txt = f"  ({' / '.join(kinds)}, {round(p['pop'])}%)" if kinds else ""
                hl = "High" if p["is_day"] else "Low"
                lbl.set_markup(f"<b>{html.escape(p['name'])}</b>: {hl} {html.escape(fmt_temp(p['temp_f'], u))}, "
                               f"{html.escape(p['short'])}{html.escape(kind_txt)}\n"
                               f"<small>{html.escape(p['detail'])}</small>")
                self.daily_box.pack_start(lbl, False, False, 0)
            self.daily_box.show_all()

            fetched = dt.datetime.fromtimestamp(data["fetched"]).strftime("%-I:%M %p")
            msg = f"Updated {fetched}. Data: National Weather Service."
            if err:
                msg = f"Offline, showing data from {fetched}."
            self.status.set_text(msg)

    def open_settings(parent):
        dlg = SettingsDialog(parent)
        while True:
            resp = dlg.run()
            if resp != Gtk.ResponseType.OK:
                break
            problem = dlg.save()
            if not problem:
                break
            m = Gtk.MessageDialog(transient_for=dlg, modal=True, message_type=Gtk.MessageType.WARNING,
                                  buttons=Gtk.ButtonsType.OK, text=problem)
            m.run()
            m.destroy()
        updated = dlg.updated
        dlg.destroy()
        apply_text_scale()
        if updated:
            # Start the new version of the window in place of this one.
            os.execv(sys.executable, [sys.executable, SCRIPT_PATH, "popup"])

    if mode == "settings":
        open_settings(None)
        return 0

    app = Gtk.Application(application_id="io.github.weatherpanel.Popup")

    def on_activate(application):
        wins = application.get_windows()
        if wins:
            wins[0].present()
            return
        win = ForecastWindow(application)
        cfg = load_config()
        if not (cfg.get("location", "zip", fallback="").strip() or cfg.get("location", "city", fallback="").strip()
                or cfg.get("location", "latitude", fallback="").strip()):
            open_settings(win)
        GLib.idle_add(lambda: win.load() and False)

    app.connect("activate", on_activate)
    return app.run([sys.argv[0]])


# --------------------------------------------------------------------------

def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def update_app(cfg):
    """Download the newest version and replace this file. Returns (updated, message)."""
    url = cfg.get("advanced", "update_url", fallback="").strip() or UPDATE_URL
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"weather-panel-linux/{VERSION}",
                                                   "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=30) as r:
            code = r.read().decode("utf-8")
    except (urllib.error.URLError, OSError, UnicodeDecodeError) as e:
        return False, f"Could not reach the update site: {e}"
    m = re.search(r'^VERSION = "([^"]+)"', code, re.M)
    if not m or 'APP_NAME = "Weather Panel"' not in code:
        return False, "The downloaded file isn't Weather Panel. Nothing was changed."
    try:
        compile(code, "weather_panel.py", "exec")
    except SyntaxError as e:
        return False, f"The downloaded file is damaged ({e}). Nothing was changed."
    new = m.group(1)
    if version_tuple(new) <= version_tuple(VERSION):
        return False, f"You have the newest version ({VERSION})."
    try:
        shutil.copy2(SCRIPT_PATH, SCRIPT_PATH + ".bak")
        tmp = SCRIPT_PATH + ".new"
        with open(tmp, "w") as f:
            f.write(code)
        os.chmod(tmp, 0o755)
        os.replace(tmp, SCRIPT_PATH)
    except OSError as e:
        return False, f"Could not save the update: {e}"
    return True, (f"Updated from version {VERSION} to {new}. "
                  f"The old version is saved as {os.path.basename(SCRIPT_PATH)}.bak.")


def terminal_sources():
    cfg = load_config()
    rows, best, reason = compare_sources(cfg)
    u = units(cfg)
    print(f"{'':2}{'Source':<44}{'Distance':>10}{'Now':>7}  Reading")
    for r in rows:
        mark = "★" if r is best else ""
        dist = "your spot" if r["miles"] == 0 else f"{r['miles']:.1f} mi"
        now = fmt_temp(r["temp_f"], u) if r.get("temp_f") is not None else "--"
        age = f"{round(r['age'])} min ago" if r.get("temp_f") is not None else r.get("error", "")[:40]
        print(f"{mark:<2}{r['label'][:43]:<44}{dist:>10}{now:>7}  {age}")
    print()
    print(f"Best fit: {best['label'] if best else 'none'}. {reason}")
    print(f"Panel setting: current_source = {cfg.get('source', 'current_source', fallback='auto')}")
    return 0


def terminal_setup():
    cfg = load_config()
    print("Set your location. Press Enter to keep the value in [brackets].")
    vals = {}
    for key, label in (("zip", "ZIP code"), ("city", "City"), ("state", "State (2 letters)")):
        cur = cfg.get("location", key, fallback="").strip()
        v = input(f"  {label} [{cur}]: ").strip() or cur
        vals[key] = v.upper() if key == "state" else v
    if not vals["zip"] and not vals["city"]:
        print("You need a ZIP code or a city. Run setup again.")
        return 1
    save_config({"location": vals})
    print(f"Saved to {CONFIG_FILE}")
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "panel"
    if cmd == "panel":
        panel()
        return 0
    if cmd in ("popup", "settings"):
        return run_gtk(cmd)
    if cmd == "tray":
        return run_tray()
    if cmd == "use" and argv[2:] in (["tray"], ["panel"]):
        problem = use_display(argv[2])
        print(problem or ("Using the system tray icon. It also starts when you log in." if argv[2] == "tray"
                          else "Using the XFCE panel item (Generic Monitor). The tray icon is off."))
        return 1 if problem else 0
    if cmd == "update":
        updated, msg = update_app(load_config())
        print(msg)
        return 0
    if cmd == "--version":
        print(VERSION)
        return 0
    if cmd == "sources":
        return terminal_sources()
    if cmd == "setup":
        return terminal_setup()
    if cmd == "test":
        return terminal_test()
    if cmd == "notify-test":
        ok = notify("Snow expected around 3 PM", "Chance Light Snow, 60% chance. Temperature 31°F.", "normal", "weather-snow")
        print("Sent." if ok else "notify-send is missing. Run: sudo apt install libnotify-bin")
        return 0 if ok else 1
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

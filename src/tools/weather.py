"""Weather tool using Open-Meteo API (no API key required)."""

from typing import Any, Dict

import httpx

from .base import BaseTool, ToolResult
from ..utils.logger import get_logger

logger = get_logger(__name__)

# WMO Weather interpretation codes
# https://open-meteo.com/en/docs
WMO_CODES: Dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow fall",
    73: "Moderate snow fall",
    75: "Heavy snow fall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


class WeatherTool(BaseTool):
    """Get current weather for a location using Open-Meteo (free, no API key)."""

    @property
    def name(self) -> str:
        return "get_weather"

    @property
    def description(self) -> str:
        return (
            "Get current weather conditions for a given location. "
            "Returns temperature, humidity, wind speed, and conditions."
        )

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "City name or location to get weather for (e.g. 'Berlin', 'New York', 'Tokyo')",
                }
            },
            "required": ["location"],
        }

    async def execute(self, **kwargs) -> ToolResult:
        location = kwargs.get("location", "")
        if not location:
            return ToolResult(content="Location is required", is_error=True)

        async with httpx.AsyncClient(timeout=10.0) as client:
            # Step 1: Geocode the location
            geo_resp = await client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": location, "count": 1, "language": "en"},
            )
            geo_resp.raise_for_status()
            geo_data = geo_resp.json()

            results = geo_data.get("results")
            if not results:
                return ToolResult(
                    content=f"Could not find location: {location}", is_error=True
                )

            place = results[0]
            lat = place["latitude"]
            lon = place["longitude"]
            place_name = place.get("name", location)
            country = place.get("country", "")

            # Step 2: Get current weather
            weather_resp = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                    "timezone": "auto",
                },
            )
            weather_resp.raise_for_status()
            weather_data = weather_resp.json()

            current = weather_data.get("current", {})
            timezone = weather_data.get("timezone", "UTC")

            weather_code = current.get("weather_code", 0)
            condition = WMO_CODES.get(weather_code, "Unknown")
            temp = current.get("temperature_2m", "N/A")
            feels_like = current.get("apparent_temperature", "N/A")
            humidity = current.get("relative_humidity_2m", "N/A")
            wind = current.get("wind_speed_10m", "N/A")

            result = (
                f"Weather in {place_name}, {country}:\n"
                f"Condition: {condition}\n"
                f"Temperature: {temp}°C\n"
                f"Feels like: {feels_like}°C\n"
                f"Humidity: {humidity}%\n"
                f"Wind speed: {wind} km/h\n"
                f"Timezone: {timezone}"
            )

            return ToolResult(content=result)

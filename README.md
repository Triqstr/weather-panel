# Weather Panel

A US weather app for the XFCE panel, using free National Weather Service data.

## What it does
- **Panel:** always shows the current temperature. Below 40°F it turns blue with ❄, above 85°F red with ☀ (uses the "feels like" temperature by default). ☂ or ❆ means rain or snow within 2 hours, ⚠ means an active weather warning. Hover for details.
- **Popup:** click the temperature for current conditions, today's high and low, warnings, an hourly forecast (temperature, chance, and rain / sleet / freezing rain / snow) and a 7-day forecast.
- **Notifications:** rain, sleet, freezing rain, snow or thunderstorms expected within 2 hours, and NWS watches, warnings and advisories. Each is shown once.
- **Choose your source:** the forecast comes from the National Weather Service. The "now" temperature can come from a nearby NWS weather station, an Open-Meteo estimate for your exact spot, or the NWS forecast for your exact spot. The **Sources** tab in the forecast window compares them side by side, marks the best fit for your location with ★, and lets you pick one. Only stations within 15 miles are listed (you can change that).
- **Settings:** ZIP code, city, state, °F or °C, thresholds, source, notification options, and text size (panel text from 6 to 48 pt, window text from 75% to 300%).
- **Update app:** the button in Settings downloads the newest version from this GitHub repository.

### How "best fit" is chosen
If a station within 5 miles has reported in the last 75 minutes, its real measurement wins. Otherwise the nearest station is far enough away that the Open-Meteo estimate for your exact spot usually fits better (if Open-Meteo can't be reached, the NWS forecast for your spot is used).

## Install
1. Download `weather_panel.py` and `install.sh` into the same folder (or `git clone https://github.com/Triqstr/weather-panel`).
2. Open a terminal in that folder and run: `bash install.sh`
3. Follow the last step it prints to add a Generic Monitor to your panel.

## Commands
```
python3 ~/.local/share/weather-panel/weather_panel.py popup        # forecast window
python3 ~/.local/share/weather-panel/weather_panel.py settings     # settings window
python3 ~/.local/share/weather-panel/weather_panel.py test         # weather in the terminal
python3 ~/.local/share/weather-panel/weather_panel.py sources      # compare nearby sources
python3 ~/.local/share/weather-panel/weather_panel.py update       # install the newest version
python3 ~/.local/share/weather-panel/weather_panel.py notify-test  # sample notification
```

Settings file: `~/.config/weather-panel/config.ini`. Weather is downloaded at most every 10 minutes.

## Uninstall
Remove the Generic Monitor from the panel, then:
```
rm -r ~/.local/share/weather-panel ~/.config/weather-panel ~/.cache/weather-panel
```

## Project status

Weather Panel is in **alpha**. I use it every day, but nobody else has tried it yet. The version number is already above 1.0, but that does not mean the app is stable.

**Don't rely on it alone for severe weather.** It checks every 10 minutes at most, and only while your computer is on and online. Keep another way to get warnings, such as your phone's emergency alerts or a weather radio.

Goals before calling it stable:

- Other people have used it in different parts of the US without serious problems.
- Automated tests check the forecast and warnings before each release.

**Back up your settings:** copy `~/.config/weather-panel/config.ini`.

**Report bugs:** open an issue at https://github.com/Triqstr/weather-panel/issues. Give the version (shown in Settings), what you expected and what you saw. Issues are public, so leave out your ZIP code if you'd rather not share it.

## Support Weather Panel

Weather Panel is free. If it is useful to you, you can support it on [Ko-fi](https://ko-fi.com/futureflow). There is also a **♥ Donate** button at the bottom of the forecast window.

## How this was made

I am not a programmer by background. The code was written with the help of an AI assistant (Claude, by Anthropic). I direct the design and test the app. Bug reports and code reviews are welcome.

# Weather Panel

A US weather app for the XFCE panel, or the system tray on other Linux desktops, using free National Weather Service data.

## What it does
- **Panel:** always shows the current temperature. Below 40°F it turns blue with ❄, above 85°F red with ☀ (uses the "feels like" temperature by default). ☂ or ❆ means rain or snow within 2 hours, ⚠ means an active weather warning. Hover for details.
- **Warmer or colder:** the details you see when you hover (or click the tray icon) say whether the next 3 days are getting warmer, getting colder or staying about the same, based on each day's high. Changes under 5°F count as about the same.
- **Tray icon:** on desktops other than XFCE, a system tray icon shows the temperature. See [Tray icon](#tray-icon).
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
3. On XFCE, follow the last step it prints to add a Generic Monitor to your panel. On other desktops, the tray icon starts by itself.

The installer needs a Debian-based system (Debian, Sparky, Ubuntu, Mint). It chooses the panel item or the tray icon from your desktop. To choose yourself, run `bash install.sh panel` or `bash install.sh tray`.

## Tray icon
- The badge is blue below your cold threshold, red above your hot one and dark gray in between. The degree sign is left out when there are three characters, such as 102 or -12.
- A strip along the bottom means something is coming: white for snow, sleet or freezing rain within 2 hours, blue for rain or thunderstorms, yellow for an active weather warning.
- Click it for a menu with the current details, **Open forecast**, **Refresh**, **Settings**, **Start when I log in** and **Quit**.
- **Tray or panel item, never both:** choose with **Show temperature in** in Settings. While the tray icon runs, the XFCE panel item stays empty and sends no notifications. It comes back within a minute after you switch back or quit the tray icon.
- It sends the same notifications as the panel item, for as long as it is running.
- Your desktop sets the size of tray icons, so the **Panel text** size does not apply. **Window text** still does.
- **GNOME** needs an extension to show tray icons: `sudo apt install gnome-shell-extension-appindicator`, log out and in, then turn it on in the Extensions app.

If you got the tray icon through **Update app**, install what it needs with `sudo apt install python3-cairo gir1.2-ayatanaappindicator3-0.1`, then choose **System tray icon** in Settings.

## Commands
```
python3 ~/.local/share/weather-panel/weather_panel.py use tray     # show the temperature in the system tray
python3 ~/.local/share/weather-panel/weather_panel.py use panel    # show it in the XFCE panel item instead
python3 ~/.local/share/weather-panel/weather_panel.py popup        # forecast window
python3 ~/.local/share/weather-panel/weather_panel.py settings     # settings window
python3 ~/.local/share/weather-panel/weather_panel.py test         # weather in the terminal
python3 ~/.local/share/weather-panel/weather_panel.py sources      # compare nearby sources
python3 ~/.local/share/weather-panel/weather_panel.py update       # install the newest version
python3 ~/.local/share/weather-panel/weather_panel.py notify-test  # sample notification
```

Settings file: `~/.config/weather-panel/config.ini`. Weather is downloaded at most every 10 minutes.

## Uninstall
Remove the Generic Monitor from the panel, or choose **Quit** in the tray icon's menu, then:
```
rm -f ~/.config/autostart/weather-panel-tray.desktop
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

## License

Weather Panel is licensed under either of these, at your choice:

- [MIT License](LICENSE-MIT)
- [Apache License, Version 2.0](LICENSE-APACHE)

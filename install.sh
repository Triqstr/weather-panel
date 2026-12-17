#!/bin/bash
# Installs Weather Panel for the current user.
# Run it from the folder that holds weather_panel.py:   bash install.sh
set -e

HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.local/share/weather-panel"

echo "== Weather Panel installer =="

# 1. Packages (only installs what is missing)
NEEDED=""
for pkg in python3 python3-gi gir1.2-gtk-3.0 libnotify-bin xfce4-genmon-plugin; do
    if ! dpkg -s "$pkg" >/dev/null 2>&1; then
        NEEDED="$NEEDED $pkg"
    fi
done
if [ -n "$NEEDED" ]; then
    echo "Installing:$NEEDED"
    echo "(You may be asked for your password.)"
    sudo apt-get update
    sudo apt-get install -y $NEEDED
else
    echo "All needed packages are already installed."
fi

# 2. Copy the app
mkdir -p "$DEST"
cp "$HERE/weather_panel.py" "$DEST/weather_panel.py"
chmod +x "$DEST/weather_panel.py"
echo "Installed to $DEST/weather_panel.py"

# 3. Location
python3 "$DEST/weather_panel.py" setup

# 4. Check that it works
echo
echo "Checking the weather..."
python3 "$DEST/weather_panel.py" test || true

cat <<EOF

== Last step: add it to your panel ==
1. Right-click your panel and choose Panel > Add New Items.
2. Add "Generic Monitor".
3. Right-click the new item and choose Properties.
4. Set Command to:
     python3 $DEST/weather_panel.py panel
5. Untick "Label" and set "Period (s)" to 60.
6. Click Close.

Click the temperature on the panel to open the forecast.
Change settings with the Settings button in that window.
EOF

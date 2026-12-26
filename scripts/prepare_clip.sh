#!/bin/sh
# Download the sample clip and convert it for the demo camera.
# Run it with: docker compose -f compose.assets.yml run --rm clip
#
# "Traffic on Slovenska street" by Sounds of Changes, CC BY 3.0,
# https://commons.wikimedia.org/wiki/File:Traffic_on_Slovenska_street.webm
# Changes: resized to 1280x720, 25 frames per second, sound removed.
set -eu

url=https://upload.wikimedia.org/wikipedia/commons/d/d5/Traffic_on_Slovenska_street.webm
sha256=ae8f684c170da8e0ac10f00b62705d51c121a80a05414008c6726491ecd63db5
folder=$1

if [ -e "$folder/street.mp4" ]; then
  echo "$folder/street.mp4 is already there. Delete it to make it again."
  exit 0
fi
mkdir -p "$folder"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

echo "Downloading $url"
# Wikimedia refuses requests without a name.
wget -q -T 60 -U "nightglass-prepare-clip/1.0" -O "$work/clip.webm" "$url"
echo "$sha256  $work/clip.webm" | sha256sum -c -

echo "Converting, this takes a minute or two"
# No B-frames and a key frame every two seconds, like a camera.
ffmpeg -v error -i "$work/clip.webm" -an -vf fps=25,scale=1280:720 \
  -c:v libx264 -preset medium -profile:v main -pix_fmt yuv420p \
  -b:v 4M -maxrate 4M -bufsize 8M -g 50 -bf 0 -movflags +faststart "$work/street.mp4"
cp "$work/street.mp4" "$folder/street.mp4.partial"
mv "$folder/street.mp4.partial" "$folder/street.mp4"

cat > "$folder/CREDITS.txt" <<'CREDITS'
street.mp4 is made from "Traffic on Slovenska street" by Sounds of Changes,
https://commons.wikimedia.org/wiki/File:Traffic_on_Slovenska_street.webm
Licence: CC BY 3.0, https://creativecommons.org/licenses/by/3.0/
Changes: resized to 1280x720, 25 frames per second, sound removed.
CREDITS
echo "Ready: $folder/street.mp4"

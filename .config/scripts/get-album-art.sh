#!/bin/bash
url=$(playerctl metadata mpris:artUrl 2>/dev/null)
if [ -z "$url" ]; then
  echo "/home/tsz/Pictures/wallpaper.jpg"
  exit 0
fi
tmp="/tmp/hyprlock-album-art.jpg"
curl -s -o "$tmp" "$url"
echo "$tmp"

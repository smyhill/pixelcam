#!/bin/sh
set -eu
cd "$(dirname "$0")"
export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-hosted_settings}"
exec python server/serve_hosted.py

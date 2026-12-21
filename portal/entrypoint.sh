#!/bin/sh
# Write the API URL into a file the page fetches at load.
#
# Baking it in at build time would mean a separate image per environment for
# a single string. nginx's own entrypoint runs everything in
# /docker-entrypoint.d before starting, so this lands before the first request.
set -e
: "${PORTAL_API_URL:=http://localhost:8600}"
cat > /usr/share/nginx/html/config.json <<JSON
{"apiUrl": "${PORTAL_API_URL}"}
JSON
echo "[portal] api url -> ${PORTAL_API_URL}"

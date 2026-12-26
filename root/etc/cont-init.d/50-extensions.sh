#!/usr/bin/with-contenv sh

echo "Cleaning Extensions from previous Guacamole versions"
for e in $(ls -1 ${GUACAMOLE_HOME}/extensions | grep guacamole | grep -v ${GUAC_VER}); do
  rm ${GUACAMOLE_HOME}/extensions/${e}
done

echo "Cleaning Extensions"
# Remove every extension bundled with the image, so ones dropped from EXTENSIONS get disabled
for f in /app/guacamole/extensions-available/*.jar; do
  rm -f "${GUACAMOLE_HOME}/extensions/$(basename "$f")"
done

# enable extensions
for i in $(echo "$EXTENSIONS" | tr "," " "); do
  cp ${GUACAMOLE_HOME}/extensions-available/guacamole-${i}-${GUAC_VER}.jar ${GUACAMOLE_HOME}/extensions
done

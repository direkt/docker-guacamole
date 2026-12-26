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

# The bundled database extension is patched (see patches/), but volumes created by
# an older image still hold the original under the same name, so refresh it
for f in /app/guacamole/extensions/*.jar; do
  cmp -s "$f" "${GUACAMOLE_HOME}/extensions/$(basename "$f")" || cp "$f" "${GUACAMOLE_HOME}/extensions/"
done

# enable extensions
for i in $(echo "$EXTENSIONS" | tr "," " "); do
  cp ${GUACAMOLE_HOME}/extensions-available/guacamole-${i}-${GUAC_VER}.jar ${GUACAMOLE_HOME}/extensions
done

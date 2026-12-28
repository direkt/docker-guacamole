ARG BASE_IMAGE=ghcr.io/direkt/guacamole:base
ARG GUAC_VER=1.6.0

# Fetch and prepare these files in parallel, while guacamole-server compiles
FROM buildpack-deps:noble-curl AS downloads
ARG GUAC_VER

RUN apt-get update \
 && apt-get install -y --no-install-recommends patch unzip zip \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /downloads

# The CDN only carries current releases, the slower archive has all of them
RUN set -eu; \
  fetch() { \
    curl -fsSL --retry 3 --connect-timeout 15 -o "$1" "https://dlcdn.apache.org/guacamole/${GUAC_VER}/binary/$1" \
    || curl -fsSL --retry 3 --connect-timeout 15 -o "$1" "https://archive.apache.org/dist/guacamole/${GUAC_VER}/binary/$1"; \
  }; \
  pids=""; \
  fetch "guacamole-${GUAC_VER}.war" & pids="$pids $!"; \
  curl -fsSL --retry 3 -o postgresql.jar "https://jdbc.postgresql.org/download/postgresql-42.2.24.jar" & pids="$pids $!"; \
  for i in auth-jdbc auth-sso vault auth-ban auth-duo auth-header auth-json auth-ldap auth-quickconnect auth-totp auth-restrict history-recording-storage; do \
    fetch "guacamole-${i}-${GUAC_VER}.tar.gz" & pids="$pids $!"; \
  done; \
  for pid in $pids; do wait "$pid"; done

RUN set -eux; \
  for f in *.tar.gz; do tar -xzf "$f" --no-same-owner; done; \
  mkdir -p /out/guacamole/lib /out/guacamole/extensions /out/guacamole/extensions-available; \
  mv postgresql.jar /out/guacamole/lib/postgresql-42.1.4.jar; \
  cp "guacamole-auth-jdbc-${GUAC_VER}/postgresql/guacamole-auth-jdbc-postgresql-${GUAC_VER}.jar" /out/guacamole/extensions/; \
  cp -R "guacamole-auth-jdbc-${GUAC_VER}/postgresql/schema" /out/guacamole/; \
  for i in cas openid saml; do \
    cp "guacamole-auth-sso-${GUAC_VER}/${i}/guacamole-auth-sso-${i}-${GUAC_VER}.jar" /out/guacamole/extensions-available/; \
  done; \
  cp "guacamole-vault-${GUAC_VER}/ksm/guacamole-vault-ksm-${GUAC_VER}.jar" /out/guacamole/extensions-available/; \
  for i in auth-ban auth-duo auth-header auth-json auth-ldap auth-quickconnect auth-totp auth-restrict history-recording-storage; do \
    cp "guacamole-${i}-${GUAC_VER}/guacamole-${i}-${GUAC_VER}.jar" /out/guacamole/extensions-available/; \
  done

# Unpack the web app now rather than on every container's first start, and store
# compressed copies of its static files, which tomcat serves as they are.
# Most scripts have the same name in every version of Guacamole. Add the build to
# their addresses, or browsers may combine a new version with old, cached scripts
RUN set -eu; \
  mkdir -p /out/ROOT; \
  unzip -q "guacamole-${GUAC_VER}.war" -d /out/ROOT; \
  index=/out/ROOT/index.html; \
  build="$(sed -n 's/.*<meta name="build" content="\([0-9]*\)".*/\1/p' "$index")"; \
  test -n "$build"; \
  sed -i -E "s/(src|href)=\"([^\"?:]+\.(js|css))\"/\1=\"\2?b=$build\"/g" "$index"; \
  grep -q "guacamole-common-js/all.min.js?b=$build" "$index"; \
  find /out/ROOT -path /out/ROOT/WEB-INF -prune -o -type f \( -name '*.js' -o -name '*.css' \) -exec gzip -9 -n -k {} +

# Patch the queries in the postgres extension. This fails the build if a patch
# no longer applies cleanly to a new Guacamole version
COPY patches /patches
RUN set -eux; \
  jar="/out/guacamole/extensions/guacamole-auth-jdbc-postgresql-${GUAC_VER}.jar"; \
  mkdir /tmp/jar; cd /tmp/jar; \
  for p in /patches/*.patch; do \
    files="$(sed -n 's|^+++ b/||p' "$p")"; \
    unzip -qo "$jar" $files; \
    patch -p1 --fuzz=0 --no-backup-if-mismatch < "$p"; \
    zip -q "$jar" $files; \
  done

# Compile guacamole-server on the base image, which has the build dependencies
FROM ${BASE_IMAGE} AS server
ARG GUAC_VER

WORKDIR /build

# Fixes from upstream that are not in a release yet, and changes that make VNC
# faster and sharper. This fails the build if a patch no longer applies cleanly
# to a new Guacamole version. HAVE_PRCTL is what configure would detect if 0001
# were able to change it without regenerating the script
COPY patches/guacamole-server /patches

RUN curl -fsSLO "https://archive.apache.org/dist/guacamole/${GUAC_VER}/source/guacamole-server-${GUAC_VER}.tar.gz" \
 && tar -xzf guacamole-server-${GUAC_VER}.tar.gz \
 && cd guacamole-server-${GUAC_VER} \
 && for p in /patches/*.patch; do echo "$p"; patch -p1 --fuzz=0 --no-backup-if-mismatch < "$p" || exit 1; done \
 && export LDFLAGS="-lrt" CPPFLAGS="-DHAVE_PRCTL=1" \
 && ./configure --enable-allow-freerdp-snapshots \
 && make -j$(getconf _NPROCESSORS_ONLN) \
 && make install DESTDIR=/out

# Collect what is needed at runtime: no headers, static libraries or debug symbols
RUN set -eux; \
  mkdir -p /out/usr/local/lib; \
  cp -a /usr/local/lib/libssh2.so* /out/usr/local/lib/; \
  cp -a /usr/local/pgsql /out/usr/local/; \
  rm -rf /out/usr/local/include /out/usr/local/pgsql/include /out/usr/local/pgsql/lib/pgxs /out/usr/local/pgsql/lib/pkgconfig; \
  find /out -name '*.a' -delete -o -name '*.la' -delete; \
  find /out -type f \( -name '*.so*' -o -path '*/bin/*' -o -path '*/sbin/*' \) -exec strip --strip-unneeded {} + 2>/dev/null || true

# The image itself starts from a clean JRE and only gets runtime dependencies.
# Must be the same Ubuntu release as Dockerfile.base
FROM tomcat:9.0.125-jre17-temurin-noble
ARG GUAC_VER

ENV GUAC_VER=${GUAC_VER} \
    GUACAMOLE_HOME=/config/guacamole \
    PGDATA=/config/postgres \
    POSTGRES_USER=guacamole \
    POSTGRES_DB=guacamole_db \
    PATH="/usr/local/pgsql/bin:$PATH" \
    # Let postgres and tomcat finish a clean shutdown, within docker's 10 seconds,
    # but don't linger once they have
    S6_SERVICES_GRACETIME=6000 \
    S6_KILL_GRACETIME=500

# Add user for postgres
RUN useradd postgres

# Apply the s6-overlay
RUN set -eu; \
  curl -fsSL -o /tmp/s6-installer "https://github.com/just-containers/s6-overlay/releases/download/v2.2.0.3/s6-overlay-amd64-installer"; \
  chmod +x /tmp/s6-installer; \
  /tmp/s6-installer /; \
  rm /tmp/s6-installer

# Runtime counterparts of the -dev packages in Dockerfile.base. ghostscript is
# used for printing over RDP, the fonts for SSH and telnet terminals
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
    fonts-dejavu-core fonts-dejavu-mono fonts-droid-fallback fonts-noto-mono \
    ghostscript \
    libavcodec60 libavformat60 libavutil58 libcairo2 libfreerdp-client2-2t64 \
    libfreerdp2-2t64 libjpeg-turbo8 libpango-1.0-0 libpangocairo-1.0-0 \
    libpng16-16t64 libpulse0 libreadline8t64 libssl3t64 libswscale7 \
    libtelnet2 libuuid1 libvncclient1 libwebp7 libwebsockets19t64 \
    libwinpr2-2t64 zlib1g \
 && rm -rf /var/lib/apt/lists/*

# Tune tomcat:
# - don't scan every jar for JSP tag libraries, there are none
# - compress responses, and use the compressed copies of static files
# - have browsers check whether scripts and styles have changed before using a
#   cached copy. This includes 304 responses, for copies cached without this rule
RUN set -eu; \
  rm -rf "$CATALINA_HOME"/webapps.dist "$CATALINA_HOME"/webapps/*; \
  cd "$CATALINA_HOME/conf"; \
  sed -i 's/^\(tomcat\.util\.scan\.StandardJarScanFilter\.jarsToSkip=\).*/\1*.jar,\\/' catalina.properties; \
  sed -i 's/<Connector port="8080" protocol="HTTP\/1.1"/& compression="on"/' server.xml; \
  sed -i 's/<servlet-class>org\.apache\.catalina\.servlets\.DefaultServlet<\/servlet-class>/&<init-param><param-name>precompressed<\/param-name><param-value>true<\/param-value><\/init-param>/' web.xml; \
  sed -i 's|^</web-app>|<filter><filter-name>revalidate</filter-name><filter-class>org.apache.catalina.filters.ExpiresFilter</filter-class><async-supported>true</async-supported><init-param><param-name>ExpiresDefault</param-name><param-value>access plus 0 seconds</param-value></init-param><init-param><param-name>ExpiresExcludedResponseStatusCodes</param-name><param-value></param-value></init-param></filter><filter-mapping><filter-name>revalidate</filter-name><url-pattern>*.js</url-pattern><url-pattern>*.css</url-pattern><url-pattern>*.json</url-pattern></filter-mapping>\n&|' web.xml; \
  grep -q 'jarsToSkip=\*\.jar' catalina.properties; \
  grep -q 'compression="on"' server.xml; \
  grep -q 'precompressed' web.xml; \
  grep -q 'ExpiresFilter' web.xml

COPY --from=server /out/ /
RUN ldconfig

# Install guacamole-client, the postgres auth adapter and the optional extensions
COPY --from=downloads /out/ROOT ${CATALINA_HOME}/webapps/ROOT
COPY --from=downloads /out/guacamole/ /app/guacamole/

# Fail the build, rather than at runtime, if a runtime library is missing
RUN set -eu; \
  missing="$(find /usr/local/sbin/guacd /usr/local/lib /usr/local/pgsql /usr/lib/*/freerdp2 -type f \
    \( -name '*.so*' -o -path '*bin/*' \) -exec ldd {} + 2>/dev/null | grep 'not found' || true)"; \
  if [ -n "$missing" ]; then echo "$missing" >&2; exit 1; fi

WORKDIR /config

COPY root /

EXPOSE 8080

ENTRYPOINT [ "/init" ]

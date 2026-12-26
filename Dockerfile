ARG BASE_IMAGE=ghcr.io/direkt/guacamole:base

# These files are the same on every platform, so fetch them natively (without
# emulation), in parallel, while guacamole-server compiles
FROM --platform=$BUILDPLATFORM buildpack-deps:noble-curl AS downloads

# Keep in sync with GUAC_VER in Dockerfile.base
ARG GUAC_VER=1.6.0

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
  mv "guacamole-${GUAC_VER}.war" /out/ROOT.war; \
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

FROM ${BASE_IMAGE}

WORKDIR ${GUACAMOLE_HOME}

# Link FreeRDP to where guac expects it to be
RUN ln -s /usr/local/lib/freerdp /usr/lib/x86_64-linux-gnu/freerdp || exit 0

# Install guacamole-server

RUN curl -SLO "https://archive.apache.org/dist/guacamole/${GUAC_VER}/source/guacamole-server-${GUAC_VER}.tar.gz" \
 && tar -xzf guacamole-server-${GUAC_VER}.tar.gz \
 && cd guacamole-server-${GUAC_VER} \
 && export LDFLAGS="-lrt" \
 && ./configure --enable-allow-freerdp-snapshots \
 && make -j$(getconf _NPROCESSORS_ONLN) \
 && make install \
 && cd .. \
 && rm -rf guacamole-server-${GUAC_VER}.tar.gz guacamole-server-${GUAC_VER} \
 && ldconfig

# Install guacamole-client, the postgres auth adapter and the optional extensions
RUN rm -rf ${CATALINA_HOME}/webapps/ROOT
COPY --from=downloads /out/ROOT.war ${CATALINA_HOME}/webapps/ROOT.war
COPY --from=downloads /out/guacamole/ ${GUACAMOLE_HOME}/

# The downloads stage can't see the base image's GUAC_VER, so check they match
RUN test -e ${GUACAMOLE_HOME}/extensions/guacamole-auth-jdbc-postgresql-${GUAC_VER}.jar

ENV PATH="/usr/local/pgsql/bin:$PATH"
ENV GUACAMOLE_HOME=/config/guacamole

WORKDIR /config

COPY root /

EXPOSE 8080

ENTRYPOINT [ "/init" ]


# Docker Guacamole

This is a fork of [jwetzell/docker-guacamole](https://github.com/jwetzell/docker-guacamole), which continues [oznu/docker-guacamole](https://github.com/oznu/docker-guacamole).

A Docker Container for [Apache Guacamole](https://guacamole.apache.org/), a client-less remote desktop gateway. It supports standard protocols like VNC, RDP, and SSH over HTML5.

This image is built for 64-bit x86 (`linux/amd64`) only.

[![IMAGE ALT TEXT](http://img.youtube.com/vi/esgaHNRxdhY/0.jpg)](http://www.youtube.com/watch?v=esgaHNRxdhY "Video Title")

This container runs the guacamole web client, the guacd server and a postgres database.

## Usage

Copy [docker-compose.yaml](docker-compose.yaml) to a folder of its own, such as `/opt/guacamole`:

```yml
services:
    guacamole:
        image: 'ghcr.io/direkt/guacamole:latest'
        volumes:
            - './config:/config'
        ports:
            - '8080:8080'
        restart: always
```

Then, from that folder, start it. The same command updates it to the latest image:

```shell
docker compose up -d --pull always
```

## Parameters

The parameters are split into two halves, separated by a colon, the left hand side representing the host and the right the container side.

* `ports: 8080:8080` - Binds the service to port 8080 on the Docker host, **required**
* `volumes: ./config:/config` - The config and database location, **required**
* `environment: EXTENSIONS` - See below for details.

## Enabling Extensions

Extensions can be enabled using the `EXTENSIONS` environment variable. Multiple extensions can be enabled using a comma separated list without spaces.

For example:

```yml
        environment:
            EXTENSIONS: 'auth-ldap,auth-duo'
```

Currently the available extensions are:

* auth-ban - [Blocking brute-force attacks](https://guacamole.apache.org/doc/gug/auth-ban.html)
* auth-duo - [Duo two-factor authentication](https://guacamole.apache.org/doc/gug/duo-auth.html)
* auth-header - [HTTP header authentication](https://guacamole.apache.org/doc/gug/header-auth.html)
* auth-json - [Encrypted JSON Authentication](https://guacamole.apache.org/doc/gug/json-auth.html)
* auth-ldap - [LDAP Authentication](https://guacamole.apache.org/doc/gug/ldap-auth.html)
* auth-quickconnect - [Ad-hoc connections extension](https://guacamole.apache.org/doc/gug/adhoc-connections.html)
* auth-sso-cas - [CAS Authentication](https://guacamole.apache.org/doc/gug/cas-auth.html)
* auth-sso-openid - [OpenID Authentication](https://guacamole.apache.org/doc/gug/openid-auth.html)
* auth-sso-saml - [SAML Authentication](https://guacamole.apache.org/doc/gug/saml-auth.html)
* auth-restrict - [Login / Connection restrictions](https://guacamole.apache.org/doc/gug/auth-restrict.html)
* auth-totp - [TOTP two-factor authentication](https://guacamole.apache.org/doc/gug/totp-auth.html)
* history-recording-storage - [Session Recording Playback](https://guacamole.apache.org/doc/gug/recording-playback.html#)
* vault-ksm - [Retrieving secrets from a vault](https://guacamole.apache.org/doc/gug/vault.html)

You should only enable the extensions you require, if an extensions is not configured correctly in the `guacamole.properties` file it may prevent the system from loading. See the [official documentation](https://guacamole.apache.org/doc/gug/) for more details.

## Performance

This image differs from a stock Guacamole install in a few ways:

* The PostgreSQL extension carries a [small patch](patches) so that listing connections and users no longer reads the entire connection and login history. On volumes created by an older image, the extension in `/config/guacamole/extensions` is replaced with the patched one at startup.
* Searching the connection history no longer reads all of it when there are few or no matches. With a million records, such a search drops from 0.5-1.1 seconds to about 15 ms. Searching the login history, which fails with an error in Guacamole 1.6.0, works.
* An index is added to the login history, so that showing the logins of one user does not read those of all others. On existing volumes it is created at the first start, which takes about a second per 500,000 logins.
* guacd carries [patches](patches/guacamole-server) for its display code and VNC support. `0001` to `0013` are fixes from upstream that are not in a release yet, the rest are specific to this image:
  * Frames are sent as soon as the VNC server has finished them, rather than after a fixed 10 ms wait.
  * If the VNC server runs on the same machine as the container, updates are requested uncompressed. Compressing them would otherwise limit how many frames per second the VNC server can produce. This is decided by the round trip time, and guacd logs its choice. Set the `encodings` parameter of the connection to override it, for example to `zrle copyrect`.
  * Parts of the screen that were sent with lossy compression while moving are replaced with exact copies once they are still for 0.4 seconds.
* Tomcat compresses responses. If a reverse proxy in front of the container already does so, nothing changes for the browser.
* Browsers check for new versions of the scripts of the web interface. Stock Guacamole leaves this up to the browser, which may keep using old scripts after an update. Sessions then stop responding, and resizing the window opens many new ones.
* The image contains runtime libraries only. Compilers and headers are in the separate `base` image, which is only used to build this one.

## Tests

```shell
tests/run.sh
```

This builds the image and tests it, which needs Docker and Python 3 with `venv`. It covers the contents of the image, starting, stopping and upgrading, extensions, the REST API, and sessions on real SSH, telnet, RDP and VNC servers. The [patches](patches) are tested by comparing what the browser would show to the screen of a scripted VNC server, pixel by pixel.

Arguments are passed on to pytest, for example `-k vnc` or `-m 'not upgrade'` to avoid downloading an older image. Set `GUAC_IMAGE` to test an existing image. A new `latest` image is only published if all tests pass.

## Default User

The default username is `guacadmin` with password `guacadmin`.

## Windows-based Docker Hosts

Mapped volumes behave differently when running Docker for Windows and you may encounter some issues with PostgreSQL file system permissions. To avoid these issues, and still retain your config between container upgrades and recreation, you can use the local volume driver, as shown in the `docker-compose.yml` example below. When using this setup be careful to gracefully stop the container or data may be lost.

```yml
services:
  guacamole:
    image: ghcr.io/direkt/guacamole:latest
    container_name: guacamole
    volumes:
      - postgres:/config
    ports:
      - 8080:8080
volumes:
  postgres:
    driver: local
```

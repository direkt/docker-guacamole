# Servers for the tests to connect to through Guacamole
FROM ubuntu:noble

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    dbus-x11 openssh-server python3 socat tigervnc-standalone-server tigervnc-tools \
    x11-xserver-utils xauth xrdp xterm \
 && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash tester \
 && echo 'tester:correct horse' | chpasswd \
 && mkdir -p /run/sshd \
 && echo secret | tigervncpasswd -f > /etc/vncpasswd \
 # Log straight in to a session on TigerVNC, rather than showing a session menu
 && sed -i 's/^autorun=.*/autorun=Xvnc/' /etc/xrdp/xrdp.ini \
 && grep -q '^autorun=Xvnc' /etc/xrdp/xrdp.ini

COPY desktop.sh /etc/xrdp/startwm.sh
COPY desktop.sh start.sh /
COPY fake_vnc.py /
RUN chmod 755 /desktop.sh /start.sh /etc/xrdp/startwm.sh

CMD ["/start.sh"]

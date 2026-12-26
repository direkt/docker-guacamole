#!/bin/sh
set -e

/usr/sbin/sshd
xrdp-sesman
xrdp

Xtigervnc :1 -geometry 1024x768 -depth 24 -rfbport 5901 -PasswordFile /etc/vncpasswd \
  -localhost=0 -AlwaysShared &
until [ -e /tmp/.X11-unix/X1 ]; do sleep 0.1; done
DISPLAY=:1 /desktop.sh &

# A shell without a login is enough for the telnet support of guacd
exec socat TCP-LISTEN:23,fork,reuseaddr EXEC:'/bin/bash -i',pty,stderr,setsid,sigint,sane

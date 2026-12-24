# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The programs x11_managers.py measures, and what the paste itself needs. Its top says how to build and run.
# Debian 13 (trixie) with the program's own Python beside Debian's, which runs the GTK window.

# What Debian 13 does not have: older packages of Debian (its clipit is only a notice by now), and three programs
# from their own projects.
FROM debian:trixie-slim AS others
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates curl build-essential \
      pkg-config libx11-dev libxfixes-dev
RUN set -e; mkdir -p /out/bin; debian=https://deb.debian.org/debian/pool/main; projects=https://github.com; \
    get() { curl -sfLo "$1" "$2"; echo "$3  $1" | sha256sum -c; }; \
    get /p.deb $debian/p/parcellite/parcellite_1.2.1-4_amd64.deb \
        c0a8c623b6094669fbf65239c3fda951b76c5120cfdc4533069aa5f5f67bd277; \
    get /c.deb $debian/c/clipit/clipit_1.4.4+git20190202-2_amd64.deb \
        824fb50802094a60dea37e509baa281eaead350625041ce2461864f14c4fbfac; \
    get /t.deb $projects/xrelkd/clipcat/releases/download/v0.30.1/clipcat_0.30.1_amd64.deb \
        a9781adca0aba8f1da5376eda628f10c5abc99f7396ab1ac8a5c697470b68022; \
    : 'not greenclip 4.3: its binary ends with a segmentation fault here, before it has read anything'; \
    get /out/bin/greenclip $projects/erebe/greenclip/releases/download/v4.2/greenclip \
        80b189fc9ce2e0a56e33be642875f5c3fb53647465f8024a541621307a6a290f; \
    get /l1.deb $debian/liba/libayatana-appindicator/libayatana-appindicator1_0.5.92-1_amd64.deb \
        3bd07f9ed1b6b3c02d38227787ca9c882d37861ae91c67ecfe8a478d3661c544; \
    get /l2.deb $debian/liba/libayatana-indicator/libayatana-indicator7_0.9.3-1_amd64.deb \
        05168e54d27efdadf480d9f38169235cb78e808310fa4e34e6c64da954dd0cef; \
    get /l3.deb "$debian/libd/libdbusmenu/libdbusmenu-gtk4_18.10.20180917~bzr492+repack1-3_amd64.deb" \
        32a1f4441e587126a64ae73c03c6c0122d94d6cf80b53b4b42649ae731a6fc3f; \
    for each in p c t l1 l2 l3; do dpkg-deb -x /$each.deb /x; done; \
    cp /x/usr/bin/parcellite /x/usr/bin/clipit.real /x/usr/bin/clipcat* /out/bin/; chmod +x /out/bin/*; \
    mkdir /out/lib; cp -P /x/usr/lib/x86_64-linux-gnu/*.so.* /out/lib/
RUN set -e; git init -q /clipmenu; cd /clipmenu; \
    git fetch -q --depth 1 https://github.com/cdown/clipmenu 0216a931f3233588835408678505d44a6b12716a; \
    git checkout -q FETCH_HEAD; make; cp src/clipmenud src/clipserve src/clipctl src/clipdel /out/bin/

FROM python:3.14-slim-trixie
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xauth openbox dbus dbus-x11 procps x11-utils x11-xserver-utils xclip xsel xdotool ca-certificates curl \
      python3-gi gir1.2-gtk-3.0 libegl1 libopengl0 libxkbcommon0 libdbus-1-3 \
      xfce4-clipman xfce4-clipman-plugin xfce4-panel xfce4-settings clipit copyq diodon gpaste-2 qlipper \
      autocutsel kdeconnect mate-settings-daemon cinnamon-settings-daemon keepassxc spice-vdagent \
      freerdp3-x11 remmina remmina-plugin-rdp remmina-plugin-vnc xrdp xorgxrdp \
      tigervnc-viewer tigervnc-standalone-server x11vnc xtightvncviewer \
      at-spi2-core gnome-keyring adwaita-icon-theme \
 && rm -rf /var/lib/apt/lists/* /usr/share/doc /usr/share/locale
# (pynput without its evdev, which needs a compiler and serves only the console)
RUN pip install --no-cache-dir PySide6-Essentials==6.12.1 pyperclip==1.11.0 python-xlib==0.33 pydantic==2.13.4 \
      PyYAML==6.0.3 && pip install --no-cache-dir --no-deps pynput==1.8.2
RUN apt-get update && apt-get install -y --no-install-recommends plasma-workspace plasma-desktop kwin-x11 fcitx5 \
      virt-viewer krdc krfb gnome-connections libgtk2.0-0t64 xterm stalonetray \
 && rm -rf /var/lib/apt/lists/* /usr/share/doc /usr/share/locale
COPY --from=others /out/bin /opt/probe/bin
COPY --from=others /out/lib /usr/local/lib
RUN ldconfig
# No root at run time: xrdp and its helpers run as the caller, without xrdp-sesman's login.
RUN mkdir -p /run/xrdp/sockdir /tmp/.X11-unix && chmod 1777 /run/xrdp /run/xrdp/sockdir /tmp/.X11-unix /var/log \
 && chmod a+r /etc/xrdp/rsakeys.ini /etc/xrdp/key.pem /etc/ssl/private/ssl-cert-snakeoil.key; chmod a+x /etc/ssl/private; \
    dbus-uuidgen > /etc/machine-id; true
ARG RUN_UID=1000
RUN useradd --uid $RUN_UID --create-home probe
USER probe
WORKDIR /home/probe
ENTRYPOINT ["python", "-B", "/probe/x11_managers.py"]

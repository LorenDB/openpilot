#!/usr/bin/env bash
set -e

SUDO=""

# Use sudo if not root
if [[ ! $(id -u) -eq 0 ]]; then
  if [[ -z $(which sudo) ]]; then
    echo "Please install sudo or run as root"
    exit 1
  fi
  SUDO="sudo"
fi

# Check if stdin is open
if [ -t 0 ]; then
  INTERACTIVE=1
fi

# Install packages for openSUSE Tumbleweed
function install_opensuse_requirements() {
  $SUDO zypper refresh

  # normal stuff, mostly for the bare docker image
  $SUDO zypper install \
    ca-certificates \
    clang \
    gcc \
    gcc-c++ \
    make \
    curl \
    libopenssl-devel \
    libcurl-devel \
    glibc-locale \
    git \
    git-lfs \
    xvfb-run \
    xorg-x11-server-Xvfb

  # Development libraries and tools
  $SUDO zypper install \
    cross-arm-none-gcc14 \
    cross-arm-none-newlib-devel \
    capnproto \
    libcapnp-devel \
    ffmpeg \
    ffmpeg-7-libavformat-devel \
    ffmpeg-7-libavcodec-devel \
    ffmpeg-7-libavdevice-devel \
    ffmpeg-7-libavutil-devel \
    ffmpeg-7-libavfilter-devel \
    libbz2-devel \
    eigen3-devel \
    libffi-devel \
    Mesa-libGLESv2-devel \
    libglfw-devel \
    glib2-devel \
    libjpeg8-devel \
    ncurses-devel \
    libusb-1_0-devel \
    zeromq-devel \
    libzstd-devel \
    sqlite3-devel \
    opencl-headers \
    ocl-icd-devel \
    portaudio-devel \
    libqt5-linguist-devel \
    libqt5-qtsvg-devel \
    libqt5-qtserialbus-devel \
    libqt5-qtx11extras-devel \
    libQt5OpenGL-devel \
    libqt5-qtbase-devel \
    gettext-tools
}

# Detect OS using /etc/os-release file
if [ -f "/etc/os-release" ]; then
  source /etc/os-release
  case "$ID" in
    "opensuse-tumbleweed")
      install_opensuse_requirements
      ;;
    *)
      echo "$ID $VERSION_ID is unsupported. This setup script is written for openSUSE Tumbleweed."
      read -p "Would you like to attempt installation anyway? " -n 1 -r
      echo ""
      if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 1
      fi
      install_opensuse_requirements
  esac

  if [[ -d "/etc/udev/rules.d/" ]]; then
    # Setup jungle udev rules
    $SUDO tee /etc/udev/rules.d/12-panda_jungle.rules > /dev/null <<EOF
SUBSYSTEM=="usb", ATTRS{idVendor}=="3801", ATTRS{idProduct}=="ddcf", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="3801", ATTRS{idProduct}=="ddef", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="bbaa", ATTRS{idProduct}=="ddcf", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="bbaa", ATTRS{idProduct}=="ddef", MODE="0666"

EOF

    # Setup panda udev rules
    $SUDO tee /etc/udev/rules.d/11-panda.rules > /dev/null <<EOF
SUBSYSTEM=="usb", ATTRS{idVendor}=="0483", ATTRS{idProduct}=="df11", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="3801", ATTRS{idProduct}=="ddcc", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="3801", ATTRS{idProduct}=="ddee", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="bbaa", ATTRS{idProduct}=="ddcc", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="bbaa", ATTRS{idProduct}=="ddee", MODE="0666"
EOF

    # Setup adb udev rules
    $SUDO tee /etc/udev/rules.d/50-comma-adb.rules > /dev/null <<EOF
SUBSYSTEM=="usb", ATTR{idVendor}=="04d8", ATTR{idProduct}=="1234", ENV{adb_user}="yes"
EOF

    $SUDO udevadm control --reload-rules && $SUDO udevadm trigger || true
  fi

else
  echo "No /etc/os-release in the system. Make sure you're running on openSUSE Tumbleweed."
  exit 1
fi

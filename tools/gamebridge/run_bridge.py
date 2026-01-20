#!/usr/bin/env python3
"""openpilot Game Bridge - Control video games with openpilot.

This tool allows openpilot to control driving/racing video games by:
1. Capturing the game window via Wayland screen sharing
2. Feeding the video to openpilot's vision/model system
3. Translating openpilot's control outputs to virtual gamepad input

Usage:
  ./run_bridge.py [--profile PROFILE] [--list-profiles]

Examples:
  ./run_bridge.py --profile racing        # Use racing game profile
  ./run_bridge.py --profile euro_truck    # Use truck sim profile
  ./run_bridge.py --profile my_game.json  # Use custom profile
  ./run_bridge.py --dummy --dummy-output  # Test mode (no capture/gamepad)
"""
from openpilot.tools.gamebridge.lib.bridge import main

if __name__ == "__main__":
  main()

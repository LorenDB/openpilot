# openpilot Game Bridge

Control video games with openpilot! This tool captures game video, feeds it to openpilot's vision system, and translates control outputs to virtual gamepad input.

## How It Works

```
┌─────────────┐    ┌──────────────┐    ┌──────────────┐    ┌─────────────┐
│ Game Window │───▶│ PipeWire     │───▶│ openpilot    │───▶│ Virtual     │───▶ Game
│             │    │ Capture      │    │ Vision/Model │    │ Gamepad     │    Input
└─────────────┘    └──────────────┘    └──────────────┘    └─────────────┘
```

1. **Screen Capture**: Uses Wayland's xdg-desktop-portal to capture the game window
2. **Vision Processing**: Feeds frames to openpilot's VisionIPC, which modeld processes
3. **Control Generation**: openpilot's controlsd generates steering/throttle/brake commands
4. **Game Input**: Commands are sent to a virtual gamepad that the game sees as a real controller

## Requirements

### System Requirements
- Linux with Wayland display server (GNOME, KDE Plasma, Sway, etc.)
- PipeWire (usually pre-installed on modern distros)
- Python 3.11+

### Python Dependencies
```bash
# Core dependencies (in openpilot venv)
pip install dbus-python PyGObject evdev

# For GStreamer capture
sudo apt install python3-gst-1.0 gstreamer1.0-pipewire
```

### Permissions
For virtual gamepad creation:
```bash
# Option 1: Load uinput module and set permissions
sudo modprobe uinput
sudo chmod 666 /dev/uinput

# Option 2: Add user to input group (persistent)
sudo usermod -a -G input $USER
# Log out and back in
```

## Usage

### Basic Usage
```bash
# Activate openpilot environment
cd /path/to/openpilot
source .venv/bin/activate

# Run with a built-in profile
./tools/gamebridge/run_bridge.py --profile racing

# List available profiles
./tools/gamebridge/run_bridge.py --list-profiles
```

### Running openpilot Services
The game bridge replaces `camerad` but you still need other openpilot services:
```bash
# In separate terminals:
./selfdrive/manager/manager.py  # Or run specific services

# The game bridge will provide:
# - Camera frames (replaces camerad)
# - Simulated car CAN (replaces panda connection)
# - Simulated sensors (IMU, GPS)
# - Fake driver monitoring (always attentive)
```

### Test Mode
Test without screen capture or gamepad:
```bash
./tools/gamebridge/run_bridge.py --dummy --dummy-output
```

## Configuration

### Built-in Profiles

| Profile | Description |
|---------|-------------|
| `racing` | Racing games (Assetto Corsa, etc.) - responsive steering |
| `euro_truck` | Euro Truck Simulator 2 - gentler steering ratio |
| `gta` | GTA V and similar open-world games |

### Custom Profiles

Create a JSON file:
```json
{
  "name": "my_game",
  "description": "My custom game profile",
  "steering": {
    "input_type": "angle",
    "input_min": -90.0,
    "input_max": 90.0,
    "sensitivity": 1.0,
    "invert": false
  },
  "throttle_brake": {
    "accel_to_throttle_scale": 0.625,
    "accel_to_brake_scale": 0.25
  },
  "output": {
    "output_type": "uinput",
    "device_name": "openpilot-gamepad",
    "steer_axis": "ABS_X",
    "throttle_axis": "ABS_RZ",
    "brake_axis": "ABS_Z"
  },
  "capture": {
    "capture_method": "pipewire",
    "target_width": 1928,
    "target_height": 1208,
    "fps": 20
  }
}
```

Use it:
```bash
./tools/gamebridge/run_bridge.py --profile /path/to/my_game.json
```

## Tuning

### Steering Sensitivity
Adjust in profile:
- `sensitivity`: Multiplier (>1 = more responsive, <1 = smoother)
- `input_min/max`: Expected steering angle range from openpilot
- `deadzone`: Ignore small inputs (reduces jitter)

### Throttle/Brake Response
- `accel_to_throttle_scale`: How much throttle per m/s² acceleration
- `accel_to_brake_scale`: How much brake per m/s² deceleration

### Capture Quality
- `target_width/height`: Resolution fed to openpilot (1928x1208 is native)
- `fps`: Capture frame rate (20 is default, matches openpilot camera)

## Troubleshooting

### "Permission denied creating uinput device"
```bash
sudo modprobe uinput
sudo chmod 666 /dev/uinput
```

### Screen capture dialog doesn't appear
- Make sure you're running Wayland (not X11)
- Check that xdg-desktop-portal is running:
  ```bash
  systemctl --user status xdg-desktop-portal
  ```

### openpilot doesn't engage
- Ensure the openpilot services are running
- Check that frames are being received (watch modeld output)
- The simulated car needs a few seconds to initialize

### Game doesn't see the gamepad
- Check device was created: `ls /dev/input/`
- Test with evtest: `evtest /dev/input/eventXX`
- Some games need to be restarted to detect new controllers

## Architecture

```
tools/gamebridge/
├── run_bridge.py          # Main entry point
├── lib/
│   ├── bridge.py          # Main bridge orchestration
│   ├── config.py          # Configuration/profile system
│   ├── wayland_capture.py # PipeWire screen capture
│   ├── camerad.py         # Camera feed to openpilot
│   └── game_output.py     # Virtual gamepad output
```

## Known Limitations

- Only works on Wayland (no X11 support currently)
- Requires game to accept gamepad input
- openpilot's driving model is trained on real roads - game environments may behave unexpectedly
- No feedback from game (speed, position) - openpilot operates open-loop

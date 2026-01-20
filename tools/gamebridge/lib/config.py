"""Configuration system for gamebridge - maps openpilot controls to game inputs."""
import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SteeringConfig:
  """Configuration for steering output."""
  # Input range from openpilot (steering angle in degrees or torque [-1, 1])
  input_type: str = "angle"  # "angle" or "torque"
  input_min: float = -90.0   # Min input value (e.g., -90 degrees)
  input_max: float = 90.0    # Max input value (e.g., +90 degrees)

  # Output range for the game
  output_min: float = -1.0   # Min output (e.g., -1 for full left)
  output_max: float = 1.0    # Max output (e.g., +1 for full right)

  # Dead zone and sensitivity
  deadzone: float = 0.02     # Ignore inputs smaller than this
  sensitivity: float = 1.0   # Multiplier for steering response
  invert: bool = False       # Invert steering direction


@dataclass
class ThrottleBrakeConfig:
  """Configuration for throttle/brake output."""
  # Acceleration input from openpilot (m/s^2)
  accel_to_throttle_scale: float = 0.625  # 1.6 m/s^2 = full throttle
  accel_to_brake_scale: float = 0.25      # -4.0 m/s^2 = full brake

  # Output ranges
  throttle_min: float = 0.0
  throttle_max: float = 1.0
  brake_min: float = 0.0
  brake_max: float = 1.0

  # Smoothing
  smoothing: float = 0.0  # 0-1, exponential smoothing factor


@dataclass
class OutputConfig:
  """Configuration for control output method."""
  # Output type: "uinput" (virtual gamepad), "evdev" (direct device), "keyboard"
  output_type: str = "uinput"

  # For uinput: virtual device name
  device_name: str = "openpilot-gamepad"

  # For evdev: path to device
  device_path: str = ""

  # Axis mappings for gamepad output
  steer_axis: str = "ABS_X"      # Left stick X for steering
  throttle_axis: str = "ABS_RZ"  # Right trigger for throttle
  brake_axis: str = "ABS_Z"      # Left trigger for brake

  # For keyboard output
  key_left: str = "KEY_LEFT"
  key_right: str = "KEY_RIGHT"
  key_up: str = "KEY_UP"
  key_down: str = "KEY_DOWN"


@dataclass
class CaptureConfig:
  """Configuration for screen capture."""
  # Capture method: "pipewire" (portal), "wlroots" (wlr-screencopy)
  capture_method: str = "pipewire"

  # Target resolution for openpilot (will be scaled)
  target_width: int = 1928
  target_height: int = 1208

  # Crop region (before scaling) - None means full window
  crop_x: int = 0
  crop_y: int = 0
  crop_width: int = 0   # 0 = full width
  crop_height: int = 0  # 0 = full height

  # Frame rate
  fps: int = 20


@dataclass
class GameProfile:
  """Complete game profile configuration."""
  name: str = "default"
  description: str = "Default game profile"

  steering: SteeringConfig = field(default_factory=SteeringConfig)
  throttle_brake: ThrottleBrakeConfig = field(default_factory=ThrottleBrakeConfig)
  output: OutputConfig = field(default_factory=OutputConfig)
  capture: CaptureConfig = field(default_factory=CaptureConfig)

  # Advanced options
  control_frequency: int = 100  # Hz, how often to send control updates
  enable_dual_camera: bool = False  # Use wide-angle camera too

  def save(self, path: Path | str) -> None:
    """Save profile to JSON file."""
    path = Path(path)
    data = {
      "name": self.name,
      "description": self.description,
      "steering": self.steering.__dict__,
      "throttle_brake": self.throttle_brake.__dict__,
      "output": self.output.__dict__,
      "capture": self.capture.__dict__,
      "control_frequency": self.control_frequency,
      "enable_dual_camera": self.enable_dual_camera,
    }
    path.write_text(json.dumps(data, indent=2))

  @classmethod
  def load(cls, path: Path | str) -> 'GameProfile':
    """Load profile from JSON file."""
    path = Path(path)
    data = json.loads(path.read_text())

    profile = cls(
      name=data.get("name", "default"),
      description=data.get("description", ""),
      control_frequency=data.get("control_frequency", 100),
      enable_dual_camera=data.get("enable_dual_camera", False),
    )

    if "steering" in data:
      profile.steering = SteeringConfig(**data["steering"])
    if "throttle_brake" in data:
      profile.throttle_brake = ThrottleBrakeConfig(**data["throttle_brake"])
    if "output" in data:
      profile.output = OutputConfig(**data["output"])
    if "capture" in data:
      profile.capture = CaptureConfig(**data["capture"])

    return profile


# Built-in profiles for common games
def create_euro_truck_profile() -> GameProfile:
  """Profile optimized for Euro Truck Simulator 2."""
  return GameProfile(
    name="euro_truck_sim",
    description="Euro Truck Simulator 2",
    steering=SteeringConfig(
      input_type="angle",
      input_min=-45.0,  # Trucks have larger steering ratio
      input_max=45.0,
      sensitivity=0.8,
    ),
    throttle_brake=ThrottleBrakeConfig(
      accel_to_throttle_scale=0.5,  # Gentler acceleration for trucks
      accel_to_brake_scale=0.2,
    ),
  )


def create_racing_profile() -> GameProfile:
  """Profile optimized for racing games (Assetto Corsa, etc.)."""
  return GameProfile(
    name="racing",
    description="Racing games (Assetto Corsa, etc.)",
    steering=SteeringConfig(
      input_type="angle",
      input_min=-90.0,
      input_max=90.0,
      sensitivity=1.2,  # More responsive steering
    ),
    throttle_brake=ThrottleBrakeConfig(
      accel_to_throttle_scale=0.8,  # More aggressive throttle
      accel_to_brake_scale=0.3,
    ),
  )


def create_gta_profile() -> GameProfile:
  """Profile for GTA V style games."""
  return GameProfile(
    name="gta",
    description="GTA V and similar open-world games",
    steering=SteeringConfig(
      input_type="angle",
      input_min=-60.0,
      input_max=60.0,
      sensitivity=1.0,
    ),
    output=OutputConfig(
      output_type="uinput",
      steer_axis="ABS_X",
      throttle_axis="ABS_RZ",
      brake_axis="ABS_Z",
    ),
  )


BUILTIN_PROFILES = {
  "euro_truck": create_euro_truck_profile,
  "racing": create_racing_profile,
  "gta": create_gta_profile,
}

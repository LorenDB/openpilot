"""Game controller output using Linux uinput.

This module creates a virtual gamepad device that games can use as input.
It translates openpilot control commands (steering, throttle, brake) to
gamepad axis movements.

Dependencies:
  - python-evdev (provides uinput access)

The device appears as a standard Xbox-style gamepad with:
  - Left stick X axis for steering
  - Right trigger for throttle
  - Left trigger for brake
"""
import time
from dataclasses import dataclass

try:
  import evdev
  from evdev import UInput, ecodes, AbsInfo
  HAS_EVDEV = True
except ImportError:
  HAS_EVDEV = False

from openpilot.tools.gamebridge.lib.config import OutputConfig, SteeringConfig, ThrottleBrakeConfig


# Standard axis codes
AXIS_CODES = {
  "ABS_X": ecodes.ABS_X if HAS_EVDEV else 0x00,        # Left stick X
  "ABS_Y": ecodes.ABS_Y if HAS_EVDEV else 0x01,        # Left stick Y
  "ABS_Z": ecodes.ABS_Z if HAS_EVDEV else 0x02,        # Left trigger
  "ABS_RX": ecodes.ABS_RX if HAS_EVDEV else 0x03,      # Right stick X
  "ABS_RY": ecodes.ABS_RY if HAS_EVDEV else 0x04,      # Right stick Y
  "ABS_RZ": ecodes.ABS_RZ if HAS_EVDEV else 0x05,      # Right trigger
  "ABS_HAT0X": ecodes.ABS_HAT0X if HAS_EVDEV else 0x10,  # D-pad X
  "ABS_HAT0Y": ecodes.ABS_HAT0Y if HAS_EVDEV else 0x11,  # D-pad Y
}

# Standard key codes for keyboard output
KEY_CODES = {
  "KEY_LEFT": ecodes.KEY_LEFT if HAS_EVDEV else 105,
  "KEY_RIGHT": ecodes.KEY_RIGHT if HAS_EVDEV else 106,
  "KEY_UP": ecodes.KEY_UP if HAS_EVDEV else 103,
  "KEY_DOWN": ecodes.KEY_DOWN if HAS_EVDEV else 108,
  "KEY_W": ecodes.KEY_W if HAS_EVDEV else 17,
  "KEY_A": ecodes.KEY_A if HAS_EVDEV else 30,
  "KEY_S": ecodes.KEY_S if HAS_EVDEV else 31,
  "KEY_D": ecodes.KEY_D if HAS_EVDEV else 32,
  "KEY_SPACE": ecodes.KEY_SPACE if HAS_EVDEV else 57,
}


@dataclass
class ControlState:
  """Current control state from openpilot."""
  steer: float = 0.0      # [-1, 1] steering
  throttle: float = 0.0   # [0, 1] throttle
  brake: float = 0.0      # [0, 1] brake
  timestamp: float = 0.0


def clamp(value: float, min_val: float, max_val: float) -> float:
  """Clamp value to range."""
  return max(min_val, min(max_val, value))


def map_range(value: float, in_min: float, in_max: float,
              out_min: float, out_max: float) -> float:
  """Map value from input range to output range."""
  if in_max == in_min:
    return out_min
  normalized = (value - in_min) / (in_max - in_min)
  return out_min + normalized * (out_max - out_min)


class GamepadOutput:
  """Virtual gamepad output using uinput.

  Creates a virtual Xbox-style controller that games will recognize.
  Steering maps to left stick X, throttle to right trigger, brake to left trigger.
  """

  # Axis ranges (standard gamepad values)
  AXIS_MIN = -32768
  AXIS_MAX = 32767
  TRIGGER_MIN = 0
  TRIGGER_MAX = 255

  def __init__(self, config: OutputConfig,
               steering_config: SteeringConfig,
               throttle_config: ThrottleBrakeConfig):
    if not HAS_EVDEV:
      raise RuntimeError("python-evdev not available. Install with: pip install evdev")

    self.config = config
    self.steering_config = steering_config
    self.throttle_config = throttle_config

    self._device: UInput | None = None
    self._last_state = ControlState()

  def start(self) -> bool:
    """Create the virtual gamepad device."""
    try:
      # Define capabilities - axes we'll use
      capabilities = {
        ecodes.EV_ABS: [
          # Steering axis (left stick X) - full range
          (AXIS_CODES[self.config.steer_axis],
           AbsInfo(value=0, min=self.AXIS_MIN, max=self.AXIS_MAX,
                   fuzz=0, flat=128, resolution=0)),
          # Left stick Y (centered, we don't use it but games expect it)
          (ecodes.ABS_Y,
           AbsInfo(value=0, min=self.AXIS_MIN, max=self.AXIS_MAX,
                   fuzz=0, flat=128, resolution=0)),
          # Throttle axis (right trigger)
          (AXIS_CODES[self.config.throttle_axis],
           AbsInfo(value=0, min=self.TRIGGER_MIN, max=self.TRIGGER_MAX,
                   fuzz=0, flat=0, resolution=0)),
          # Brake axis (left trigger)
          (AXIS_CODES[self.config.brake_axis],
           AbsInfo(value=0, min=self.TRIGGER_MIN, max=self.TRIGGER_MAX,
                   fuzz=0, flat=0, resolution=0)),
          # Right stick (centered, for compatibility)
          (ecodes.ABS_RX,
           AbsInfo(value=0, min=self.AXIS_MIN, max=self.AXIS_MAX,
                   fuzz=0, flat=128, resolution=0)),
          (ecodes.ABS_RY,
           AbsInfo(value=0, min=self.AXIS_MIN, max=self.AXIS_MAX,
                   fuzz=0, flat=128, resolution=0)),
        ],
        ecodes.EV_KEY: [
          ecodes.BTN_SOUTH,  # A button
          ecodes.BTN_EAST,   # B button
          ecodes.BTN_NORTH,  # Y button
          ecodes.BTN_WEST,   # X button
          ecodes.BTN_TL,     # Left bumper
          ecodes.BTN_TR,     # Right bumper
          ecodes.BTN_SELECT,
          ecodes.BTN_START,
          ecodes.BTN_MODE,   # Guide button
          ecodes.BTN_THUMBL, # Left stick click
          ecodes.BTN_THUMBR, # Right stick click
        ],
      }

      self._device = UInput(
        capabilities,
        name=self.config.device_name,
        vendor=0x045e,  # Microsoft vendor ID (for Xbox controller compatibility)
        product=0x028e,  # Xbox 360 controller product ID
        version=0x0110,
      )

      print(f"Created virtual gamepad: {self.config.device_name}")
      print(f"Device path: {self._device.device.path}")
      return True

    except PermissionError:
      print("Permission denied creating uinput device.")
      print("Try: sudo modprobe uinput && sudo chmod 666 /dev/uinput")
      print("Or add your user to the 'input' group.")
      return False
    except Exception as e:
      print(f"Failed to create virtual gamepad: {e}")
      return False

  def stop(self) -> None:
    """Destroy the virtual device."""
    if self._device:
      try:
        self._device.close()
      except Exception:
        pass
      self._device = None

  def update(self, steer: float, throttle: float, brake: float) -> None:
    """Update gamepad with new control values.

    Args:
      steer: Steering value, will be processed according to steering_config
      throttle: Throttle value [0, 1]
      brake: Brake value [0, 1]
    """
    if not self._device:
      return

    # Process steering
    steer_out = self._process_steering(steer)

    # Apply smoothing if configured
    if self.throttle_config.smoothing > 0:
      alpha = self.throttle_config.smoothing
      throttle = alpha * self._last_state.throttle + (1 - alpha) * throttle
      brake = alpha * self._last_state.brake + (1 - alpha) * brake

    # Map to output ranges
    throttle_out = clamp(throttle, 0.0, 1.0)
    brake_out = clamp(brake, 0.0, 1.0)

    # Convert to axis values
    steer_axis = int(map_range(steer_out, -1.0, 1.0, self.AXIS_MIN, self.AXIS_MAX))
    throttle_axis = int(map_range(throttle_out, 0.0, 1.0, self.TRIGGER_MIN, self.TRIGGER_MAX))
    brake_axis = int(map_range(brake_out, 0.0, 1.0, self.TRIGGER_MIN, self.TRIGGER_MAX))

    # Write to device
    self._device.write(ecodes.EV_ABS, AXIS_CODES[self.config.steer_axis], steer_axis)
    self._device.write(ecodes.EV_ABS, AXIS_CODES[self.config.throttle_axis], throttle_axis)
    self._device.write(ecodes.EV_ABS, AXIS_CODES[self.config.brake_axis], brake_axis)
    self._device.syn()

    # Save state for smoothing
    self._last_state = ControlState(
      steer=steer_out,
      throttle=throttle_out,
      brake=brake_out,
      timestamp=time.monotonic(),
    )

  def _process_steering(self, steer: float) -> float:
    """Process steering input according to config."""
    cfg = self.steering_config

    # Map from input range to normalized [-1, 1]
    if cfg.input_type == "angle":
      # steer is in degrees
      normalized = map_range(steer, cfg.input_min, cfg.input_max, -1.0, 1.0)
    else:
      # steer is already normalized torque [-1, 1]
      normalized = steer

    # Apply deadzone
    if abs(normalized) < cfg.deadzone:
      normalized = 0.0
    else:
      # Remove deadzone from range
      sign = 1.0 if normalized > 0 else -1.0
      normalized = sign * (abs(normalized) - cfg.deadzone) / (1.0 - cfg.deadzone)

    # Apply sensitivity
    normalized *= cfg.sensitivity

    # Invert if needed
    if cfg.invert:
      normalized = -normalized

    # Map to output range and clamp
    output = map_range(normalized, -1.0, 1.0, cfg.output_min, cfg.output_max)
    return clamp(output, cfg.output_min, cfg.output_max)


class KeyboardOutput:
  """Keyboard output for games that don't support gamepads.

  Uses digital key presses to simulate steering/throttle/brake.
  """

  def __init__(self, config: OutputConfig,
               steering_config: SteeringConfig,
               throttle_config: ThrottleBrakeConfig):
    if not HAS_EVDEV:
      raise RuntimeError("python-evdev not available. Install with: pip install evdev")

    self.config = config
    self.steering_config = steering_config
    self.throttle_config = throttle_config

    self._device: UInput | None = None
    self._key_states: dict[int, bool] = {}

  def start(self) -> bool:
    """Create virtual keyboard device."""
    try:
      # Define keyboard capabilities
      capabilities = {
        ecodes.EV_KEY: list(KEY_CODES.values()),
      }

      self._device = UInput(
        capabilities,
        name=f"{self.config.device_name}-keyboard",
      )

      # Initialize key states
      for code in KEY_CODES.values():
        self._key_states[code] = False

      print(f"Created virtual keyboard: {self.config.device_name}-keyboard")
      return True

    except Exception as e:
      print(f"Failed to create virtual keyboard: {e}")
      return False

  def stop(self) -> None:
    """Release all keys and destroy device."""
    if self._device:
      # Release all pressed keys
      for code, pressed in self._key_states.items():
        if pressed:
          self._device.write(ecodes.EV_KEY, code, 0)
      self._device.syn()

      try:
        self._device.close()
      except Exception:
        pass
      self._device = None

  def update(self, steer: float, throttle: float, brake: float) -> None:
    """Update keyboard state based on controls."""
    if not self._device:
      return

    # Steering - press left/right based on threshold
    steer_threshold = 0.2
    self._set_key(KEY_CODES[self.config.key_left], steer < -steer_threshold)
    self._set_key(KEY_CODES[self.config.key_right], steer > steer_threshold)

    # Throttle/brake - press up/down based on threshold
    throttle_threshold = 0.1
    self._set_key(KEY_CODES[self.config.key_up], throttle > throttle_threshold)
    self._set_key(KEY_CODES[self.config.key_down], brake > throttle_threshold)

    self._device.syn()

  def _set_key(self, code: int, pressed: bool) -> None:
    """Set key state, only writing if changed."""
    if self._key_states.get(code) != pressed:
      self._device.write(ecodes.EV_KEY, code, 1 if pressed else 0)
      self._key_states[code] = pressed


class DummyOutput:
  """Dummy output for testing - just prints control values."""

  def __init__(self, **kwargs):
    self._last_print = 0.0

  def start(self) -> bool:
    print("DummyOutput started - controls will be printed to console")
    return True

  def stop(self) -> None:
    print("DummyOutput stopped")

  def update(self, steer: float, throttle: float, brake: float) -> None:
    now = time.monotonic()
    if now - self._last_print > 0.5:  # Print at most 2x per second
      print(f"Controls: steer={steer:+.3f} throttle={throttle:.3f} brake={brake:.3f}")
      self._last_print = now


def create_output(config: OutputConfig,
                  steering_config: SteeringConfig,
                  throttle_config: ThrottleBrakeConfig):
  """Factory function to create appropriate output backend.

  Args:
    config: Output configuration
    steering_config: Steering mapping configuration
    throttle_config: Throttle/brake configuration

  Returns:
    Output object with start/stop/update methods
  """
  if config.output_type == "dummy":
    return DummyOutput()
  elif config.output_type == "keyboard":
    return KeyboardOutput(config, steering_config, throttle_config)
  elif config.output_type == "uinput":
    return GamepadOutput(config, steering_config, throttle_config)
  else:
    raise ValueError(f"Unknown output type: {config.output_type}")

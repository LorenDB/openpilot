"""Game bridge - connects openpilot to video games.

This module ties together:
- Screen capture (Wayland/PipeWire)
- Camera feed to openpilot (VisionIPC)
- Simulated car state (for openpilot's car interface)
- Control output to game (virtual gamepad)

The flow is:
  Game Window -> Screen Capture -> openpilot Vision -> Model -> Controls -> Virtual Gamepad -> Game
"""
import functools
import signal
import threading
import time
from pathlib import Path

import numpy as np

import cereal.messaging as messaging

from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.selfdrive.test.helpers import set_params_enabled
from openpilot.tools.gamebridge.lib.camerad import create_camerad
from openpilot.tools.gamebridge.lib.config import GameProfile
from openpilot.tools.gamebridge.lib.game_output import create_output
from openpilot.tools.gamebridge.lib.wayland_capture import create_capture


class GameSimulatedCar:
  """Simulates car state for openpilot when running against a game.

  This is a simplified version of tools/sim/lib/simulated_car.py that
  provides the minimum necessary car state for openpilot to function.

  We simulate a Honda Civic (same as the simulator) because:
  - It's well-tested in openpilot
  - It has good steering/accel tuning
  - It's the default car for simulation
  """

  def __init__(self):
    from opendbc.can.packer import CANPacker
    from opendbc.car.honda.values import HondaSafetyFlags
    from openpilot.selfdrive.pandad.pandad_api_impl import can_list_to_can_capnp

    self.packer = CANPacker("honda_bosch_radarless_generated")
    self.pm = messaging.PubMaster(['can', 'pandaStates'])
    self.sm = messaging.SubMaster(['carControl', 'controlsState', 'carParams', 'selfdriveState'])

    self.can_list_to_can_capnp = can_list_to_can_capnp
    self.HondaSafetyFlags = HondaSafetyFlags

    self.params = Params()
    self.obd_multiplexing = False
    self.idx = 0

    # Simulated state
    self.speed = 0.0  # m/s
    self.steering_angle = 0.0  # degrees
    self.is_engaged = False
    self.ignition = True

    # User inputs (from game state if available)
    self.user_gas = 0.0
    self.user_brake = 0.0
    self.user_torque = 0.0
    self.cruise_button = 0
    self.left_blinker = False
    self.right_blinker = False

  def update(self) -> None:
    """Send CAN messages and panda state to openpilot."""
    self._send_can_messages()

    if self.idx % 50 == 0:  # Panda state at 2Hz
      self._send_panda_state()

    self.idx += 1

  def get_controls(self) -> tuple[float, float, float]:
    """Get current control outputs from openpilot.

    Returns:
      (steering_angle_deg, throttle, brake) where throttle/brake are [0, 1]
    """
    self.sm.update(0)
    self.is_engaged = self.sm['selfdriveState'].active

    if self.is_engaged:
      accel = self.sm['carControl'].actuators.accel
      steer = self.sm['carControl'].actuators.steeringAngleDeg

      # Convert accel to throttle/brake
      throttle = float(np.clip(accel / 1.6, 0.0, 1.0))
      brake = float(np.clip(-accel / 4.0, 0.0, 1.0))

      return (steer, throttle, brake)

    return (0.0, 0.0, 0.0)

  def _send_can_messages(self) -> None:
    """Send fake CAN messages representing car state."""
    msg = []
    speed_kph = self.speed * 3.6

    # Powertrain bus messages
    msg.append(self.packer.make_can_msg("ENGINE_DATA", 0, {"XMISSION_SPEED": speed_kph}))
    msg.append(self.packer.make_can_msg("WHEEL_SPEEDS", 0, {
      "WHEEL_SPEED_FL": speed_kph,
      "WHEEL_SPEED_FR": speed_kph,
      "WHEEL_SPEED_RL": speed_kph,
      "WHEEL_SPEED_RR": speed_kph,
    }))
    msg.append(self.packer.make_can_msg("SCM_BUTTONS", 0, {"CRUISE_BUTTONS": self.cruise_button}))
    msg.append(self.packer.make_can_msg("GEARBOX_AUTO", 0, {"GEAR_SHIFTER": 4}))  # Drive
    msg.append(self.packer.make_can_msg("GAS_PEDAL_2", 0, {}))
    msg.append(self.packer.make_can_msg("SEATBELT_STATUS", 0, {"SEATBELT_DRIVER_LATCHED": 1}))
    msg.append(self.packer.make_can_msg("STEER_STATUS", 0, {"STEER_TORQUE_SENSOR": self.user_torque}))
    msg.append(self.packer.make_can_msg("STEERING_SENSORS", 0, {"STEER_ANGLE": self.steering_angle}))
    msg.append(self.packer.make_can_msg("VSA_STATUS", 0, {}))
    msg.append(self.packer.make_can_msg("STANDSTILL", 0, {"WHEELS_MOVING": 1 if self.speed >= 1.0 else 0}))
    msg.append(self.packer.make_can_msg("STEER_MOTOR_TORQUE", 0, {}))
    msg.append(self.packer.make_can_msg("EPB_STATUS", 0, {}))
    msg.append(self.packer.make_can_msg("DOORS_STATUS", 0, {}))
    msg.append(self.packer.make_can_msg("CRUISE", 0, {}))
    msg.append(self.packer.make_can_msg("CRUISE_FAULT_STATUS", 0, {}))
    msg.append(self.packer.make_can_msg("SCM_FEEDBACK", 0, {
      "MAIN_ON": 1,
      "LEFT_BLINKER": self.left_blinker,
      "RIGHT_BLINKER": self.right_blinker,
    }))
    msg.append(self.packer.make_can_msg("POWERTRAIN_DATA", 0, {
      "ACC_STATUS": int(self.is_engaged),
      "PEDAL_GAS": self.user_gas,
      "BRAKE_PRESSED": self.user_brake > 0,
    }))
    msg.append(self.packer.make_can_msg("CAR_SPEED", 0, {}))

    # Camera bus messages
    msg.append(self.packer.make_can_msg("STEERING_CONTROL", 2, {}))
    msg.append(self.packer.make_can_msg("ACC_HUD", 2, {}))
    msg.append(self.packer.make_can_msg("LKAS_HUD", 2, {}))

    self.pm.send('can', self.can_list_to_can_capnp(msg))

  def _send_panda_state(self) -> None:
    """Send panda state message."""
    self.sm.update(0)

    if self.params.get_bool("ObdMultiplexingEnabled") != self.obd_multiplexing:
      self.obd_multiplexing = not self.obd_multiplexing
      self.params.put_bool("ObdMultiplexingChanged", True)

    dat = messaging.new_message('pandaStates', 1)
    dat.valid = True
    dat.pandaStates[0] = {
      'ignitionLine': self.ignition,
      'pandaType': "blackPanda",
      'controlsAllowed': True,
      'safetyModel': 'hondaBosch',
      'alternativeExperience': self.sm["carParams"].alternativeExperience,
      'safetyParam': self.HondaSafetyFlags.RADARLESS.value | self.HondaSafetyFlags.BOSCH_LONG.value,
    }
    self.pm.send('pandaStates', dat)


class GameSimulatedSensors:
  """Provides fake sensor data to openpilot for game mode.

  This provides:
  - IMU data (accelerometer, gyroscope)
  - GPS data
  - Driver monitoring state (always attentive)
  - Peripheral state
  """

  def __init__(self):
    from cereal import log
    self.log = log

    self.pm = messaging.PubMaster([
      'accelerometer', 'gyroscope', 'gpsLocationExternal',
      'driverStateV2', 'driverMonitoringState', 'peripheralState'
    ])

    self.last_peripheral_update = 0
    self.last_dmon_update = 0

  def update(self, speed: float = 0.0, bearing: float = 0.0) -> None:
    """Send sensor data to openpilot.

    Args:
      speed: Current speed in m/s (for GPS)
      bearing: Current heading in degrees (for GPS)
    """
    now = time.monotonic()

    self._send_imu()
    self._send_gps(speed, bearing)

    # Driver monitoring at lower rate
    if now - self.last_dmon_update > 0.25:
      self._send_driver_monitoring()
      self.last_dmon_update = now

    # Peripheral state at low rate
    if now - self.last_peripheral_update > 0.5:
      self._send_peripheral_state()
      self.last_peripheral_update = now

  def _send_imu(self) -> None:
    """Send IMU messages."""
    for _ in range(5):
      # Accelerometer
      dat = messaging.new_message('accelerometer', valid=True)
      dat.accelerometer.sensor = 4
      dat.accelerometer.type = 0x10
      dat.accelerometer.timestamp = dat.logMonoTime
      dat.accelerometer.init('acceleration')
      dat.accelerometer.acceleration.v = [0.0, 0.0, 9.81]  # Stationary, gravity only
      self.pm.send('accelerometer', dat)

      # Gyroscope
      dat = messaging.new_message('gyroscope', valid=True)
      dat.gyroscope.sensor = 5
      dat.gyroscope.type = 0x10
      dat.gyroscope.timestamp = dat.logMonoTime
      dat.gyroscope.init('gyroUncalibrated')
      dat.gyroscope.gyroUncalibrated.v = [0.0, 0.0, 0.0]  # No rotation
      self.pm.send('gyroscope', dat)

  def _send_gps(self, speed: float, bearing: float) -> None:
    """Send GPS message."""
    for _ in range(10):
      dat = messaging.new_message('gpsLocationExternal', valid=True)
      dat.gpsLocationExternal = {
        "unixTimestampMillis": int(time.time() * 1000),  # noqa: TID251
        "flags": 1,  # Valid fix
        "horizontalAccuracy": 1.0,
        "verticalAccuracy": 1.0,
        "speedAccuracy": 0.1,
        "bearingAccuracyDeg": 0.1,
        "vNED": [0.0, 0.0, 0.0],
        "bearingDeg": bearing,
        "latitude": 32.75,  # Dummy location
        "longitude": -117.21,
        "altitude": 0.0,
        "speed": speed,
        "source": self.log.GpsLocationData.SensorSource.ublox,
      }
      self.pm.send('gpsLocationExternal', dat)

  def _send_driver_monitoring(self) -> None:
    """Send fake driver monitoring - always attentive."""
    # dmonitoringmodeld output
    dat = messaging.new_message('driverStateV2')
    dat.driverStateV2.leftDriverData.faceOrientation = [0.0, 0.0, 0.0]
    dat.driverStateV2.leftDriverData.faceProb = 1.0
    dat.driverStateV2.rightDriverData.faceOrientation = [0.0, 0.0, 0.0]
    dat.driverStateV2.rightDriverData.faceProb = 1.0
    self.pm.send('driverStateV2', dat)

    # dmonitoringd output
    dat = messaging.new_message('driverMonitoringState', valid=True)
    dat.driverMonitoringState = {
      "faceDetected": True,
      "isDistracted": False,
      "awarenessStatus": 1.0,
    }
    self.pm.send('driverMonitoringState', dat)

  def _send_peripheral_state(self) -> None:
    """Send peripheral state."""
    dat = messaging.new_message('peripheralState')
    dat.valid = True
    dat.peripheralState = {
      'pandaType': self.log.PandaState.PandaType.blackPanda,
      'voltage': 12000,
      'current': 5678,
      'fanSpeedRpm': 1000,
    }
    self.pm.send('peripheralState', dat)


def rk_loop(function, hz: float, exit_event: threading.Event) -> None:
  """Run function at specified rate until exit_event is set."""
  rk = Ratekeeper(hz, None)
  while not exit_event.is_set():
    function()
    rk.keep_time()


class GameBridge:
  """Main game bridge - connects openpilot to a video game.

  This orchestrates:
  1. Screen capture from game window
  2. Feeding frames to openpilot's vision system
  3. Simulating car state for openpilot
  4. Translating openpilot's controls to game input
  """

  def __init__(self, profile: GameProfile):
    """Initialize game bridge with configuration profile.

    Args:
      profile: Game-specific configuration
    """
    self.profile = profile

    # Set up openpilot params
    set_params_enabled()
    self.params = Params()
    self.params.put_bool("AlphaLongitudinalEnabled", True)

    # Components (initialized in start())
    self.capture = None
    self.camerad = None
    self.car = None
    self.sensors = None
    self.output = None

    # Threading
    self._exit_event = threading.Event()
    self._threads: list[threading.Thread] = []

    # State
    self.is_engaged = False
    self.auto_engage_attempted = False

    signal.signal(signal.SIGTERM, self._on_signal)
    signal.signal(signal.SIGINT, self._on_signal)

  def _on_signal(self, signum, frame):
    print(f"\nReceived signal {signum}, shutting down...")
    self.stop()

  def start(self) -> bool:
    """Start the game bridge.

    This will:
    1. Open the screen capture portal (user selects window)
    2. Start the camera feed to openpilot
    3. Start simulated car/sensors
    4. Create virtual gamepad
    5. Begin main loop

    Returns:
      True if started successfully
    """
    print("Starting game bridge...")
    print(f"Profile: {self.profile.name} - {self.profile.description}")

    # Create screen capture
    print("Initializing screen capture...")
    cap_cfg = self.profile.capture
    try:
      self.capture = create_capture(
        method=cap_cfg.capture_method,
        target_width=cap_cfg.target_width,
        target_height=cap_cfg.target_height,
        crop_region=(cap_cfg.crop_x, cap_cfg.crop_y, cap_cfg.crop_width, cap_cfg.crop_height)
        if cap_cfg.crop_width > 0 else None,
      )
    except Exception as e:
      print(f"Failed to create capture: {e}")
      print("Falling back to dummy capture (test pattern)")
      self.capture = create_capture(
        method="dummy",
        target_width=cap_cfg.target_width,
        target_height=cap_cfg.target_height,
      )

    print("Please select the game window to capture...")
    if not self.capture.start():
      print("Failed to start capture")
      return False
    print("Capture started!")

    # Create camera feed
    print("Starting camera feed to openpilot...")
    self.camerad = create_camerad(
      width=cap_cfg.target_width,
      height=cap_cfg.target_height,
      dual_camera=self.profile.enable_dual_camera,
      use_gpu=True,
    )

    # Create simulated car and sensors
    print("Starting simulated car...")
    self.car = GameSimulatedCar()
    self.sensors = GameSimulatedSensors()

    # Create game output
    print("Creating virtual gamepad...")
    self.output = create_output(
      self.profile.output,
      self.profile.steering,
      self.profile.throttle_brake,
    )
    if not self.output.start():
      print("Failed to create game output")
      self.capture.stop()
      return False

    # Start background threads
    self._exit_event.clear()

    # Car state thread (100Hz)
    car_thread = threading.Thread(
      target=rk_loop,
      args=(self.car.update, 100, self._exit_event),
      daemon=True,
    )
    car_thread.start()
    self._threads.append(car_thread)

    # Sensor thread (100Hz)
    sensor_thread = threading.Thread(
      target=rk_loop,
      args=(self.sensors.update, 100, self._exit_event),
      daemon=True,
    )
    sensor_thread.start()
    self._threads.append(sensor_thread)

    # Camera thread (20Hz)
    camera_thread = threading.Thread(
      target=rk_loop,
      args=(self._send_camera_frame, 20, self._exit_event),
      daemon=True,
    )
    camera_thread.start()
    self._threads.append(camera_thread)

    print("Game bridge started!")
    print("Waiting for openpilot to engage...")
    print("(Press Ctrl+C to stop)")

    return True

  def run(self) -> None:
    """Run the main control loop."""
    rk = Ratekeeper(self.profile.control_frequency, None)

    while not self._exit_event.is_set():
      # Get controls from openpilot
      steer, throttle, brake = self.car.get_controls()

      # Check engagement state
      if self.car.is_engaged and not self.is_engaged:
        print("openpilot engaged!")
        self.is_engaged = True
      elif not self.car.is_engaged and self.is_engaged:
        print("openpilot disengaged")
        self.is_engaged = False

      # Auto-engage on startup (like simulator does)
      if not self.auto_engage_attempted and not self.car.is_engaged:
        self.car.sm.update(0)
        if self.car.sm['selfdriveState'].engageable:
          from opendbc.car.honda.values import CruiseButtons
          self.car.cruise_button = CruiseButtons.DECEL_SET
          self.auto_engage_attempted = True

      # Send controls to game
      if self.is_engaged:
        self.output.update(steer, throttle, brake)
      else:
        self.output.update(0.0, 0.0, 0.0)

      # Status output
      if rk.frame % 100 == 0:
        status = "ENGAGED" if self.is_engaged else "standby"
        print(f"[{status}] steer={steer:+6.1f}° throttle={throttle:.2f} brake={brake:.2f}")

      rk.keep_time()

  def stop(self) -> None:
    """Stop the game bridge and clean up."""
    print("Stopping game bridge...")

    self._exit_event.set()

    # Wait for threads
    for thread in self._threads:
      thread.join(timeout=2.0)
    self._threads.clear()

    # Stop components
    if self.capture:
      self.capture.stop()
    if self.output:
      self.output.stop()

    print("Game bridge stopped")

  def _send_camera_frame(self) -> None:
    """Capture frame and send to openpilot."""
    frame = self.capture.get_frame(timeout=0.1)
    if frame is not None:
      self.camerad.send_road_frame(frame.data)
      if self.profile.enable_dual_camera:
        self.camerad.send_wide_frame(frame.data)


def main() -> None:
  """Entry point for game bridge."""
  import argparse

  parser = argparse.ArgumentParser(description="openpilot Game Bridge")
  parser.add_argument("--profile", "-p", default="racing",
                      help="Game profile to use (racing, euro_truck, gta, or path to JSON)")
  parser.add_argument("--list-profiles", "-l", action="store_true",
                      help="List available profiles")
  parser.add_argument("--dummy", action="store_true",
                      help="Use dummy capture (test pattern) instead of screen capture")
  parser.add_argument("--dummy-output", action="store_true",
                      help="Use dummy output (print to console) instead of gamepad")

  args = parser.parse_args()

  if args.list_profiles:
    from openpilot.tools.gamebridge.lib.config import BUILTIN_PROFILES
    print("Available profiles:")
    for name, factory in BUILTIN_PROFILES.items():
      p = factory()
      print(f"  {name}: {p.description}")
    return

  # Load profile
  from openpilot.tools.gamebridge.lib.config import BUILTIN_PROFILES

  if args.profile in BUILTIN_PROFILES:
    profile = BUILTIN_PROFILES[args.profile]()
  elif Path(args.profile).exists():
    profile = GameProfile.load(args.profile)
  else:
    print(f"Unknown profile: {args.profile}")
    print("Use --list-profiles to see available profiles")
    return

  # Apply overrides
  if args.dummy:
    profile.capture.capture_method = "dummy"
  if args.dummy_output:
    profile.output.output_type = "dummy"

  # Run bridge
  bridge = GameBridge(profile)
  if bridge.start():
    try:
      bridge.run()
    finally:
      bridge.stop()


if __name__ == "__main__":
  main()

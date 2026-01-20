"""Wayland screen capture using PipeWire via the xdg-desktop-portal.

This module provides screen/window capture on Wayland compositors that support
the xdg-desktop-portal ScreenCast interface. This is the standard method that
works across GNOME, KDE, wlroots-based compositors, etc.

Dependencies:
  - dbus-python or pydbus (for portal communication)
  - PyGObject (gi) for GLib main loop
  - PipeWire (system service)

The capture flow is:
  1. Connect to org.freedesktop.portal.ScreenCast via D-Bus
  2. Create a session and select a window/screen to capture
  3. Start the capture, which gives us a PipeWire node ID
  4. Connect to PipeWire and receive video frames
"""
import os
import threading
import time
from dataclasses import dataclass

import numpy as np

try:
  import gi
  gi.require_version('Gst', '1.0')
  gi.require_version('GstApp', '1.0')
  from gi.repository import GLib, Gst, GstApp
  HAS_GSTREAMER = True
except (ImportError, ValueError):
  HAS_GSTREAMER = False

try:
  from dbus_next import SessionMessageBus
  from dbus_next.aio import MessageBus as AsyncMessageBus
  HAS_DBUS_NEXT = False  # We'll use dbus-python for sync API
except ImportError:
  HAS_DBUS_NEXT = False

try:
  import dbus
  from dbus.mainloop.glib import DBusGMainLoop
  HAS_DBUS = True
except ImportError:
  HAS_DBUS = False


PORTAL_BUS_NAME = "org.freedesktop.portal.Desktop"
PORTAL_OBJECT_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"
REQUEST_IFACE = "org.freedesktop.portal.Request"


@dataclass
class CaptureFrame:
  """A captured video frame."""
  data: np.ndarray  # RGB or RGBA image data
  width: int
  height: int
  timestamp: float  # monotonic time


class WaylandCapture:
  """Captures screen/window content via PipeWire portal on Wayland.

  Usage:
    capture = WaylandCapture(width=1928, height=1208)
    capture.start()  # Opens portal dialog for user to select window
    while running:
      frame = capture.get_frame()
      if frame:
        process(frame.data)
    capture.stop()
  """

  def __init__(self, target_width: int = 1928, target_height: int = 1208,
               crop_region: tuple[int, int, int, int] | None = None):
    """Initialize capture.

    Args:
      target_width: Output frame width (will be scaled)
      target_height: Output frame height (will be scaled)
      crop_region: Optional (x, y, width, height) to crop before scaling
    """
    if not HAS_GSTREAMER:
      raise RuntimeError("GStreamer not available. Install python3-gst-1.0")
    if not HAS_DBUS:
      raise RuntimeError("D-Bus not available. Install dbus-python")

    self.target_width = target_width
    self.target_height = target_height
    self.crop_region = crop_region

    self._running = False
    self._frame: CaptureFrame | None = None
    self._frame_lock = threading.Lock()
    self._session_handle: str | None = None
    self._pipeline: Gst.Pipeline | None = None
    self._mainloop: GLib.MainLoop | None = None
    self._mainloop_thread: threading.Thread | None = None

    # Initialize GStreamer
    Gst.init(None)

    # Setup D-Bus with GLib main loop integration
    DBusGMainLoop(set_as_default=True)
    self._bus = dbus.SessionBus()

  def start(self) -> bool:
    """Start capture. Opens portal dialog for user to select source.

    Returns True if capture started successfully.
    """
    if self._running:
      return True

    # Get the portal proxy
    portal = self._bus.get_object(PORTAL_BUS_NAME, PORTAL_OBJECT_PATH)
    self._screencast = dbus.Interface(portal, SCREENCAST_IFACE)

    # Create a capture session
    session_handle = self._create_session()
    if not session_handle:
      print("Failed to create screencast session")
      return False

    # Select source (opens dialog)
    if not self._select_sources(session_handle):
      print("Failed to select capture source")
      return False

    # Start the capture
    pipewire_fd, pipewire_node = self._start_capture(session_handle)
    if pipewire_fd < 0:
      print("Failed to start capture")
      return False

    # Build and start GStreamer pipeline
    if not self._start_pipeline(pipewire_fd, pipewire_node):
      print("Failed to start GStreamer pipeline")
      os.close(pipewire_fd)
      return False

    self._session_handle = session_handle
    self._running = True
    return True

  def stop(self) -> None:
    """Stop capture and release resources."""
    self._running = False

    if self._pipeline:
      self._pipeline.set_state(Gst.State.NULL)
      self._pipeline = None

    if self._mainloop:
      self._mainloop.quit()
      if self._mainloop_thread:
        self._mainloop_thread.join(timeout=2.0)
      self._mainloop = None
      self._mainloop_thread = None

    self._session_handle = None

  def get_frame(self, timeout: float = 0.1) -> CaptureFrame | None:
    """Get the latest captured frame.

    Args:
      timeout: Max time to wait for a frame (seconds)

    Returns:
      CaptureFrame or None if no frame available
    """
    start = time.monotonic()
    while time.monotonic() - start < timeout:
      with self._frame_lock:
        if self._frame is not None:
          frame = self._frame
          self._frame = None
          return frame
      time.sleep(0.001)
    return None

  def _create_session(self) -> str | None:
    """Create a screencast session via portal."""
    response_received = threading.Event()
    session_handle = [None]

    def on_response(response, results):
      if response == 0:  # Success
        session_handle[0] = results.get("session_handle", "")
      response_received.set()

    # Generate unique token for this request
    token = f"openpilot_{os.getpid()}_{int(time.monotonic() * 1000)}"
    sender = self._bus.get_unique_name().replace(".", "_").replace(":", "")
    request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    # Subscribe to the response signal
    self._bus.add_signal_receiver(
      on_response,
      signal_name="Response",
      dbus_interface=REQUEST_IFACE,
      path=request_path,
    )

    # Create session
    options = {
      "handle_token": token,
      "session_handle_token": f"session_{token}",
    }
    self._screencast.CreateSession(options)

    # Wait for response
    response_received.wait(timeout=30.0)
    return session_handle[0]

  def _select_sources(self, session_handle: str) -> bool:
    """Open dialog for user to select capture source."""
    response_received = threading.Event()
    success = [False]

    def on_response(response, results):
      success[0] = (response == 0)
      response_received.set()

    token = f"select_{os.getpid()}_{int(time.monotonic() * 1000)}"
    sender = self._bus.get_unique_name().replace(".", "_").replace(":", "")
    request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    self._bus.add_signal_receiver(
      on_response,
      signal_name="Response",
      dbus_interface=REQUEST_IFACE,
      path=request_path,
    )

    # SelectSources - type 1 = monitor, 2 = window, 3 = both
    options = {
      "handle_token": token,
      "types": dbus.UInt32(2),  # Window capture
      "multiple": False,
      "persist_mode": dbus.UInt32(2),  # Persist until explicitly revoked
    }
    self._screencast.SelectSources(session_handle, options)

    response_received.wait(timeout=120.0)  # User interaction timeout
    return success[0]

  def _start_capture(self, session_handle: str) -> tuple[int, int]:
    """Start the capture and get PipeWire file descriptor."""
    response_received = threading.Event()
    result = [(-1, -1)]

    def on_response(response, results):
      if response == 0:
        streams = results.get("streams", [])
        if streams:
          node_id = streams[0][0]
          result[0] = (node_id, node_id)
      response_received.set()

    token = f"start_{os.getpid()}_{int(time.monotonic() * 1000)}"
    sender = self._bus.get_unique_name().replace(".", "_").replace(":", "")
    request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    self._bus.add_signal_receiver(
      on_response,
      signal_name="Response",
      dbus_interface=REQUEST_IFACE,
      path=request_path,
    )

    options = {"handle_token": token}
    self._screencast.Start(session_handle, "", options)

    response_received.wait(timeout=30.0)

    # Get the PipeWire fd
    if result[0][0] >= 0:
      fd = self._screencast.OpenPipeWireRemote(session_handle, {})
      return (fd.take(), result[0][1])

    return (-1, -1)

  def _start_pipeline(self, pipewire_fd: int, node_id: int) -> bool:
    """Build and start GStreamer pipeline to receive frames."""
    # Build pipeline string
    # pipewiresrc captures from PipeWire
    # videoconvert converts to RGB
    # videoscale scales to target size
    # appsink lets us grab frames in Python

    crop_str = ""
    if self.crop_region:
      x, y, w, h = self.crop_region
      if w > 0 and h > 0:
        crop_str = f"! videocrop left={x} top={y} right={w} bottom={h} "

    pipeline_str = f"""
      pipewiresrc fd={pipewire_fd} path={node_id} !
      videoconvert !
      {crop_str}
      videoscale !
      video/x-raw,format=RGB,width={self.target_width},height={self.target_height} !
      appsink name=sink emit-signals=true max-buffers=2 drop=true
    """

    try:
      self._pipeline = Gst.parse_launch(pipeline_str)
    except GLib.Error as e:
      print(f"Failed to create pipeline: {e}")
      return False

    # Get appsink and connect signal
    sink = self._pipeline.get_by_name("sink")
    sink.connect("new-sample", self._on_new_sample)

    # Start GLib main loop in background thread (needed for signals)
    self._mainloop = GLib.MainLoop()
    self._mainloop_thread = threading.Thread(target=self._mainloop.run, daemon=True)
    self._mainloop_thread.start()

    # Start pipeline
    ret = self._pipeline.set_state(Gst.State.PLAYING)
    if ret == Gst.StateChangeReturn.FAILURE:
      print("Failed to start pipeline")
      return False

    return True

  def _on_new_sample(self, sink) -> Gst.FlowReturn:
    """Callback when a new frame is available."""
    sample = sink.emit("pull-sample")
    if sample is None:
      return Gst.FlowReturn.OK

    buf = sample.get_buffer()
    caps = sample.get_caps()
    struct = caps.get_structure(0)

    width = struct.get_int("width")[1]
    height = struct.get_int("height")[1]

    # Map buffer and copy data
    success, map_info = buf.map(Gst.MapFlags.READ)
    if not success:
      return Gst.FlowReturn.OK

    try:
      # Copy frame data to numpy array
      data = np.frombuffer(map_info.data, dtype=np.uint8).copy()
      data = data.reshape((height, width, 3))

      frame = CaptureFrame(
        data=data,
        width=width,
        height=height,
        timestamp=time.monotonic(),
      )

      with self._frame_lock:
        self._frame = frame
    finally:
      buf.unmap(map_info)

    return Gst.FlowReturn.OK


class DummyCapture:
  """Fallback capture that generates test patterns (for testing without Wayland)."""

  def __init__(self, target_width: int = 1928, target_height: int = 1208, **kwargs):
    self.target_width = target_width
    self.target_height = target_height
    self._running = False
    self._frame_count = 0

  def start(self) -> bool:
    self._running = True
    return True

  def stop(self) -> None:
    self._running = False

  def get_frame(self, timeout: float = 0.1) -> CaptureFrame | None:
    if not self._running:
      return None

    # Generate a simple test pattern
    self._frame_count += 1
    data = np.zeros((self.target_height, self.target_width, 3), dtype=np.uint8)

    # Add some visual variation
    offset = self._frame_count * 5
    data[:, :, 0] = ((np.arange(self.target_width) + offset) % 256).astype(np.uint8)  # R gradient
    data[:, :, 1] = 100  # Green channel
    data[:, :, 2] = ((np.arange(self.target_height).reshape(-1, 1) + offset) % 256).astype(np.uint8)  # B gradient

    return CaptureFrame(
      data=data,
      width=self.target_width,
      height=self.target_height,
      timestamp=time.monotonic(),
    )


def create_capture(method: str = "pipewire", **kwargs):
  """Factory function to create appropriate capture backend.

  Args:
    method: "pipewire" for portal capture, "dummy" for test patterns

  Returns:
    Capture object with start/stop/get_frame methods
  """
  if method == "dummy":
    return DummyCapture(**kwargs)
  elif method == "pipewire":
    return WaylandCapture(**kwargs)
  else:
    raise ValueError(f"Unknown capture method: {method}")

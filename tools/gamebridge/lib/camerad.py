"""Camera feed for openpilot - sends captured game frames to the vision system.

This module integrates with openpilot's VisionIPC system to provide camera frames
from screen capture, making openpilot think it's receiving real camera input.

Based on tools/sim/lib/camerad.py but adapted for arbitrary RGB input.
"""
import os
import time

import numpy as np

try:
  import pyopencl as cl
  import pyopencl.array as cl_array
  HAS_OPENCL = True
except ImportError:
  HAS_OPENCL = False

from msgq.visionipc import VisionIpcServer, VisionStreamType
from cereal import messaging

from openpilot.common.basedir import BASEDIR

# Default camera resolution (matches openpilot's expected input)
W, H = 1928, 1208


class GameCamerad:
  """Feeds game screen captures to openpilot's vision system.

  This creates a VisionIpcServer that replaces the real camerad,
  allowing openpilot to process game video as if it were camera input.
  """

  def __init__(self, width: int = W, height: int = H, dual_camera: bool = False):
    """Initialize the game camera feed.

    Args:
      width: Frame width (should match capture resolution)
      height: Frame height (should match capture resolution)
      dual_camera: If True, also provide wide-angle camera stream
    """
    self.width = width
    self.height = height
    self.dual_camera = dual_camera

    self.pm = messaging.PubMaster(['roadCameraState', 'wideRoadCameraState'])

    self.frame_road_id = 0
    self.frame_wide_id = 0

    # Create VisionIPC server (this is what modeld connects to)
    self.vipc_server = VisionIpcServer("camerad")
    self.vipc_server.create_buffers(VisionStreamType.VISION_STREAM_ROAD, 5, width, height)
    if dual_camera:
      self.vipc_server.create_buffers(VisionStreamType.VISION_STREAM_WIDE_ROAD, 5, width, height)
    self.vipc_server.start_listener()

    # Set up OpenCL for RGB to NV12 conversion
    self._setup_opencl()

  def _setup_opencl(self) -> None:
    """Initialize OpenCL context and RGB->NV12 conversion kernel."""
    if not HAS_OPENCL:
      raise RuntimeError("PyOpenCL not available. Install with: pip install pyopencl")

    self.ctx = cl.create_some_context()
    self.queue = cl.CommandQueue(self.ctx)

    # Build kernel with image dimensions
    cl_args = (
      f" -DHEIGHT={self.height}"
      f" -DWIDTH={self.width}"
      f" -DRGB_STRIDE={self.width * 3}"
      f" -DUV_WIDTH={self.width // 2}"
      f" -DUV_HEIGHT={self.height // 2}"
      f" -DRGB_SIZE={self.width * self.height}"
      f" -DCL_DEBUG "
    )

    kernel_fn = os.path.join(BASEDIR, "tools/sim/rgb_to_nv12.cl")
    with open(kernel_fn) as f:
      prg = cl.Program(self.ctx, f.read()).build(cl_args)
      self.krnl = prg.rgb_to_nv12

    # Pre-calculate work group sizes
    self.Wdiv4 = self.width // 4 if (self.width % 4 == 0) else (self.width + (4 - self.width % 4)) // 4
    self.Hdiv4 = self.height // 4 if (self.height % 4 == 0) else (self.height + (4 - self.height % 4)) // 4

  def rgb_to_yuv(self, rgb: np.ndarray) -> bytes:
    """Convert RGB image to NV12 YUV format using OpenCL.

    Args:
      rgb: RGB image as numpy array with shape (height, width, 3)

    Returns:
      NV12 YUV data as bytes
    """
    assert rgb.shape == (self.height, self.width, 3), f"Expected {(self.height, self.width, 3)}, got {rgb.shape}"
    assert rgb.dtype == np.uint8

    # Upload to GPU and convert
    rgb_cl = cl_array.to_device(self.queue, rgb)
    yuv_cl = cl_array.empty_like(rgb_cl)
    self.krnl(self.queue, (self.Wdiv4, self.Hdiv4), None, rgb_cl.data, yuv_cl.data).wait()

    # NV12 is 1.5x the size of luma plane (Y + interleaved UV)
    yuv = np.resize(yuv_cl.get(), rgb.size // 2)
    return yuv.data.tobytes()

  def send_road_frame(self, rgb: np.ndarray) -> None:
    """Send a frame to the road camera stream.

    Args:
      rgb: RGB image as numpy array with shape (height, width, 3)
    """
    yuv = self.rgb_to_yuv(rgb)
    self._send_frame(yuv, self.frame_road_id, 'roadCameraState', VisionStreamType.VISION_STREAM_ROAD)
    self.frame_road_id += 1

  def send_wide_frame(self, rgb: np.ndarray) -> None:
    """Send a frame to the wide road camera stream.

    Args:
      rgb: RGB image as numpy array with shape (height, width, 3)
    """
    if not self.dual_camera:
      return

    yuv = self.rgb_to_yuv(rgb)
    self._send_frame(yuv, self.frame_wide_id, 'wideRoadCameraState', VisionStreamType.VISION_STREAM_WIDE_ROAD)
    self.frame_wide_id += 1

  def _send_frame(self, yuv: bytes, frame_id: int, pub_type: str, stream_type: VisionStreamType) -> None:
    """Send a YUV frame to VisionIPC and publish camera state message."""
    # Calculate timestamps (simulate 20fps capture)
    eof = int(frame_id * 0.05 * 1e9)

    # Send to VisionIPC
    self.vipc_server.send(stream_type, yuv, frame_id, eof, eof)

    # Publish camera state message
    dat = messaging.new_message(pub_type, valid=True)
    msg = {
      "frameId": frame_id,
      "transform": [1.0, 0.0, 0.0,
                    0.0, 1.0, 0.0,
                    0.0, 0.0, 1.0],
    }
    setattr(dat, pub_type, msg)
    self.pm.send(pub_type, dat)


class GameCameradSimple:
  """Simplified camera feed without OpenCL (uses CPU conversion).

  This is a fallback for systems without OpenCL support. It's slower
  but works anywhere NumPy is available.
  """

  def __init__(self, width: int = W, height: int = H, dual_camera: bool = False):
    self.width = width
    self.height = height
    self.dual_camera = dual_camera

    self.pm = messaging.PubMaster(['roadCameraState', 'wideRoadCameraState'])

    self.frame_road_id = 0
    self.frame_wide_id = 0

    self.vipc_server = VisionIpcServer("camerad")
    self.vipc_server.create_buffers(VisionStreamType.VISION_STREAM_ROAD, 5, width, height)
    if dual_camera:
      self.vipc_server.create_buffers(VisionStreamType.VISION_STREAM_WIDE_ROAD, 5, width, height)
    self.vipc_server.start_listener()

  def rgb_to_yuv(self, rgb: np.ndarray) -> bytes:
    """Convert RGB to NV12 YUV using CPU (NumPy).

    This is slower than OpenCL but works without GPU acceleration.
    """
    # Standard BT.601 conversion coefficients
    r, g, b = rgb[:, :, 0].astype(np.float32), rgb[:, :, 1].astype(np.float32), rgb[:, :, 2].astype(np.float32)

    # Y plane (full resolution)
    y = (0.257 * r + 0.504 * g + 0.098 * b + 16).astype(np.uint8)

    # Subsample for UV (2x2 -> 1)
    r_sub = r[0::2, 0::2]
    g_sub = g[0::2, 0::2]
    b_sub = b[0::2, 0::2]

    # U and V planes
    u = (-0.148 * r_sub - 0.291 * g_sub + 0.439 * b_sub + 128).astype(np.uint8)
    v = (0.439 * r_sub - 0.368 * g_sub - 0.071 * b_sub + 128).astype(np.uint8)

    # Interleave U and V for NV12 format
    uv = np.zeros((self.height // 2, self.width), dtype=np.uint8)
    uv[:, 0::2] = u
    uv[:, 1::2] = v

    # Combine Y and UV planes
    nv12 = np.concatenate([y.flatten(), uv.flatten()])
    return nv12.tobytes()

  def send_road_frame(self, rgb: np.ndarray) -> None:
    """Send a frame to the road camera stream."""
    yuv = self.rgb_to_yuv(rgb)
    self._send_frame(yuv, self.frame_road_id, 'roadCameraState', VisionStreamType.VISION_STREAM_ROAD)
    self.frame_road_id += 1

  def send_wide_frame(self, rgb: np.ndarray) -> None:
    """Send a frame to the wide road camera stream."""
    if not self.dual_camera:
      return
    yuv = self.rgb_to_yuv(rgb)
    self._send_frame(yuv, self.frame_wide_id, 'wideRoadCameraState', VisionStreamType.VISION_STREAM_WIDE_ROAD)
    self.frame_wide_id += 1

  def _send_frame(self, yuv: bytes, frame_id: int, pub_type: str, stream_type: VisionStreamType) -> None:
    """Send frame to VisionIPC and publish state."""
    eof = int(frame_id * 0.05 * 1e9)
    self.vipc_server.send(stream_type, yuv, frame_id, eof, eof)

    dat = messaging.new_message(pub_type, valid=True)
    msg = {
      "frameId": frame_id,
      "transform": [1.0, 0.0, 0.0,
                    0.0, 1.0, 0.0,
                    0.0, 0.0, 1.0],
    }
    setattr(dat, pub_type, msg)
    self.pm.send(pub_type, dat)


def create_camerad(width: int = W, height: int = H, dual_camera: bool = False,
                   use_gpu: bool = True) -> GameCamerad | GameCameradSimple:
  """Factory function to create camera feed.

  Args:
    width: Frame width
    height: Frame height
    dual_camera: Enable wide camera stream
    use_gpu: Use OpenCL GPU acceleration if available

  Returns:
    Camera feed object
  """
  if use_gpu and HAS_OPENCL:
    try:
      return GameCamerad(width, height, dual_camera)
    except Exception as e:
      print(f"OpenCL init failed ({e}), falling back to CPU")

  return GameCameradSimple(width, height, dual_camera)

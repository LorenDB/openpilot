# AGENTS.md - Coding Agent Guidelines for openpilot

openpilot is an open-source driver assistance system. This document provides guidelines for AI coding agents working in this codebase.

## Project Overview

- **Language**: Python 3.11+ with C/C++ components
- **Build System**: SCons for C/C++/Cython, uv for Python dependencies
- **Target**: comma 3X device (ARM), development on Ubuntu 24.04/macOS

## Build Commands

```bash
# Setup environment (first time)
tools/op.sh setup

# Build C/C++/Cython components
scons -u -j$(nproc)

# Activate virtual environment
source .venv/bin/activate
```

## Testing

Uses **pytest** with parallel execution by default.

```bash
# Run all tests
pytest

# Run single test file
pytest path/to/test_file.py

# Run single test function
pytest path/to/test_file.py::TestClass::test_method

# Run test by name pattern
pytest -k "test_name_pattern"

# Skip slow tests
pytest -m 'not slow'

# Run with specific number of workers (default: auto)
pytest -n4

# Run serially (useful for debugging)
pytest -n0

# Run only device tests (on comma 3X)
pytest -m tici
```

**Test markers**:
- `slow` - Long-running tests, skip with `-m 'not slow'`
- `tici` - Tests only for comma 3X device

## Linting

```bash
# Full lint (ruff, ty, codespell, file checks)
scripts/lint/lint.sh

# Fast lint (skip ty and codespell)
scripts/lint/lint.sh --fast

# Run specific linters only
scripts/lint/lint.sh ruff ty

# Skip specific linters
scripts/lint/lint.sh --skip ty codespell
```

**Linters used**:
- `ruff` - Python linter and formatter
- `ty` - Type checker
- `codespell` - Spell checker
- `pre_commit_hooks` - File checks (large files, shebangs)

## Code Style

### Formatting
- **Indentation**: 2 spaces (not 4)
- **Line length**: 160 characters max
- **Line endings**: LF (Unix-style)
- **Final newline**: Required
- **Trailing whitespace**: Not allowed

### Imports

Use fully qualified imports with `openpilot.` prefix:

```python
# CORRECT
from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.drive_helpers import VCruiseHelper

# INCORRECT - will fail lint
from common.params import Params
from selfdrive.controls.lib.drive_helpers import VCruiseHelper
```

**Import order**:
1. Standard library
2. Third-party packages
3. Local imports (`openpilot.*`, `cereal`, `opendbc`)

### Naming Conventions

| Type | Convention | Example |
|------|------------|---------|
| Files | snake_case | `car_helpers.py` |
| Daemons | snake_case ending in `d` | `controlsd.py`, `modeld.py` |
| Test files | `test_` prefix | `test_car_interfaces.py` |
| Classes | PascalCase | `CarController`, `LogReader` |
| Functions | snake_case | `get_build_metadata()` |
| Constants | UPPER_SNAKE_CASE | `DT_CTRL`, `REPLAY` |
| Variables | snake_case | `can_rcv_valid` |

**Domain abbreviations** (common in codebase):
- `CS` = CarState
- `CC` = CarControl
- `CP` = CarParams
- `CI` = CarInterface
- `VM` = VehicleModel

### Type Annotations

Use modern Python 3.11+ syntax:

```python
# CORRECT
def process(items: list[int], name: str | None = None) -> dict[str, int]:
    ...

# INCORRECT (old style)
from typing import List, Optional, Dict
def process(items: List[int], name: Optional[str] = None) -> Dict[str, int]:
    ...
```

### Banned APIs

The following are banned and will fail lint:

| Banned | Use Instead |
|--------|-------------|
| `time.time()` | `time.monotonic()` |
| `unittest` | `pytest` |
| `pyray.measure_text_ex` | `openpilot.system.ui.lib.text_measure` |
| `pyray.draw_text` | Functions that take font as argument |

### Error Handling

```python
# Prefer specific exceptions
try:
    subprocess.check_call(["git", "status"])
except subprocess.CalledProcessError:
    pass  # Expected in some cases

# Log unexpected exceptions
try:
    risky_operation()
except Exception:
    cloudlog.exception("operation failed")
```

### Docstrings

Brief docstrings for modules and key functions:

```python
"""Utilities for reading real time clocks."""

def state_update(self) -> tuple[car.CarState, structs.RadarDataT | None]:
    """carState update loop, driven by can"""
```

## Directory Structure

```
cereal/          # Message definitions (Cap'n Proto)
common/          # Shared utilities
selfdrive/       # Main openpilot (controls, car, modeld, ui)
system/          # System services (loggerd, camerad, hardware)
tools/           # Development tools (replay, cabana, sim)
third_party/     # Third-party dependencies
```

**Submodules** (excluded from most linting/testing):
- `panda/`, `opendbc/`, `rednose_repo/`, `tinygrad_repo/`, `msgq_repo/`

## Contributing Guidelines

**Priorities**: safety > stability > quality > features

**PR Requirements**:
- Clear, singular purpose
- Every line contributes to stated purpose
- Include verification (how you tested)
- Keep under 500 lines
- Pass CI tests
- Target `master` branch

**What doesn't get merged**:
- Style-only changes
- PRs over 500 lines
- New features (openpilot is "mostly feature-complete")
- UI design changes

## Quick Reference

```bash
# Setup
tools/op.sh setup && source .venv/bin/activate

# Build
scons -u -j$(nproc)

# Test single file
pytest path/to/test.py -n0

# Lint
scripts/lint/lint.sh --fast
```

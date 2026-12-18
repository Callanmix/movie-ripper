"""
Test suite for Unified Transcode Station + Movie Ripper
=======================================================

This module contains automated tests to prevent regressions during future builds.

Directory Structure:
  tests/
  ├── __init__.py              # Test suite initialization
  ├── api/                     # API endpoint tests
  │   ├── __init__.py
  │   ├── test_worker_control.py      # Worker control API tests
  │   └── test_station_api.py         # Transcode station API tests
  ├── unit/                    # Unit tests for core functionality
  │   ├── __init__.py
  │   ├── test_queue_manager.py              # Queue manager database functions
  │   └── test_utils.py                      # Utility function tests
  └── integration/             # End-to-end workflow tests
      ├── __init__.py
      └── test_full_workflow.py    # Complete ripper workflow tests
"""

__version__ = "0.1.0"

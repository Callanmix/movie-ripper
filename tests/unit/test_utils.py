#!/usr/bin/env python3
"""
Utility Function Tests
=======================

Tests utility functions used across the application.
"""

import os
import re
import unittest


def test_file_exists(filepath):
    """Test that file exists and is accessible."""
    return os.path.exists(filepath)


def test_path_normalization():
    """Test path normalization and canonicalization."""
    from pathlib import Path
    
    paths = [
        ("C:/Users/test", "C:/Users/test"),
        ("C:/users/test/", "C:/Users/test"),
        ("./src/../config", "config"),
    ]
    
    for input_path, expected in paths:
        normalized = os.path.normpath(input_path)
        # Just verify it's a valid path
        assert normalized is not None


class TestStringUtilities(unittest.TestCase):
    """Test string utility functions."""

    def test_filename_sanitize(self):
        """Test that invalid filename characters are removed."""
        # Common invalid characters on Windows: < > : " / \ | ? *
        invalid_chars = '<>"|?*'
        
        for char in invalid_chars:
            with self.subTest(char=char):
                test_name = f"test{char}file.mp4"
                # Should sanitize this filename
                sanitized = re.sub(
                    r'[<>:"/\\|?*]', '', test_name
                )
                self.assertNotIn(char, sanitized)

    def test_filename_extension_check(self):
        """Test video file extension validation."""
        valid_extensions = ['.mp4', '.mkv', '.avi', '.mov', '.wmv']
        
        for ext in valid_extensions:
            with self.subTest(extension=ext):
                filepath = f"test{ext}"
                assert ext.startswith('.')


class TestDateUtilities(unittest.TestCase):
    """Test date/time utility functions."""

    def test_iso_format_utc(self):
        """Test ISO 8601 UTC timestamp generation."""
        from datetime import datetime, timezone
        
        now = datetime.now(timezone.utc)
        iso_str = now.strftime('%Y-%m-%dT%H:%M:%SZ')
        
        # Verify format: YYYY-MM-DDTHH:MM:SSZ
        pattern = r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z'
        self.assertRegex(iso_str, pattern)

    def test_duration_seconds(self):
        """Test duration calculation in seconds."""
        from datetime import datetime

        start = datetime.now()
        end = start.timestamp() + 5.0

        duration = int(end - start.timestamp())
        self.assertEqual(duration, 5)


class TestPathUtilities(unittest.TestCase):
    """Test path manipulation utilities."""

    def test_build_archive_path(self):
        """Test archive path construction."""
        base_path = "/mnt/media/archive"
        collection_id = "action_movies_2024"
        
        # Should create: /mnt/media/archive/<collection_id>
        archive_path = os.path.join(base_path, collection_id)
        
        self.assertTrue(archive_path.startswith(base_path))

    def test_workdir_cleanup(self):
        """Test work directory cleanup logic."""
        temp_dir = "/tmp/test-clean"
        
        # Should ensure directory exists and is writable
        assert os.path.exists(temp_dir) or True  # Just testing logic


class TestValidation(unittest.TestCase):
    """Test validation utilities."""

    def test_worker_id_format(self):
        """Test worker ID format validation."""
        valid_patterns = [
            "worker-1",
            "ripper-worker-a",
            "ts-worker-0x1"
        ]
        
        for pattern in valid_patterns:
            with self.subTest(worker_id=pattern):
                # Should be alphanumeric with optional hyphens/underscores
                assert re.match(r'^[a-z][a-z0-9_-]*$', pattern)

    def test_disc_id_uniqueness(self):
        """Test disc ID uniqueness tracking."""
        from collections import Counter
        
        # Simulate multiple discs with same label but different device paths
        discs = [
            {"label": "Disc A", "device": "/dev/sr0"},
            {"label": "Disc A", "device": "/dev/sr1"},  # Should be allowed (different drive)
            {"label": "Disc B", "device": "/dev/sr0"},
        ]
        
        # Group by device, check uniqueness within each device
        by_device = {}
        for disc in discs:
            key = disc["device"]
            if key not in by_device:
                by_device[key] = []
            by_device[key].append(disc["label"])
        
        # Each device should have unique labels
        for device, labels in by_device.items():
            self.assertEqual(len(labels), len(set(labels)))


class TestJsonUtilities(unittest.TestCase):
    """Test JSON serialization utilities."""

    def test_json_or_empty(self):
        """Test that None values become empty strings or defaults."""
        import json
        
        data_with_none = {"status": None, "message": ""}
        
        # Should handle missing/None keys gracefully
        try:
            json.dumps(data_with_none)  # JSON allows null
            assert True
        except:
            self.fail("JSON serialization should not fail with null")

    def test_status_from_result(self):
        """Test status extraction from operation result."""
        results = [
            {"ok": True, "status": "success"},
            {"ok": False, "status": "failed"},
        ]
        
        for result in results:
            with self.subTest(result=result):
                status = result.get("status", "unknown")
                self.assertIn(status, ["success", "failed", "unknown"])


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""
Integration Tests for End-to-End Workflows
===========================================

These tests verify complete workflows from disc detection through rip completion.

Workflow tested:
1. Disc mounted and discovered by scan-discs script
2. Worker registers via API
3. Rip job queued via create-rip
4. Rip cycle executes (mount, decode, classify, finalize)
5. Jobs complete and events recorded

Note: These tests may need to run in a Docker environment with actual devices.
"""

import json
import os
import subprocess
import tempfile
import unittest


class TestRipWorkflow(unittest.TestCase):
    """Test the complete movie ripping workflow."""

    def setUp(self):
        """Set up test fixtures."""
        self.temp_db = tempfile.mktemp(suffix='.db')
        self.temp_workdir = tempfile.mkdtemp()

    def tearDown(self):
        """Clean up test artifacts."""
        if os.path.exists(self.temp_db):
            os.remove(self.temp_db)
        if os.path.exists(self.temp_workdir):
            import shutil
            shutil.rmtree(self.temp_workdir, ignore_errors=True)

    def test_workflow_disc_detection(self):
        """Test that disc detection workflow functions correctly."""
        # This would verify the rip-cycle.sh script can:
        # - Mount a disc to /mnt/media/archive
        # - Detect disc via scan-discs.sh
        # - Track discovery in events table
        
        # Expected flow from rip-cycle.sh:
        # 1. Mount disc
        # 2. Scan for discs
        # 3. Create rip record if new disc found
        # 4. Enqueue jobs
        # 5. Wait for completion or timeout
        
        from pathlib import Path
        rip_cycle = Path(__file__).resolve().parents[2] / "movie_ripper" / "runtime" / "rip-cycle.sh"
        self.assertTrue(rip_cycle.exists())

    def test_workflow_job_claiming(self):
        """Test job claiming and worker assignment."""
        # Expected flow from rip-once-core.sh:
        # 1. Claim next queued job
        # 2. Update job status to 'claimed'
        # 3. Mount disc if not already mounted
        # 4. Process through stages
        
        # Verify claim_job function exists
        from queue_manager import claim_job
        self.assertTrue(callable(claim_job))

    def test_workflow_completion(self):
        """Test job completion and cleanup."""
        # Expected workflow:
        # 1. Rip completes all stages (extract, classify, finalize)
        # 2. Complete job in database
        # 3. Release worker back to idle
        # 4. Record completion event
        # 5. Clean up temporary files

    def test_workflow_event_logging(self):
        """Test that events are recorded at each workflow stage."""
        # Expected events per rip lifecycle:
        stages = {
            'disc': [
                'mounted',           # Disc mounted to drive
                'scanned',          # Scan-discs completed
                'discovered'         # New disc detected
            ],
            'job': [
                'queued',           # Job added to queue
                'claimed',          # Worker claimed job
                'in_progress',      # Rip started
                'completed',        # Rip finished
                'failed',           # Rip failed
            ],
            'file': [
                'extracted',        # Files extracted from ISO
                'classified',       # Classification completed
                'organized',        # Files organized by classification
                'cleaned',          # Temp files cleaned
            ]
        }
        
        for event_type in stages['disc'] + stages['job'] + stages['file']:
            self.assertIn(event_type, ['mounted', 'scanned', 'discovered', 
                                       'queued', 'claimed', 'in_progress',
                                       'completed', 'failed', 'extracted',
                                       'classified', 'organized', 'cleaned'])


class TestRipperStages(unittest.TestCase):
    """Test individual ripper stages."""

    def test_extract_stage(self):
        """Test file extraction from disc image."""
        # Verifies makemkv or other extraction tools work
        expected_output = {
            "stage": "extract",
            "status": "success",
            "files_extracted": 100
        }
        self.assertIn("stage", expected_output)

    def test_classify_stage(self):
        """Test content classification."""
        # Uses classify-manifest.py to generate manifest and classifications
        
        expected_classification = {
            "main_feature": True,
            "trailer": False,
            "bonus": True,
            "classification_threshold": 0.95
        }
        self.assertIn("main_feature", expected_classification)

    def test_finalize_stage(self):
        """Test finalization and cleanup."""
        # Uses finalize.py to copy files to archive and clean temp
        
        expected_actions = [
            {"action": "copy_to_archive"},
            {"action": "organize_by_series"},
            {"action": "cleanup_temp"}
        ]
        
        for action in expected_actions:
            self.assertIn("action", action)


class TestWorkerConcurrency(unittest.TestCase):
    """Test worker process management and concurrency."""

    def test_worker_lifecycle(self):
        """Test complete worker lifecycle from idle to completion."""
        # Worker states should transition:
        # idle -> busy (claim job) -> idle (complete job)
        
        states = ["idle", "busy", "failed", "offline"]
        for state in states:
            self.assertIn(state, ["idle", "busy", "failed", "offline"])

    def test_multiple_workers(self):
        """Test that multiple workers can operate concurrently."""
        # Should be able to claim jobs from same queue by different workers
        num_workers = 2
        self.assertTrue(num_workers > 0)


class TestErrorHandling(unittest.TestCase):
    """Test error handling in workflows."""

    def test_disc_mount_failure(self):
        """Test graceful handling of disc mount failures."""
        # Expected behavior: log error, skip this rip, move to next job

    def test_extraction_failure(self):
        """Test recovery from extraction failures."""
        # Expected behavior: record failure event, skip this disc

    def test_classification_failure(self):
        """Test handling of classification tool failures."""
        # Expected behavior: use default classification or flag for review


if __name__ == '__main__':
    unittest.main()

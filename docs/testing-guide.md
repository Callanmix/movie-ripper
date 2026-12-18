# Testing Guide

## Overview

This project includes a comprehensive test suite to prevent regressions during future builds and development.

## Test Categories

### Unit Tests (`tests/unit/`)

Test individual functions and modules in isolation:

- **test_queue_manager.py**: Database operations (SQLite)
  - Schema creation and table validation
  - Worker registration and heartbeat
  - Job enqueuing, claiming, releasing
  - Disc/drive management
  
- **test_utils.py**: Utility function tests
  - File path normalization
  - Filename sanitization (Windows compatibility)
  - Date/time formatting
  - Validation patterns

### API Tests (`tests/api/`)

Test HTTP endpoints of control service:

- **test_control_api.py**
  - Worker registration format validation
  - Job queue operations
  - Health check endpoints
  - Request/response structure tests

### Integration Tests (`tests/integration/`)

End-to-end workflow tests:

- **test_full_workflow.py**
  - Disc detection workflow
  - Job claiming and assignment
  - Rip completion lifecycle
  - Event logging verification
  - Worker concurrency scenarios

## Running Tests

### All Tests

```bash
python -m pytest tests/ -v
```

### Specific Categories

```bash
# Run unit tests only
python -m pytest tests/unit/ -v

# Run API tests only  
python -m pytest tests/api/ -v

# Run integration tests (requires hardware/docker)
python -m pytest tests/integration/ -v
```

### With Coverage

```bash
pip install pytest-cov
pytest --cov=src/control --cov-report=html
```

## Writing New Tests

Follow these guidelines:

1. **Isolate dependencies**: Use mocks for hardware/device interactions
2. **Test happy paths first**, then edge cases and error scenarios
3. **Use temporary files/databases** in `setUp`/`tearDown`
4. **Keep tests independent** - no shared state between tests
5. **Add docstrings** explaining what each test verifies

### Test Structure Example

```python
class TestQueueManagerInit(unittest.TestCase):
    """Test database initialization and schema creation."""
    
    def setUp(self):
        self.db_file = tempfile.mktemp(suffix='.db')
    
    def tearDown(self):
        if os.path.exists(self.db_file):
            os.remove(self.db_file)
    
    def test_init_db_creates_tables(self):
        """Test that init_db creates all required tables."""
        from queue_manager import init_db
        init_db(self.db_file)
        
        conn = connect(self.db_file)
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]
        conn.close()
        
        expected_tables = {'workers', 'drives', 'discs', ...}
        self.assertEqual(set(tables), expected_tables)
```

## Continuous Integration

Add these to your CI pipeline:

```yaml
# .github/workflows/test.yml or similar
name: Test Suite

on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    
    steps:
      - uses: actions/checkout@v3
      
      - name: Set up Python
        uses: actions/setup-python@v4
        with:
          python-version: '3.12'
      
      - name: Install dependencies
        run: |
          pip install pytest pytest-cov
      
      - name: Run tests
        run: |
          python -m pytest tests/ --cov=src/control
      
      - name: Upload coverage
        uses: codecov/codecov-action@v3
```

## Mocking Hardware

For integration tests without actual hardware:

```python
import unittest.mock as mock

def test_disc_detection_without_hardware():
    """Test disc detection logic without physical drive."""
    
    # Mock os.path.exists for device paths
    with mock.patch('os.path.exists', return_value=False):
        # Disc should be marked as not available
        from queue_manager import list_drives
        drives = json.loads(list_drives(db_path))
        self.assertEqual(len(drives), 0)
```

## Debugging Tests

Enable verbose output for failed tests:

```bash
pytest -v --tb=short

# Full traceback
pytest -vv --traceback

# Show only slow tests (>1s)
pytest --durations=1
```

## Coverage Targets

Target coverage metrics:
- Line coverage: > 80%
- Branch coverage: > 60%
- Function coverage: > 75%

## Breaking Tests

If a test breaks, check:
1. **Dependencies**: Required packages installed?
2. **Environment variables**: `.env` or `config.toml` loaded correctly?
3. **SQLite schema**: Run migration scripts before tests
4. **Mock fixtures**: Hardware mocks configured properly?

## Example: Adding New Test

When adding a new function to `src/control/queue_manager.py`:

1. Create test in `tests/unit/test_queue_manager.py`
2. Import the function under test
3. Test happy path, edge cases, and error conditions
4. Update coverage targets if needed
5. Run full test suite before committing

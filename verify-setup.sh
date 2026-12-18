#!/bin/bash
# Verification script for Worker Control API integration

echo "=== Ripper Service Setup Verification ==="
echo ""

# Check directory structure
echo "1. Checking directory structure..."
if [ -d "./system/workers" ] && [ -d "./system/pids" ]; then
    echo "   ✓ system/workers directory exists"
else
    echo "   ✗ Missing system/workers directory"
fi

if [ -f "./app/control-service.py" ]; then
    echo "   ✓ control-service.py exists in app/"
else
    echo "   ✗ control-service.py missing from app/"
fi

# Check docker-compose.yml for port 8000 exposure
echo ""
echo "2. Checking docker-compose.yml configuration..."
if grep -q "8000" docker-compose.yml; then
    echo "   ✓ Port 8000 exposed in docker-compose.yml"
else
    echo "   ✗ Port 8000 not found in docker-compose.yml"
fi

# Check Dockerfile for control service
echo ""
echo "3. Checking Dockerfile..."
if grep -q "control-service.py" Dockerfile; then
    echo "   ✓ Dockerfile references control-service.py"
else
    echo "   ✗ Dockerfile missing control-service.py reference"
fi

# Check volume mounts
echo ""
echo "4. Checking volume mounts..."
if grep -q "./system/workers:/app/workers/status" docker-compose.yml; then
    echo "   ✓ Workers status volume mounted"
else
    echo "   ✗ Workers status volume not mounted"
fi

if grep -q "./system/pids:/app/workers/pids" docker-compose.yml; then
    echo "   ✓ PIDs volume mounted"
else
    echo "   ✗ PIDs volume not mounted"
fi

echo ""
echo "=== Verification Complete ==="
echo ""
echo "Summary:"
echo "- Control API will run on port 8000 inside container"
echo "- Worker status files persist in ./system/workers"
echo "- PID tracking files persist in ./system/pids"
echo "- Frontend can control workers via HTTP API"
echo ""
echo "Next steps:"
echo "1. Run: docker-compose build"
echo "2. Run: docker-compose up -d"
echo "3. Test: curl http://localhost:8000/health"
echo "4. Test: curl http://localhost:8000/api/workers/status"

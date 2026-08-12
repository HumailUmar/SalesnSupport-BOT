"""
Simple FastAPI app to test the backend structure.
This bypasses all the complex dependencies.
"""

from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(
    title="Engine Room API",
    description="Sales & Support BOT - Backend Engine Room",
    version="1.0.0"
)

@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "message": "Welcome to the Engine Room API",
        "status": "running",
        "version": "1.0.0"
    }

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "service": "engine-room",
        "checks": {
            "api": "ok"
        }
    }

@app.get("/api/v1/test")
async def test_endpoint():
    """Test endpoint to verify API routing"""
    return {
        "message": "Test endpoint working",
        "path": "/api/v1/test"
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=5001)

"""IP address utility functions."""

from fastapi import Request

def get_client_ip(request: Request) -> str:
    """
    Extract client IP address from request.
    
    Checks headers in order:
    1. X-Forwarded-For (proxy/load balancer)
    2. X-Real-IP (nginx)
    3. Direct client connection
    
    Args:
        request: FastAPI request object
        
    Returns:
        Client IP address as string
    """
    # Check X-Forwarded-For header (supports proxy chains)
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        # Take the first IP in the chain (original client)
        return forwarded_for.split(",")[0].strip()
    
    # Check X-Real-IP header
    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip.strip()
    
    # Fall back to direct client connection
    if request.client:
        return request.client.host
    
    return "unknown"

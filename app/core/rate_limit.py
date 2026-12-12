from fastapi import HTTPException, Request, Response
from fastapi_limiter import FastAPILimiter
from fastapi_limiter.depends import RateLimiter
from redis.exceptions import NoScriptError


class ClientRateLimiter(RateLimiter):
    """Rate limit by client and route, including routes inside FastAPI routers."""

    async def __call__(self, request: Request, response: Response):
        if FastAPILimiter.redis is None:
            raise HTTPException(status_code=503, detail="Rate limiting service is unavailable")
        callback = self.callback or FastAPILimiter.http_callback
        client_host = request.client.host if request.client else "unknown"
        route = request.scope.get("route")
        route_path = getattr(route, "path", request.scope.get("path", ""))
        key = f"{FastAPILimiter.prefix}:client:{client_host}:{request.method}:{route_path}"
        try:
            pexpire = await self._check(key)
        except NoScriptError:
            FastAPILimiter.lua_sha = await FastAPILimiter.redis.script_load(FastAPILimiter.lua_script)
            pexpire = await self._check(key)
        if pexpire != 0:
            return await callback(request, response, pexpire)

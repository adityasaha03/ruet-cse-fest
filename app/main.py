import logging
from fastapi import FastAPI,Request
from fastapi.responses import JSONResponse
from .contracts import APIError
from .validation import parse
from .sequencer import SessionManager

def configure_logging():
    """Expose application telemetry in ordinary Uvicorn/container deployments."""
    logger=logging.getLogger("app")
    logger.setLevel(logging.INFO)
    if not logger.handlers and not logging.getLogger().handlers:
        handler=logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        logger.addHandler(handler)

def create_app():
    configure_logging()
    app=FastAPI(title='Night Watch'); manager=SessionManager(); app.state.manager=manager
    @app.get('/health')
    @app.head('/health', include_in_schema=False)
    async def health(): return {'status':'ok'}
    @app.post('/decide')
    async def decide(request:Request):
        try:
            raw,event=parse(await request.body()); status,body=await manager.submit(raw,event)
        except APIError as e: status,body=e.status,{'error':e.code}
        return JSONResponse(body,status_code=status)
    return app
app=create_app()

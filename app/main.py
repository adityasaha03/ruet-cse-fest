from fastapi import FastAPI,Request
from fastapi.responses import JSONResponse
from .contracts import APIError
from .validation import parse
from .sequencer import SessionManager

def create_app():
    app=FastAPI(title='Night Watch'); manager=SessionManager(); app.state.manager=manager
    @app.get('/health')
    async def health(): return {'status':'ok'}
    @app.post('/decide')
    async def decide(request:Request):
        try:
            raw,event=parse(await request.body()); status,body=await manager.submit(raw,event)
        except APIError as e: status,body=e.status,{'error':e.code}
        return JSONResponse(body,status_code=status)
    return app
app=create_app()

"""Same-origin static interface; no credentials embedded in frontend assets."""
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

WEB=Path(__file__).resolve().parent.parent/'web'
def register_web(app):
    @app.middleware('http')
    async def browser_headers(request,call_next):
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['X-Frame-Options']='DENY'
        if request.url.path=='/' or request.url.path.startswith('/web-assets/'):
            response.headers['Content-Security-Policy']="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            response.headers['Cache-Control']='no-store'
        return response
    @app.get('/',include_in_schema=False)
    def index():
        return FileResponse(WEB/'index.html',media_type='text/html')
    app.mount('/web-assets',StaticFiles(directory=WEB),name='web-assets')

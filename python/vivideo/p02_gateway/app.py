"""P02 FastAPI 应用装配、统一异常映射与静态前端托管。"""
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..p01_frontend import index_file, static_dir
from ..p09_data_access import ServiceError, StateError
from .routes_chat import router as chat_router
from .routes_feedback import router as feedback_router
from .routes_media import router as media_router
from .routes_preference import router as preference_router
from .routes_system import router as system_router


def create_app() -> FastAPI:
    application = FastAPI(title='ViVideo', version=__version__)
    application.include_router(system_router)
    application.include_router(chat_router)
    application.include_router(preference_router)
    application.include_router(feedback_router)
    application.include_router(media_router)
    application.mount('/static', StaticFiles(directory=static_dir()), name='static')

    @application.middleware('http')
    async def revalidate_frontend(request, call_next):
        response = await call_next(request)
        if request.url.path == '/' or request.url.path.startswith('/static/'):
            response.headers['Cache-Control'] = 'no-cache'
        return response

    @application.get('/')
    async def index():
        return FileResponse(index_file())

    @application.exception_handler(StateError)
    async def state_error_handler(_request, exc: StateError):
        return JSONResponse(status_code=exc.status, content={'detail': str(exc)})

    @application.exception_handler(ServiceError)
    async def service_error_handler(_request, exc: ServiceError):
        return JSONResponse(status_code=exc.status, content={'detail': str(exc)})

    return application


app = create_app()

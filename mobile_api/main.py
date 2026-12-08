from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from mobile_api.django_setup import setup_django

setup_django()

from mobile_api.routers import auth_router, conteo2027_router, conteos_router, interop_router

app = FastAPI(
    title='Inventario Hospitalario — API v1',
    description=(
        'API móvil de conteo e **interop** de lectura para otros equipos. '
        'Existencias: fisico − reservas activas (LoteAsignado surtido=False). '
        'Interop no expone lotes caducados. Auth: header `X-API-Key`.'
    ),
    version='1.1.0',
    docs_url='/docs',
    openapi_url='/openapi.json',
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)

app.include_router(auth_router.router)
app.include_router(conteos_router.router)
app.include_router(conteo2027_router.router)
app.include_router(interop_router.router)


@app.get('/health')
def health():
    return {'status': 'ok', 'service': 'mobile_api', 'interop': True}

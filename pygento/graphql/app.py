"""POST or GET /graphql, as Magento has it.

    uvicorn pygento.graphql.app:app --port 4100 --workers 4
"""
import json

from fastapi import APIRouter, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from pygento.graphql.server import GraphQL
from pygento.magento import Magento


def graphql_router(magento):
    graphql = GraphQL(magento)
    router = APIRouter()

    @router.api_route("/graphql", methods=["GET", "POST"], include_in_schema=False)
    async def answer(request: Request):
        try:
            if request.method == "POST":
                params = json.loads(await request.body())
            else:
                params = dict(request.query_params)
                params["variables"] = json.loads(params.get("variables") or "{}")
        except ValueError:
            return JSONResponse({"errors": [{"message": "The request is not JSON"}]}, 400)
        headers = request.headers
        # the library waits for the database: in a thread, so that other requests go on
        result = await run_in_threadpool(graphql.answer, params, headers.get("store"), headers.get("authorization"), headers.get("content-currency"))
        # a cache in front does not know the customer's group
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"} if headers.get("authorization") else None)

    return router


def create_app(magento):
    app = FastAPI(title="PyGento GraphQL", docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(graphql_router(magento))

    @app.get("/health")
    async def health():
        return {"ok": True}

    return app


def __getattr__(name):
    # `app` connects to the database when a server asks for it, not when a test imports this file
    if name == "app":
        globals()["app"] = create_app(Magento.connect())
        return globals()["app"]
    raise AttributeError(name)

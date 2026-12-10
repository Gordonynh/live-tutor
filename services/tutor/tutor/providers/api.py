# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/api/routers/settings.py (test-provider / fetch-models: fill "***" from the stored
# connection, never echo upstream errors), DeepTutor 1.6.15. Eight routes over ProviderHub.
"""REST ``/api/settings/*`` (docs/V04-ARCH.md §6.1). Types: ``contracts.settings``.

| method | path                                         | body → reply                         |
|--------|----------------------------------------------|--------------------------------------|
| GET    | /api/settings/providers                      | → ProviderSettings                   |
| POST   | /api/settings/connections                    | ConnectionIn → ConnectionView        |
| PUT    | /api/settings/connections/{id}               | ConnectionIn → ConnectionView        |
| DELETE | /api/settings/connections/{id}               | → 204                                |
| POST   | /api/settings/connections/{id}/detect        | → DetectResult                       |
| POST   | /api/settings/connections/{id}/test          | TrialRequest → TrialResult           |
| POST   | /api/settings/probe[?connection=<id>]        | ConnectionIn → DetectResult (unsaved form; nothing stored) |
| PUT    | /api/settings/roles                          | RolesUpdate → ProviderSettings       |

Errors: 422 validation (FastAPI); 400 a binding the role cannot use; 404 unknown connection; 409 an
environment connection (read-only). ``{"detail": "<Chinese>"}``. An upstream failure is not an HTTP
error here: ``DetectResult.status`` / ``TrialResult.code`` carry it with a 200.

``probe`` takes an optional ``connection`` query: the id of the connection being edited, whose stored
key and header values fill the form's ``"***"`` (DeepTutor's test-provider flow), but only while
the form's base URL keeps the stored scheme, host and port (FIX4 #3); a form pointed at another
host is probed without them. A ``key_env`` that is not an ``*_API_KEY`` name is a 400.

The app (``tutor.app``) only answers requests whose ``Host`` is a loopback name and refuses a
mutating ``/api/*`` request whose ``Origin`` is another site (FIX4 #3, DNS rebinding).

Voice routes (voices, preview, timing, transcribe) are in ``tutor.voice.api`` (voice builder).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from contracts import ConnectionIn, ConnectionView, DetectResult, ProviderSettings, RolesUpdate, TrialRequest, TrialResult

from .hub import ProviderHub

NOT_FOUND = "没有这个连接"


def build_settings_router(hub: ProviderHub) -> APIRouter:
    router = APIRouter(prefix="/api/settings")

    @router.get("/providers", response_model=ProviderSettings)
    async def get_providers() -> ProviderSettings:
        return hub.view()

    @router.post("/connections", response_model=ConnectionView)
    async def create_connection(body: ConnectionIn) -> ConnectionView:
        try:
            return hub.upsert(None, body)
        except ValueError as exc:  # key_env that is not an API-key variable (FIX4 #3)
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.put("/connections/{conn_id}", response_model=ConnectionView)
    async def update_connection(conn_id: str, body: ConnectionIn) -> ConnectionView:
        try:
            return hub.upsert(conn_id, body)
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except KeyError:
            raise HTTPException(status_code=404, detail=NOT_FOUND) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.delete("/connections/{conn_id}", status_code=204)
    async def delete_connection(conn_id: str) -> Response:
        try:
            hub.delete(conn_id)
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        except KeyError:
            raise HTTPException(status_code=404, detail=NOT_FOUND) from None
        return Response(status_code=204)

    @router.post("/connections/{conn_id}/detect", response_model=DetectResult)
    async def detect(conn_id: str) -> DetectResult:
        try:
            return await hub.detect(conn_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=NOT_FOUND) from None

    @router.post("/connections/{conn_id}/test", response_model=TrialResult)
    async def trial(conn_id: str, body: TrialRequest) -> TrialResult:
        try:
            return await hub.trial(conn_id, body)
        except KeyError:
            raise HTTPException(status_code=404, detail=NOT_FOUND) from None

    @router.post("/probe", response_model=DetectResult)
    async def probe(body: ConnectionIn, connection: str | None = None) -> DetectResult:
        try:
            return await hub.probe(body, connection)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    @router.put("/roles", response_model=ProviderSettings)
    async def roles(body: RolesUpdate) -> ProviderSettings:
        try:
            return hub.assign(body.assign)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None

    return router

"""WebSocket live hazard alerts (Stage 6)."""

import json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query

from app.main import manager

router = APIRouter()


@router.websocket("/alerts")
async def alerts_ws(
    websocket: WebSocket,
    client_id: str = Query("default"),
    bbox: str | None = Query(None),
):
    await manager.connect(websocket, client_id, bbox)
    try:
        while True:
            await websocket.receive_text()  # keep-alive / heartbeats
    except WebSocketDisconnect:
        manager.disconnect(websocket, client_id)

"""Authenticated operator boundary for scoped S05 MQTT commands."""

import os
import hmac
from uuid import uuid4

from fastapi import APIRouter, Body, HTTPException, Request

from configurations.constants import S05_RUN_ID
from configurations.device_registry import validate_command


class S05CommandRoutes:
    def __init__(self, transport):
        self.transport = transport
        self.router = APIRouter(prefix="/api/v1/s05")
        self.router.add_api_route("/commands/{device_id}", self.command, methods=["POST"], status_code=202)

    def command(self, device_id: str, request: Request, payload: object = Body(...)):
        expected_token = os.getenv("S05_OPERATOR_TOKEN", "")
        if not expected_token:
            raise HTTPException(status_code=503, detail="Operator control is not configured.")
        authorization = request.headers.getlist("authorization")
        parts = authorization[0].split() if len(authorization) == 1 else []
        if (len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) > 256
                or not hmac.compare_digest(parts[1], expected_token)):
            raise HTTPException(status_code=401, detail="Operator authentication is required.")
        if device_id != "CHARGER-01" or type(payload) is not dict:
            raise HTTPException(status_code=400, detail="Invalid charger command.")
        source_event_id = None
        if set(payload) == {"command", "value"}:
            command_name, value = payload["command"], payload["value"]
        elif set(payload) == {"event_id", "run_id", "device_id", "command", "role"}:
            if (payload["device_id"] != "CAR-01"
                    or type(payload["event_id"]) is not str
                    or not 1 <= len(payload["event_id"]) <= 200
                    or type(payload["run_id"]) is not str
                    or not 1 <= len(payload["run_id"]) <= 128
                    or payload["command"] != "stop charging"):
                raise HTTPException(status_code=400, detail="Invalid charger command.")
            source_event_id = payload["event_id"]
            command_name, value = "stop_charging", True
        else:
            raise HTTPException(status_code=400, detail="Invalid charger command.")
        try:
            validate_command(device_id, command_name, value)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid charger command.") from None

        command_id = str(uuid4())
        command = {
            "event_id": source_event_id or command_id,
            "command_id": command_id,
            "run_id": S05_RUN_ID,
            "device_id": device_id,
            "command": command_name,
            "value": value,
        }
        if source_event_id is not None:
            command["source_event_id"] = source_event_id
        try:
            published = self.transport.publish_s05_command(command, timeout=2)
        except Exception:
            published = False
        if not published:
            raise HTTPException(status_code=503, detail="Charger command could not be published.")
        return {
            "command_id": command_id,
            "event_id": source_event_id or command_id,
            "state": "published",
        }

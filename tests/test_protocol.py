"""Unit tests for Pydantic v2 IPC and KernelVerification contracts."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from automaton_freecad.protocol import (
    BoundingBoxMm,
    BridgeError,
    KernelVerification,
    RpcRequest,
    RpcResponse,
    WorkerHello,
)


def test_kernel_verification_roundtrip() -> None:
    kv = KernelVerification(
        valid=True,
        feature_name="Pad",
        feature_state=["Up-to-date"],
        volume_mm3=60000.0,
        surface_area_mm2=9400.0,
        bounding_box_mm=BoundingBoxMm(
            x_min=0.0, y_min=0.0, z_min=0.0, x_max=50.0, y_max=40.0, z_max=30.0
        ),
        recompute_errors=[],
    )
    payload = kv.model_dump_json()
    parsed = KernelVerification.model_validate_json(payload)
    assert parsed == kv


def test_kernel_verification_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        KernelVerification.model_validate({"valid": True, "unexpected": 123})


def test_rpc_request_and_response_error_envelope() -> None:
    req = RpcRequest(id=7, method="ping", params={})
    assert '"method":"ping"' in req.model_dump_json()

    resp = RpcResponse.model_validate_json(
        '{"id": 7, "error": {"type": "ValueError", "message": "bad dims", "traceback": "tb"}}'
    )
    assert resp.id == 7
    assert resp.error is not None
    assert resp.error.type == "ValueError"
    assert resp.error.message == "bad dims"


def test_worker_hello_ignores_future_metadata() -> None:
    hello = WorkerHello.model_validate(
        {
            "type": "hello",
            "token": "abc",
            "freecad_version": "26.3.0.20261203",
            "python_version": "3.13.18",
            "workbenches": {"Part": True},
            "future_field": "ignored",
        }
    )
    assert hello.freecad_version == "26.3.0.20261203"
    assert hello.workbenches["Part"] is True


def test_bridge_error_carries_remote_details() -> None:
    err = BridgeError("boom", error_type="RuntimeError", remote_traceback="trace")
    assert str(err) == "boom"
    assert err.error_type == "RuntimeError"
    assert err.remote_traceback == "trace"

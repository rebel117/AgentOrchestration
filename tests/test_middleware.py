import sys
import os
import importlib.util

# Load middleware module directly to avoid circular imports via __init__.py
spec = importlib.util.spec_from_file_location(
    "middleware", os.path.join(os.path.dirname(__file__), "..", "src", "api", "middleware.py")
)
middleware_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(middleware_mod)
UploadMiddleware = middleware_mod.UploadMiddleware

import pytest
from unittest.mock import AsyncMock, MagicMock
from starlette.responses import Response


@pytest.fixture
def upload_middleware():
    app = MagicMock()
    return UploadMiddleware(app)


def make_request(content_type=None, content_length=None):
    """Helper to create a mock request."""
    request = MagicMock()
    request.headers = {}
    if content_type is not None:
        request.headers["content-type"] = content_type
    if content_length is not None:
        request.headers["content-length"] = content_length
    request.url = MagicMock()
    request.url.path = "/api/v2/upload"
    return request


class TestUploadMiddleware:
    @pytest.mark.asyncio
    async def test_missing_boundary_rejected(self, upload_middleware):
        request = make_request(content_type="multipart/form-data")
        call_next = AsyncMock()

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 400
        assert "boundary" in response.body.decode().lower()
        call_next.assert_not_called()

    @pytest.mark.asyncio
    async def test_empty_boundary_rejected(self, upload_middleware):
        request = make_request(content_type="multipart/form-data; boundary=")
        call_next = AsyncMock()

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 400
        call_next.assert_not_called()

    @pytest.mark.asyncio
    async def test_oversized_boundary_rejected(self, upload_middleware):
        long_boundary = "x" * 71
        request = make_request(content_type=f"multipart/form-data; boundary={long_boundary}")
        call_next = AsyncMock()

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 400
        call_next.assert_not_called()

    @pytest.mark.asyncio
    async def test_oversized_upload_rejected(self, upload_middleware):
        request = make_request(
            content_type="multipart/form-data; boundary=testboundary",
            content_length=str(200 * 1024 * 1024),
        )
        call_next = AsyncMock()

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 413
        call_next.assert_not_called()

    @pytest.mark.asyncio
    async def test_valid_boundary_passes_through(self, upload_middleware):
        request = make_request(
            content_type="multipart/form-data; boundary=testboundary",
            content_length="1024",
        )
        expected_response = Response(status_code=200, content="ok")
        call_next = AsyncMock(return_value=expected_response)

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 200
        call_next.assert_called_once()

    @pytest.mark.asyncio
    async def test_non_multipart_passes_through(self, upload_middleware):
        request = make_request(content_type="application/json")
        expected_response = Response(status_code=200, content="ok")
        call_next = AsyncMock(return_value=expected_response)

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 200
        call_next.assert_called_once()

    @pytest.mark.asyncio
    async def test_no_content_type_passes_through(self, upload_middleware):
        request = make_request()
        expected_response = Response(status_code=200, content="ok")
        call_next = AsyncMock(return_value=expected_response)

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 200
        call_next.assert_called_once()

    @pytest.mark.asyncio
    async def test_invalid_content_length_rejected(self, upload_middleware):
        request = make_request(
            content_type="multipart/form-data; boundary=testboundary",
            content_length="not-a-number",
        )
        call_next = AsyncMock()

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 400
        call_next.assert_not_called()

    @pytest.mark.asyncio
    async def test_valid_boundary_without_content_length(self, upload_middleware):
        request = make_request(content_type="multipart/form-data; boundary=abc123")
        expected_response = Response(status_code=200, content="ok")
        call_next = AsyncMock(return_value=expected_response)

        response = await upload_middleware.dispatch(request, call_next)
        assert response.status_code == 200
        call_next.assert_called_once()

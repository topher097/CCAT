"""AI diagnostics routes (admin only).

The AI settings screen needs two live checks against the opencode
server the pipeline drives: the list of models the server offers (with
the free ones marked), and one round-trip prompt test against a chosen
model.  Both go through the same opencode SDK the screening pipeline
uses, pointed at ``OPENCODE_BASE_URL``.
"""

import asyncio
import logging
import os
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ccat.api.auth import AuthUser, require_csrf, require_roles
from ccat.api.errors import ApiError

logger = logging.getLogger("ccat.api")

router = APIRouter(
    prefix="/ai",
    tags=["ai"],
    dependencies=[Depends(require_roles("admin"))],
)

#: Prompt sent when the tester leaves the text empty.
DEFAULT_TEST_PROMPT = "Reply with exactly one word: OK"


def _opencode_client() -> Any:
    """Open one opencode SDK client against the configured server.

    Returns:
        A sync opencode client usable as a context manager.

    Raises:
        ApiError: 503 when no opencode server URL is configured; the
            API process does not start an embedded server the way the
            screening pipeline does.
    """
    from opencode import Opencode

    if not os.environ.get("OPENCODE_BASE_URL"):
        raise ApiError(
            503,
            "opencode_unavailable",
            "OPENCODE_BASE_URL is not set; this server has no opencode "
            "server to talk to",
        )
    return Opencode()


async def _run_blocking(call: Any) -> Any:
    """Run one blocking opencode SDK call, mapping failures to ApiError.

    Args:
        call: Zero-argument callable performing the SDK work.

    Returns:
        Whatever the callable returned.

    Raises:
        ApiError: 502 when the opencode server call fails.
    """
    try:
        return await asyncio.to_thread(call)
    except ApiError:
        raise
    except Exception as error:
        logger.warning("opencode server call failed: %s", error)
        raise ApiError(
            502,
            "opencode_error",
            f"the opencode server request failed: {error}",
        ) from error


@router.get("/models")
async def list_models(
    _admin: AuthUser = Depends(require_roles("admin")),
) -> dict[str, Any]:
    """List the models the opencode server offers, free ones marked.

    A model counts as free when every cost tier prices input and output
    at zero.

    Args:
        _admin: Admin guard.

    Returns:
        ``{"models": [{id, name, provider, free, enabled}, ...]}``
        sorted by id.

    Raises:
        ApiError: 503 without a configured server; 502 when the server
            cannot be reached.
    """

    def _fetch() -> list[dict[str, Any]]:
        with _opencode_client() as client:
            response = client.model.list()
        models = [
            {
                "id": f"{info.provider_id}/{info.model_id}",
                "name": info.name,
                "provider": info.provider_id,
                "free": all(
                    cost.input == 0 and cost.output == 0 for cost in info.cost
                ),
                "enabled": info.enabled,
            }
            for info in response.data
        ]
        models.sort(key=lambda entry: entry["id"])
        return models

    return {"models": await _run_blocking(_fetch)}


class TestPromptBody(BaseModel):
    """Body of the prompt test request."""

    model: str
    prompt: str = DEFAULT_TEST_PROMPT


@router.post("/test")
async def test_prompt(
    body: TestPromptBody,
    _admin: AuthUser = Depends(require_roles("admin")),
    _csrf: None = Depends(require_csrf),
) -> dict[str, Any]:
    """Send one test prompt to one model and return the reply.

    Args:
        body: The model reference (``provider/model``) and the prompt.
        _admin: Admin guard.
        _csrf: CSRF guard.

    Returns:
        ``{"model": ..., "prompt": ..., "reply": ...}``.

    Raises:
        ApiError: 422 on a malformed model reference; 503 without a
            configured server; 502 when the server or model fails.
    """
    provider_id, separator, model_id = body.model.partition("/")
    if not separator or not provider_id or not model_id:
        raise ApiError(
            422,
            "invalid_model",
            "model must be a 'provider/model' reference",
        )

    def _send() -> str:
        from opencode.types import ModelRef

        with _opencode_client() as client:
            session = client.session.create(
                model=ModelRef(id=model_id, provider_id=provider_id)
            )
            return client.session.generate(session.id, prompt=body.prompt).text

    reply = await _run_blocking(_send)
    return {"model": body.model, "prompt": body.prompt, "reply": reply}


__all__ = ["router"]

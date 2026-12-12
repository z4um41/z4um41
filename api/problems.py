"""Content-free operational failures and RFC 9457 responses."""
from http import HTTPStatus
import json
import sys
from datetime import datetime, timezone

from typing import Literal
from pydantic import BaseModel
from starlette.responses import JSONResponse


class FitAttempt(BaseModel):
    route: str
    unfit: Literal['overflow', 'no_profile', 'unrenderable']
    fit: dict | None = None


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    instance: str
    call_id: int | None = None
    attempts: list[FitAttempt] | None = None


class Failure(Exception):
    def __init__(self, status, code, detail, *, cause=None, call_id=None, attempts=None):
        self.status, self.code, self.detail, self.cause = status, code, detail, cause
        self.call_id, self.attempts = call_id, attempts


def event(code, *, status, actor=None, call_id=None, work_ref=None):
    print('zaum.api ' + json.dumps({'event': code, 'status': status, 'actor': actor,
          'at': datetime.now(timezone.utc).isoformat(),
          **({'call_id': call_id} if call_id is not None else {}),
          **({'work_ref': work_ref} if work_ref is not None else {})}), file=sys.stderr, flush=True)


def response(request, failure):
    # Never include the query, raw validation input, provider body or traceback.
    body = Problem(type='urn:zaum:problem:' + failure.code,
                   title=HTTPStatus(failure.status).phrase, status=failure.status,
                   detail=failure.detail, instance=request.url.path,
                   call_id=failure.call_id, attempts=failure.attempts)
    return JSONResponse(body.model_dump(exclude_none=True), status_code=failure.status,
                        media_type='application/problem+json')

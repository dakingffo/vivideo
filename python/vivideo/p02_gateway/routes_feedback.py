"""P02 反馈管理路由：明确视频反馈（like/dislike/null）与有效观看记录。"""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..p06_feedback import FeedbackService
from .zmq_client import Space

router = APIRouter(prefix='/api/spaces/{space_id}')


class VideoFeedback(BaseModel):
    kind: Literal['like', 'dislike'] | None
    session_id: UUID | None = None


class WatchInput(BaseModel):
    event_id: UUID
    video_id: Annotated[str, Field(min_length=1, max_length=100)]
    session_id: UUID | None = None
    watched_seconds: Annotated[float, Field(gt=0, le=604800, allow_inf_nan=False)]
    duration_seconds: Annotated[float, Field(gt=0, le=604800, allow_inf_nan=False)]


@router.get('/video-feedback')
def list_feedback(space_id: Space):
    return {'items': FeedbackService.list_feedback(space_id)}


@router.put('/videos/{video_id}/feedback')
def set_feedback(
    space_id: Space,
    video_id: Annotated[str, Field(min_length=1, max_length=100)],
    request: VideoFeedback,
):
    return FeedbackService.set_feedback(
        space_id,
        video_id,
        request.kind,
        str(request.session_id) if request.session_id else None,
    )


@router.post('/watch-events')
def record_watch(space_id: Space, request: WatchInput):
    return FeedbackService.record_watch(
        space_id,
        str(request.event_id),
        request.video_id,
        str(request.session_id) if request.session_id else None,
        request.watched_seconds,
        request.duration_seconds,
    )


@router.get('/watch-events')
def list_watch_events(space_id: Space):
    return {'events': FeedbackService.list_watch_events(space_id)}

"""P02 ZeroMQ 客户端封装与公共请求/响应模型。"""
import asyncio
import os
from typing import Literal
from uuid import UUID, uuid4

import zmq
import zmq.asyncio
from fastapi import HTTPException
from pydantic import BaseModel, Field

Space = Literal['learning', 'roaming']


def zmq_mode() -> str:
    return os.getenv('VIVIDEO_MODE', 'zmq')


def zmq_endpoint() -> str:
    return os.getenv('VIVIDEO_ZMQ_ENDPOINT', 'tcp://127.0.0.1:5555')


async def worker_request(payload: dict, timeout: float = 180.0) -> dict:
    context = zmq.asyncio.Context.instance()
    socket = context.socket(zmq.REQ)
    socket.setsockopt(zmq.LINGER, 0)
    socket.connect(zmq_endpoint())
    try:
        await socket.send_json(payload)
        result = await asyncio.wait_for(socket.recv_json(), timeout=timeout)
        if not isinstance(result, dict):
            raise HTTPException(502, '后端响应格式不正确')
        if result.get('error'):
            status = result.get('status_code', 502)
            raise HTTPException(status if status in (404, 409, 422, 502, 503, 504) else 502, result['error'])
        return result
    except asyncio.TimeoutError as exc:
        raise HTTPException(504, '后端暂未响应，请确认 Worker 已启动，稍后重试。') from exc
    except zmq.ZMQError as exc:
        raise HTTPException(502, '无法连接对话后端') from exc
    finally:
        socket.close()


class ChatRequest(BaseModel):
    space_id: Space = 'learning'
    session_id: UUID | None = None
    request_id: UUID = Field(default_factory=uuid4)
    message: str = Field(min_length=1, max_length=4000)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=50)
    preferences: list[str] = Field(default_factory=list, max_length=30)
    personalized: bool = True
    expected_need_version: int | None = Field(default=None, ge=0, strict=True)

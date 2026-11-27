"""P02 媒体与收藏路由：链接导入、本地流/Range读取、缓存配额、任务队列、收藏分页及空间 SSE。"""
import asyncio
import json
import re
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ..p04_recommendation import publish_ready_recommendations
from ..p07_media import (
    MediaService,
    metadata as remote_metadata,
    open_asset,
    playback as remote_playback,
    public_metadata,
)
from ..p09_data_access import StateError, database, repositories as repo
from .zmq_client import Space

router = APIRouter()


class ImportVideo(BaseModel):
    url: Annotated[str, Field(min_length=1, max_length=2000)]
    pinned: bool = False


class PinInput(BaseModel):
    pinned: bool


class QuotaInput(BaseModel):
    quota_bytes: Annotated[int, Field(gt=0, le=10 * 1024**4)]


class CollectionInput(BaseModel):
    collected: bool


@router.get('/api/spaces/{space_id}/videos')
def list_videos(space_id: Space, query: Annotated[str, Field(max_length=300)] = ''):
    with database(space_id) as db:
        rows = db.execute(
            "SELECT * FROM videos WHERE instr(lower(url||' '||query), lower(?))>0 ORDER BY created DESC LIMIT 100",
            (query,),
        ).fetchall()
        return {'videos': [dict(r) for r in rows]}


@router.get('/api/spaces/{space_id}/videos/{video_id}/metadata')
async def video_metadata(space_id: Space, video_id: str):
    with database(space_id) as db:
        video = db.execute('SELECT * FROM videos WHERE id=?', (video_id,)).fetchone()
        if video is None:
            raise StateError('视频不在当前空间中', 404)
    if MediaService.enabled():
        asset = MediaService.ready_asset(space_id, video_id)
        return {
            'thumbnail_url': f'/api/spaces/{space_id}/local-videos/{video_id}/cover',
            'duration_seconds': asset['duration'],
            'provider': 'local',
        }
    return public_metadata(await remote_metadata(video['url']))


@router.get('/api/spaces/{space_id}/videos/{video_id}/playback')
async def video_playback(space_id: Space, video_id: str):
    with database(space_id) as db:
        video = db.execute('SELECT * FROM videos WHERE id=?', (video_id,)).fetchone()
        if video is None:
            raise StateError('视频不在当前空间中', 404)
    if MediaService.enabled():
        asset = MediaService.ready_asset(space_id, video_id, touch=True)
        return {
            'kind': 'native',
            'provider': 'local',
            'tracking_supported': True,
            'duration_seconds': asset['duration'],
            'stream_url': f'/api/spaces/{space_id}/videos/{video_id}/stream',
            'thumbnail_url': f'/api/spaces/{space_id}/local-videos/{video_id}/cover',
            'subtitles_url': f'/api/spaces/{space_id}/local-videos/{video_id}/subtitles' if asset['subtitle_path'] else None,
        }
    return await remote_playback(video['url'])


@router.get('/api/spaces/{space_id}/collections')
def list_collections(space_id: Space, limit: Annotated[int, Field(ge=1, le=100)] = 20, cursor: str | None = None):
    return MediaService.list_collections(space_id, limit=limit, cursor=cursor)


@router.put('/api/spaces/{space_id}/collections/{video_id}')
def set_collection(space_id: Space, video_id: str, request: CollectionInput):
    return MediaService.set_collection(space_id, video_id, request.collected)


@router.post('/api/spaces/{space_id}/local-videos', status_code=202)
def import_video(space_id: Space, request: ImportVideo):
    return MediaService.import_video(space_id, request.url, request.pinned)


@router.get('/api/spaces/{space_id}/local-videos')
def local_videos(space_id: Space, query: str = '', ready_only: bool = True):
    return {'videos': MediaService.query_videos(space_id, query[:300], ready_only=ready_only, limit=20)}


@router.get('/api/spaces/{space_id}/welcome-videos')
def welcome_videos(space_id: Space):
    return {'videos': MediaService.welcome_videos(space_id)}


@router.get('/api/spaces/{space_id}/download-jobs')
def list_jobs(space_id: Space, limit: Annotated[int, Field(ge=1, le=100)] = 20, cursor: str | None = None):
    return MediaService.list_download_jobs(space_id, limit=limit, cursor=cursor)


@router.post('/api/spaces/{space_id}/download-jobs/{job_id}/retry')
def retry_job(space_id: Space, job_id: UUID):
    return MediaService.retry_download_job(space_id, str(job_id))


@router.post('/api/spaces/{space_id}/download-jobs/{job_id}/cancel')
def cancel_job(space_id: Space, job_id: UUID):
    return MediaService.cancel_download_job(space_id, str(job_id))


@router.get('/api/spaces/{space_id}/cache')
def get_cache(space_id: Space):
    return MediaService.cache_status(space_id)


@router.put('/api/spaces/{space_id}/cache/settings')
def update_cache_settings(space_id: Space, request: QuotaInput):
    return MediaService.set_quota(space_id, request.quota_bytes)


@router.put('/api/spaces/{space_id}/videos/{video_id}/pin')
def pin_video(space_id: Space, video_id: str, request: PinInput):
    return MediaService.set_pin(space_id, video_id, request.pinned)


@router.delete('/api/spaces/{space_id}/videos/{video_id}/cache')
def clear_video_cache(space_id: Space, video_id: str):
    return MediaService.clear_cache(space_id, video_id)


@router.post('/api/spaces/{space_id}/local-videos/{video_id}/lease', status_code=204)
def renew_lease(space_id: Space, video_id: str):
    MediaService.ready_asset(space_id, video_id, touch=True)


def _serve_local_resource(space_id: str, video_id: str, resource: str, request: Request):
    fields = {
        'stream': ('relative_path', 'video/mp4'),
        'cover': ('thumbnail_path', 'image/webp'),
        'subtitles': ('subtitle_path', 'text/vtt'),
    }
    if resource not in fields:
        raise StateError('文件不存在', 404)
    if resource == 'stream':
        byte_range = request.headers.get('range')
        if byte_range and not re.fullmatch(r'bytes=(?:\d+-\d*|-\d+)', byte_range):
            raise StateError('不支持的 Range 请求', 416)
    field, content_type = fields[resource]
    row = MediaService.ready_asset(space_id, video_id, touch=resource == 'stream')
    path = MediaService.asset_path(space_id, row[field])
    headers = {'Cache-Control': 'private, no-cache', 'X-Content-Type-Options': 'nosniff'}
    return FileResponse(path, media_type=content_type, headers=headers)


@router.api_route('/api/spaces/{space_id}/videos/{video_id}/stream', methods=['GET', 'HEAD'])
def stream_video(space_id: Space, video_id: str, request: Request):
    return _serve_local_resource(space_id, video_id, 'stream', request)


@router.api_route('/api/spaces/{space_id}/local-videos/{video_id}/{resource}', methods=['GET', 'HEAD'])
def local_resource(space_id: Space, video_id: str, resource: str, request: Request):
    return _serve_local_resource(space_id, video_id, resource, request)


def _space_events_snapshot(space_id: str, session_id: str | None) -> dict:
    if session_id:
        data = MediaService.session_preparation(space_id, session_id, publisher=publish_ready_recommendations)
        plan = data.get('preparation')
        return {
            'type': 'MediaReady' if plan and any(c['state'] == 'ready' for c in plan.get('candidates', [])) else 'preparation',
            'space_id': space_id,
            'session_id': session_id,
            'request_id': None,
            'generation': None,
            'plan_id': plan['id'] if plan else None,
            'video_id': None,
            'status': plan['status'] if plan else None,
            'revision': plan['revision'] if plan else 0,
            **data,
        }
    with database(space_id) as db:
        db.execute('BEGIN')
        plan = db.execute(
            "SELECT * FROM preparations WHERE status IN ('active', 'completed', 'failed') ORDER BY created DESC LIMIT 1"
        ).fetchone()
        latest_job = db.execute('SELECT id, kind, target, status, updated FROM download_jobs ORDER BY updated DESC LIMIT 1').fetchone()
        return {
            'type': 'preparation',
            'space_id': space_id,
            'session_id': plan['session_id'] if plan else None,
            'request_id': plan['request_id'] if plan else None,
            'generation': plan['generation'] if plan else None,
            'plan_id': plan['id'] if plan else None,
            'video_id': latest_job['target'] if latest_job and latest_job['kind'] == 'download' else None,
            'status': plan['status'] if plan else None,
            'revision': plan['revision'] if plan else 0,
        }


@router.get('/api/spaces/{space_id}/events')
async def space_events(space_id: Space, request: Request, session_id: UUID | None = None):
    sid = str(session_id) if session_id else None
    if sid:
        MediaService.session_preparation(space_id, sid, publisher=publish_ready_recommendations)

    async def stream():
        previous = None
        last_sent = 0.0
        while not await request.is_disconnected():
            try:
                data = await asyncio.to_thread(_space_events_snapshot, space_id, sid)
            except StateError:
                yield 'event: deleted\ndata: {}\n\n'
                return
            encoded = json.dumps(data, ensure_ascii=False)
            if encoded != previous:
                yield 'event: preparation\ndata: ' + encoded + '\n\n'
                previous = encoded
                last_sent = time.monotonic()
            elif time.monotonic() - last_sent > 15:
                yield ': keepalive\n\n'
                last_sent = time.monotonic()
            await asyncio.sleep(1)

    return StreamingResponse(
        stream(),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )


@router.get('/api/media/thumbnails/{token}')
async def proxy_thumbnail(token: str):
    client, upstream = await open_asset(token, 'thumbnail')
    try:
        mime = upstream.headers.get('content-type', '').split(';')[0].lower()
        if mime not in ('image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/avif') or upstream.status_code != 200:
            raise HTTPException(502, '无法读取视频封面')
        chunks = []
        size = 0
        async for chunk in upstream.aiter_bytes():
            size += len(chunk)
            if size > 5 * 1024 * 1024:
                raise HTTPException(502, '视频封面过大')
            chunks.append(chunk)
        return Response(
            b''.join(chunks),
            media_type=mime,
            headers={'Cache-Control': 'public,max-age=3600', 'X-Content-Type-Options': 'nosniff'},
        )
    finally:
        await upstream.aclose()
        await client.aclose()


@router.api_route('/api/media/streams/{token}', methods=['GET', 'HEAD'])
async def proxy_stream(token: str, request: Request):
    byte_range = request.headers.get('range')
    if byte_range and not re.fullmatch(r'bytes=(?:\d+-\d*|-\d+)', byte_range):
        raise HTTPException(416, '不支持的 Range 请求')
    client, upstream = await open_asset(token, 'stream', {'Range': byte_range} if byte_range else None, request.method)
    headers = {key: value for key, value in upstream.headers.items() if key in ('content-length', 'content-range', 'accept-ranges')}
    headers.update({'Cache-Control': 'private,no-store', 'X-Content-Type-Options': 'nosniff'})
    mime = upstream.headers.get('content-type', 'video/mp4').split(';')[0]
    if upstream.status_code != 416 and mime not in ('video/mp4', 'application/octet-stream'):
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(502, '平台未提供可播放的 MP4')

    async def close():
        await upstream.aclose()
        await client.aclose()

    async def chunks():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await close()

    if request.method == 'HEAD':
        await close()
        return Response(status_code=upstream.status_code, headers=headers, media_type=mime)
    return StreamingResponse(
        chunks(),
        status_code=upstream.status_code,
        headers=headers,
        media_type='video/mp4',
        background=BackgroundTask(close),
    )

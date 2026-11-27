"""视频来源规范化、联网搜索、公共媒体描述与 Bilibili 专用接口解析。"""
import asyncio
import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from uuid import uuid4

import httpx

from ..p09_data_access import StateError

HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.bilibili.com/', 'Accept-Encoding': 'identity'}
BILI_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    'Referer': 'https://www.bilibili.com/',
    'Origin': 'https://www.bilibili.com',
}
IMAGE_HOSTS = ('hdslb.com', 'ytimg.com', 'vimeocdn.com')
STREAM_HOSTS = ('bilivideo.com', 'bilivideo.cn')
CACHE_SECONDS = 6 * 3600


class SearchError(Exception):
    pass


class SourceError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


def canonical_video_url(raw: str | None) -> str | None:
    if not isinstance(raw, str) or len(raw) > 2000:
        return None
    try:
        url = urlsplit(raw)
        if url.scheme not in ('http', 'https') or url.username or url.password or url.port not in (None, 80, 443):
            return None
        host = (url.hostname or '').lower()
        if host in ('www.bilibili.com', 'bilibili.com'):
            match = re.fullmatch(r'/video/(BV[0-9A-Za-z]+|av[0-9]+)/?', url.path)
            if match:
                return 'https://www.bilibili.com/video/' + match[1]
        video_id = None
        if host in ('www.youtube.com', 'youtube.com', 'm.youtube.com'):
            if url.path == '/watch':
                video_id = parse_qs(url.query).get('v', [''])[0]
            elif url.path.startswith('/shorts/'):
                parts = url.path.split('/')
                video_id = parts[2] if len(parts) > 2 else None
        elif host == 'youtu.be':
            video_id = url.path.strip('/')
        if video_id and re.fullmatch(r'[\w-]{11}', video_id, flags=re.ASCII):
            return 'https://www.youtube.com/watch?v=' + video_id
        if host in ('vimeo.com', 'www.vimeo.com') and re.fullmatch(r'/[0-9]+/?', url.path):
            return 'https://vimeo.com/' + url.path.strip('/')
    except ValueError:
        pass
    return None


def video_id_for_url(canonical_url: str) -> str:
    return 'video_' + sha256(canonical_url.encode('utf-8')).hexdigest()[:24]


async def search_videos(query: str, limit: int = 6) -> list[dict[str, Any]]:
    query = query.strip()
    if not query or len(query) > 300:
        raise SearchError('搜索词需要在 1 到 300 字之间')
    limit = max(1, min(limit, 10))
    provider = os.environ.get('VIVIDEO_SEARCH_PROVIDER', 'ddgs')
    search_query = query + ' (site:bilibili.com/video/ OR site:youtube.com/watch OR site:vimeo.com)'
    try:
        if provider == 'tavily':
            key = os.environ.get('TAVILY_API_KEY', '')
            if not key:
                raise SearchError('搜索服务缺少 TAVILY_API_KEY')
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(
                    'https://api.tavily.com/search',
                    headers={'Authorization': 'Bearer ' + key},
                    json={'query': search_query, 'max_results': limit * 2, 'include_answer': False, 'include_raw_content': False},
                )
                response.raise_for_status()
                rows = response.json()['results']
        elif provider == 'searxng':
            base = os.environ.get('SEARXNG_URL', '').rstrip('/')
            if not base:
                raise SearchError('搜索服务缺少 SEARXNG_URL')
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get(base + '/search', params={'q': search_query, 'format': 'json'})
                response.raise_for_status()
                rows = response.json()['results']
        elif provider == 'ddgs':
            def run():
                from ddgs import DDGS
                return list(DDGS(timeout=15).text(search_query, max_results=limit * 2))

            rows = await asyncio.wait_for(asyncio.to_thread(run), timeout=22)
        else:
            raise SearchError('未知的搜索服务配置')
    except SearchError:
        raise
    except Exception as exc:
        raise SearchError('网络搜索暂不可用，请稍后重试；不得编造视频链接') from exc
    results, seen = [], set()
    for row in rows:
        url = canonical_video_url(row.get('url') or row.get('href'))
        if not url or url in seen:
            continue
        seen.add(url)
        results.append({
            'id': video_id_for_url(url),
            'url': url,
            'title': str(row.get('title') or url)[:300],
            'summary': str(row.get('content') or row.get('body') or '')[:1000],
            'query': query,
        })
        if len(results) >= limit:
            break
    return results


@dataclass
class Asset:
    url: str
    expires: float
    kind: str


assets: OrderedDict[str, Asset] = OrderedDict()
metadata_cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()
metadata_tasks: dict[str, asyncio.Task] = {}


def allowed_asset(url: str | None, kind: str) -> bool:
    try:
        value = urlsplit(url or '')
        hosts = IMAGE_HOSTS if kind == 'thumbnail' else STREAM_HOSTS
        host = value.hostname or ''
        return (
            value.scheme == 'https'
            and not value.username
            and not value.password
            and value.port in (None, 443)
            and any(host == base or host.endswith('.' + base) for base in hosts)
        )
    except (TypeError, ValueError):
        return False


def asset_url(url: str | None, kind: str, ttl: int = CACHE_SECONDS) -> str | None:
    if isinstance(url, str) and url.startswith('//'):
        url = 'https:' + url
    if isinstance(url, str) and url.startswith('http://'):
        url = 'https://' + url[7:]
    if not allowed_asset(url, kind):
        return None
    token = str(uuid4())
    assets[token] = Asset(url, time.monotonic() + ttl, kind)
    while len(assets) > 2048:
        assets.popitem(last=False)
    return f'/api/media/{kind}s/{token}'


def descriptor(url: str) -> dict[str, Any]:
    canonical = canonical_video_url(url)
    if canonical is None:
        raise StateError('不支持的视频链接', 422)
    parsed = urlsplit(canonical)
    if parsed.hostname and 'bilibili.com' in parsed.hostname:
        vid = parsed.path.split('/')[-1]
        query = {'bvid': vid} if vid.startswith('BV') else {'aid': vid[2:]}
        return {
            'provider': 'bilibili',
            'platform_id': vid,
            'source_url': canonical,
            'embed_url': 'https://player.bilibili.com/player.html?' + urlencode({**query, 'autoplay': 0, 'poster': 1, 'danmaku': 0}),
            'thumbnail_url': None,
            'duration_seconds': None,
            'tracking_supported': False,
        }
    if parsed.hostname == 'www.youtube.com':
        vid = parse_qs(parsed.query)['v'][0]
        return {
            'provider': 'youtube',
            'platform_id': vid,
            'source_url': canonical,
            'embed_url': f'https://www.youtube.com/embed/{vid}?enablejsapi=1&playsinline=1',
            'thumbnail_url': asset_url(f'https://i.ytimg.com/vi/{vid}/hqdefault.jpg', 'thumbnail'),
            'duration_seconds': None,
            'tracking_supported': True,
        }
    vid = parsed.path.strip('/')
    return {
        'provider': 'vimeo',
        'platform_id': vid,
        'source_url': canonical,
        'embed_url': f'https://player.vimeo.com/video/{vid}?playsinline=1',
        'thumbnail_url': None,
        'duration_seconds': None,
        'tracking_supported': True,
    }


class OpenGraphParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.image = None

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        if tag == 'meta' and (attrs_dict.get('property') or attrs_dict.get('name')) in ('og:image', 'twitter:image'):
            self.image = attrs_dict.get('content')


def positive_duration(value) -> float | None:
    try:
        number = float(value)
        return number if 0 < number < 604800 else None
    except (ValueError, TypeError):
        return None


async def fetch_metadata(url: str) -> dict[str, Any]:
    result = descriptor(url)
    async with httpx.AsyncClient(timeout=6, headers=HEADERS) as client:
        if result['provider'] == 'bilibili':
            vid = result['platform_id']
            params = {'bvid': vid} if vid.startswith('BV') else {'aid': vid[2:]}
            try:
                response = await client.get('https://api.bilibili.com/x/web-interface/view', params=params)
                response.raise_for_status()
                data = response.json()
                if data.get('code') != 0:
                    raise ValueError('unavailable')
                info = data['data']
                result['thumbnail_url'] = asset_url(info.get('pic', ''), 'thumbnail')
                pages = info.get('pages') or []
                result['duration_seconds'] = positive_duration(pages[0].get('duration') if pages else info.get('duration'))
                result['_cid'] = info.get('cid')
                result['_aid'] = info.get('aid')
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                try:
                    response = await client.get(result['source_url'])
                    response.raise_for_status()
                    parser = OpenGraphParser()
                    parser.feed(response.text[:1_000_000])
                    if parser.image:
                        result['thumbnail_url'] = asset_url(parser.image, 'thumbnail')
                except (httpx.HTTPError, ValueError):
                    pass
        elif result['provider'] == 'vimeo':
            try:
                response = await client.get('https://vimeo.com/api/oembed.json', params={'url': result['source_url'], 'maxwidth': 640})
                response.raise_for_status()
                data = response.json()
                result['thumbnail_url'] = asset_url(data.get('thumbnail_url', ''), 'thumbnail')
                result['duration_seconds'] = positive_duration(data.get('duration'))
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                pass
    return result


async def metadata(url: str) -> dict[str, Any]:
    canonical = canonical_video_url(url)
    if canonical is None:
        raise StateError('不支持的视频链接', 422)
    cached = metadata_cache.get(canonical)
    if cached and cached[0] > time.monotonic():
        poster = cached[1].get('thumbnail_url')
        asset = assets.get(poster.rsplit('/', 1)[-1]) if poster else None
        if not poster or (asset and asset.expires > time.monotonic()):
            metadata_cache.move_to_end(canonical)
            return dict(cached[1])
    task = metadata_tasks.get(canonical)
    if task is None:
        task = asyncio.create_task(fetch_metadata(canonical))
        metadata_tasks[canonical] = task
    try:
        result = await asyncio.shield(task)
        ttl = CACHE_SECONDS if result.get('thumbnail_url') else 60
        metadata_cache[canonical] = (time.monotonic() + ttl, result)
        while len(metadata_cache) > 512:
            metadata_cache.popitem(last=False)
        return dict(result)
    finally:
        if task.done() and metadata_tasks.get(canonical) is task:
            metadata_tasks.pop(canonical, None)


def public_metadata(info: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in info.items() if not key.startswith('_')}


async def playback(url: str) -> dict[str, Any]:
    info = await metadata(url)
    result = {**public_metadata(info), 'kind': info['provider']}
    if info['provider'] != 'bilibili' or not info.get('_cid'):
        return result
    params = {'cid': info['_cid'], 'qn': 16, 'fnval': 1, 'platform': 'html5'}
    vid = info['platform_id']
    params['bvid' if vid.startswith('BV') else 'avid'] = vid if vid.startswith('BV') else vid[2:]
    try:
        async with httpx.AsyncClient(timeout=8, headers=HEADERS) as client:
            response = await client.get('https://api.bilibili.com/x/player/playurl', params=params)
            response.raise_for_status()
            data = response.json()
            if data.get('code') != 0:
                return result
            streams = data['data'].get('durl') or []
            if len(streams) != 1:
                return result
            stream = streams[0]
            if not re.search(r'\.mp4(?:\?|$)', stream.get('url', ''), re.I):
                return result
            stream_duration = positive_duration(data['data'].get('timelength', 0) / 1000)
            if info.get('duration_seconds') and (not stream_duration or stream_duration < info['duration_seconds'] * 0.95):
                return result
            stream_url = asset_url(stream['url'], 'stream', ttl=1800)
            if stream_url:
                result.update(kind='native', stream_url=stream_url, tracking_supported=True)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass
    return result


async def open_asset(token: str, kind: str, headers: dict[str, str] | None = None, method: str = 'GET'):
    asset = assets.get(token)
    if asset is None or asset.kind != kind or asset.expires < time.monotonic():
        raise StateError('媒体地址已过期，请重新打开视频', 404)
    client = httpx.AsyncClient(timeout=httpx.Timeout(25, connect=8), headers=HEADERS)
    target = asset.url
    try:
        for _ in range(4):
            if not allowed_asset(target, kind):
                raise StateError('媒体来源地址不受支持', 502)
            upstream = await client.send(client.build_request(method, target, headers=headers), stream=True)
            if upstream.status_code in (301, 302, 303, 307, 308):
                redirect = upstream.headers.get('location', '')
                target = str(upstream.url.join(redirect))
                await upstream.aclose()
                continue
            if upstream.status_code not in (200, 206, 416):
                await upstream.aclose()
                raise StateError('平台暂时无法提供此媒体，请使用平台播放器', 502)
            return client, upstream
        raise StateError('媒体重定向过多', 502)
    except (httpx.HTTPError, StateError) as exc:
        await client.aclose()
        if isinstance(exc, StateError):
            raise
        raise StateError('媒体加载失败，请稍后重试', 502) from None


def _bili_stream_url(raw: str | None) -> str:
    if isinstance(raw, str) and raw.startswith('http://'):
        raw = 'https://' + raw[7:]
    if not allowed_asset(raw, 'stream'):
        raise SourceError('B站返回的媒体来源不受支持', False)
    return raw


def _bili_media_url(row: dict[str, Any]) -> str:
    candidates = [
        row.get('baseUrl') or row.get('base_url') or row.get('url'),
        *(row.get('backupUrl') or row.get('backup_url') or []),
    ]
    for candidate in candidates:
        try:
            return _bili_stream_url(candidate)
        except SourceError:
            continue
    raise SourceError('B站未提供受支持的媒体来源', False)


def _bili_formats(play: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    dash = play.get('dash') or {}
    for kind in ('video', 'audio'):
        for index, row in enumerate(dash.get(kind) or []):
            if not isinstance(row, dict):
                continue
            try:
                raw = _bili_media_url(row)
            except SourceError:
                continue
            codec = row.get('codecs') or ''
            audio = kind == 'audio'
            output.append({
                'format_id': f'{kind}-{row.get("id", index)}-{row.get("codecid", index)}',
                'url': _bili_stream_url(raw),
                'ext': 'm4a' if audio else 'mp4',
                'protocol': 'https',
                'vcodec': 'none' if audio else codec,
                'acodec': codec if audio else 'none',
                'width': row.get('width'),
                'height': row.get('height'),
                'tbr': float(row.get('bandwidth') or 0) / 1000,
                'filesize': row.get('size'),
                'http_headers': {**BILI_HEADERS, 'Range': 'bytes=0-'},
            })
    if any(f['vcodec'] != 'none' for f in output):
        return output
    output = []
    parts = play.get('durl') or []
    if len(parts) == 1 and parts[0].get('url'):
        quality = int(play.get('quality') or 16)
        output.append({
            'format_id': f'progressive-{quality}',
            'url': _bili_media_url(parts[0]),
            'ext': 'mp4',
            'protocol': 'https',
            'height': {16: 360, 32: 480, 64: 720, 80: 1080}.get(quality),
            'filesize': parts[0].get('size'),
            'http_headers': {**BILI_HEADERS, 'Range': 'bytes=0-'},
        })
    return output


async def bilibili_resolve(url: str, check_active=None) -> dict[str, Any]:
    canonical = canonical_video_url(url)
    if not canonical or urlsplit(canonical).hostname != 'www.bilibili.com':
        raise SourceError('不是受支持的 B站视频直链', False)
    identifier = canonical.rsplit('/', 1)[-1]
    query = {'bvid': identifier} if identifier.startswith('BV') else {'aid': identifier[2:]}
    async with httpx.AsyncClient(timeout=12, follow_redirects=False, headers=BILI_HEADERS) as client:
        async def request(endpoint: str, params=None, json_body: bool = True):
            for redirect in range(4):
                if check_active and not check_active():
                    raise SourceError('任务已取消或租约已变更', False)
                try:
                    r = await client.get(endpoint, params=params)
                except httpx.HTTPError as exc:
                    raise SourceError('B站连接失败，请检查网络后重试') from exc
                if r.status_code not in (301, 302, 303, 307, 308):
                    break
                target = urljoin(str(r.url), r.headers.get('location', ''))
                parsed = urlsplit(target)
                if (
                    redirect == 3
                    or parsed.scheme != 'https'
                    or parsed.hostname not in ('www.bilibili.com', 'api.bilibili.com')
                    or parsed.username
                    or parsed.password
                    or parsed.port not in (None, 443)
                ):
                    raise SourceError('B站返回了不支持的重定向', False)
                endpoint = target
                params = None
            if r.status_code in (412, 429):
                raise SourceError(f'B站限制了当前请求（HTTP {r.status_code}），请稍后重试', False)
            if r.status_code in (401, 403):
                raise SourceError(f'B站拒绝访问（HTTP {r.status_code}），需检查登录状态或视频权限', False)
            if r.status_code != 200:
                raise SourceError(f'B站接口返回 HTTP {r.status_code}')
            if not json_body:
                return None
            try:
                body = r.json()
            except ValueError as exc:
                raise SourceError('无法读取 B站接口响应') from exc
            if not isinstance(body, dict):
                raise SourceError('B站接口响应格式不正确')
            code = body.get('code')
            if code != 0:
                if code in (-101, -403, 6002105):
                    raise SourceError('B站视频需要登录或当前账号没有观看权限', False)
                if code in (-352, -412, -509):
                    raise SourceError('B站限制了当前请求，请稍后重试', False)
                if code in (-404, 62002, 62012):
                    raise SourceError('B站视频不存在、已下架或不可访问', False)
                raise SourceError('B站未提供可用视频信息', False)
            if not isinstance(body.get('data'), dict):
                raise SourceError('B站接口缺少视频信息')
            return body['data']

        await request('https://www.bilibili.com/', json_body=False)
        data = await request('https://api.bilibili.com/x/web-interface/view', query)
        pages = data.get('pages') or []
        page = pages[0] if pages and isinstance(pages[0], dict) else {}
        cid = page.get('cid') or data.get('cid')
        aid = data.get('aid')
        bvid = data.get('bvid') or identifier
        duration = page.get('duration') or data.get('duration')
        if not cid or not aid or not isinstance(duration, (int, float)) or duration <= 0:
            raise SourceError('B站未提供有效的分 P 信息', False)
        play = await request(
            'https://api.bilibili.com/x/player/playurl',
            {'bvid': bvid, 'avid': aid, 'cid': cid, 'qn': 64, 'fnval': 16, 'fourk': 0},
        )
        if play.get('is_preview') or play.get('isPreview'):
            raise SourceError('B站只返回试看内容，不能作为完整视频缓存', False)
        actual = (play.get('timelength') or 0) / 1000
        if actual <= 0 or actual < duration * 0.95:
            raise SourceError('B站返回的视频不完整或仅包含试看内容', False)
        available = _bili_formats(play)
        if not available:
            progressive = await request(
                'https://api.bilibili.com/x/player/playurl',
                {'bvid': bvid, 'avid': aid, 'cid': cid, 'qn': 32, 'fnval': 1, 'platform': 'html5'},
            )
            length = (progressive.get('timelength') or 0) / 1000
            if progressive.get('is_preview') or length < duration * 0.95:
                raise SourceError('B站只返回试看内容', False)
            available = _bili_formats(progressive)
        if not available:
            raise SourceError('B站未提供支持的完整视频流', False)
        title = str(data.get('title') or bvid)
        if len(pages) > 1:
            title += ' · P1 ' + str(page.get('part') or '')
        return {
            'id': f'{bvid}_{cid}',
            'title': title,
            'description': str(data.get('desc') or ''),
            'duration': actual,
            'uploader': (data.get('owner') or {}).get('name') or 'Bilibili',
            'webpage_url': canonical,
            'extractor': 'bilibili-api',
            'extractor_key': 'BiliBili',
            'formats': available,
            'http_headers': BILI_HEADERS,
            'is_live': False,
        }

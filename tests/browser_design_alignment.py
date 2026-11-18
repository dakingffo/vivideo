"""Real gateway/ZMQ/MCP UI acceptance, using isolated data and a local model."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch
from http.server import ThreadingHTTPServer

import httpx
from playwright.async_api import async_playwright

from vivideo.model_configs import database as config_database
from vivideo import storage
from test_design_alignment import AlignmentModel, seed

ROOT=Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]


async def main():
    with tempfile.TemporaryDirectory() as folder:
        server=ThreadingHTTPServer(('127.0.0.1',0),AlignmentModel)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        AlignmentModel.release=threading.Event();AlignmentModel.entered=threading.Event()
        env={**os.environ,'VIVIDEO_DATA_DIR':folder,'PYTHONPATH':str(ROOT/'python'),
             'VIVIDEO_ZMQ_ENDPOINT':f'tcp://127.0.0.1:{free_port()}','VIVIDEO_LOCAL_VIDEO':'1'}
        with patch.dict(os.environ,env):
            vids=seed()
            with config_database() as db:
                db.execute('INSERT INTO model_configs VALUES (?,?,?,?,?)',('fixture','fixture',f'http://127.0.0.1:{server.server_port}/v1','fixture-model','private-key'))
                db.execute('INSERT INTO model_selections VALUES (?,?)',('learning','fixture'))
        port=free_port();base=f'http://127.0.0.1:{port}'
        processes=[]
        try:
            with open(Path(folder)/'services.log','w') as log:
                for command in [[sys.executable,'-m','vivideo.worker'],[sys.executable,'-m','uvicorn','vivideo.app:app','--host','127.0.0.1','--port',str(port)]]:
                    processes.append(subprocess.Popen(command,cwd=ROOT,env=env,stdout=log,stderr=log))
                async with httpx.AsyncClient() as client:
                    for _ in range(100):
                        try:
                            response=await client.get(base+'/api/health')
                            if response.status_code==200 and response.json()['backend_connected']:break
                        except httpx.HTTPError:pass
                        await asyncio.sleep(.1)
                    else:raise AssertionError('test services did not start')
                async with async_playwright() as pw:
                    browser=await pw.chromium.launch(headless=True)
                    context=await browser.new_context(viewport={'width':1440,'height':1000},reduced_motion='reduce',timezone_id='America/Los_Angeles')
                    page=await context.new_page();errors=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    await page.goto(base);await page.wait_for_selector('#app[aria-busy=false]')
                    await page.wait_for_selector('#model-api-status[data-state=connected]')
                    shelf=page.locator('#video-grid')
                    await page.locator('#welcome-recommendations').wait_for(state='visible')
                    await page.wait_for_selector('#video-grid.static-shelf .card')
                    assert not await page.locator('#welcome-recommendations').get_by_text('示例内容').count()
                    original_order=await shelf.locator('.card h3').all_inner_texts()
                    assert len(original_order)==3
                    assert not await shelf.locator('[data-loop-copy]').count()
                    await page.emulate_media(reduced_motion='no-preference')
                    await page.set_viewport_size({'width':390,'height':844})
                    await page.wait_for_selector('#video-grid:not(.static-shelf) .card[data-loop-copy]',state='attached')
                    await page.wait_for_function('document.querySelector("#video-grid").scrollLeft>6')
                    assert await shelf.locator('.card:not([data-loop-copy]) h3').all_inner_texts()==original_order
                    await page.set_viewport_size({'width':1440,'height':1000})
                    await page.emulate_media(reduced_motion='reduce')
                    await page.wait_for_selector('#video-grid.static-shelf .card')
                    assert await shelf.locator('.card h3').all_inner_texts()==original_order
                    excluded='、'.join('与数据库课程内容无关的分类测试条目'+str(index) for index in range(20))
                    await page.locator('#message').fill('数据库，20分钟以内。排除清单：'+excluded)
                    await page.locator('#send').click();await page.wait_for_selector('.bubble.assistant[data-message-index="1"]')
                    trigger=page.locator('#current-need-trigger')
                    panel=page.locator('#need-values')
                    await trigger.hover()
                    await panel.wait_for(state='visible')
                    assert '20 分钟' in await panel.inner_text()
                    assert await trigger.evaluate('button => { const text = document.querySelector("#message"); const input = text.getBoundingClientRect(); const badge = button.getBoundingClientRect(); return input.top <= badge.top && badge.right <= input.right && input.right - parseFloat(getComputedStyle(text).paddingRight) < badge.left; }')
                    before_scroll=await page.evaluate('scrollY')
                    await page.mouse.wheel(0,65)
                    await page.wait_for_function('document.querySelector("#need-values").scrollTop > 0')
                    await panel.hover()
                    panel_scroll=await panel.evaluate('panel => panel.scrollTop')
                    await page.mouse.wheel(0,55)
                    await page.wait_for_function('before => document.querySelector("#need-values").scrollTop > before',arg=panel_scroll)
                    assert await page.evaluate('scrollY')==before_scroll
                    await page.locator('#message').hover(position={'x':10,'y':10})
                    await panel.wait_for(state='hidden')
                    await trigger.press('Enter')
                    await panel.wait_for(state='visible')
                    await trigger.press('Escape')
                    await panel.wait_for(state='hidden')
                    await page.locator('#message').fill('更偏实战');await page.locator('#send').click()
                    await page.wait_for_selector('.bubble.assistant[data-message-index="3"] .card')
                    assert await page.locator('.bubble-results .card').count()==1
                    await page.locator('.round-evidence summary').last.click()
                    await page.wait_for_function('document.querySelector(".round-evidence>div")?.textContent.includes("fixture")==false&&document.querySelector(".round-evidence>div")?.textContent.includes("本轮条件版本")')
                    assert '20 分钟' in await page.locator('.round-evidence').inner_text()
                    await page.locator('.round-evidence summary').last.click()
                    screenshot=os.environ.get('VIVIDEO_DESIGN_SCREENSHOT','/tmp/vivideo-design-v1.3.png')
                    if screenshot:
                        await trigger.hover()
                        await page.screenshot(path=screenshot,full_page=True)
                        await page.locator('#message').hover(position={'x':10,'y':10})
                    await page.locator('.bubble-results [data-action=detail]').click()
                    await page.locator('#detail [data-action=like]').click()
                    await page.wait_for_selector('#detail [data-action=like].selected')
                    await page.reload();await page.wait_for_selector('#app[aria-busy=false]')
                    await page.locator('.bubble-results [data-action=detail]').click()
                    assert await page.locator('#detail [data-action=like].selected').count()==1
                    await page.locator('#detail [data-action=like]').click()
                    await page.wait_for_selector('#detail [data-action=like]:not(.selected)')
                    await page.locator('#close-detail').click()
                    # A reload during a model call must recover, not cancel or duplicate it.
                    await page.locator('#message').fill('慢请求，延续这个方向');await page.locator('#send').click()
                    for _ in range(100):
                        if AlignmentModel.entered.is_set():break
                        await asyncio.sleep(.1)
                    assert AlignmentModel.entered.is_set()
                    await page.reload();await page.wait_for_selector('#app[aria-busy=false]')
                    AlignmentModel.release.set()
                    await page.wait_for_selector('.bubble.assistant[data-message-index="5"]',timeout=30000)
                    assert await page.locator('#message').input_value()==''
                    async with httpx.AsyncClient() as client:
                        sid=await page.locator('.history-item[aria-current=true]').get_attribute('data-session')
                        data=(await client.get(base+f'/api/spaces/learning/sessions/{sid}')).json()
                        assert len(data['history'])==6
                        assert data['current_need']['conditions']['max_duration_seconds']['value']==1200
                        assert (await client.get(base+'/api/spaces/roaming/video-feedback')).json()['items']==[]
                    with patch.dict(os.environ,env),storage.database('learning') as db:
                        db.execute('UPDATE sessions SET updated=? WHERE id=?',(1704038400000,sid))
                    await page.reload();await page.wait_for_selector('#app[aria-busy=false]')
                    assert '1月1日' in await page.locator('#history-list .history-item small').inner_text()
                    assert await page.locator('#conversation').evaluate("""conversation => {
                        const track = getComputedStyle(conversation, '::-webkit-scrollbar-track');
                        const thumb = getComputedStyle(conversation, '::-webkit-scrollbar-thumb');
                        const scrollbar = getComputedStyle(conversation, '::-webkit-scrollbar');
                        return track.backgroundColor === 'rgba(0, 0, 0, 0)' && thumb.borderTopLeftRadius === '999px' && scrollbar.width === '6px';
                    }""")
                    await page.emulate_media(reduced_motion='no-preference')
                    sidebar=page.locator('.sidebar')
                    history_rail=page.locator('.history-sidebar')
                    toggle=page.locator('#sidebar-toggle')
                    symbols=await sidebar.locator('.nav-icon').all_inner_texts()
                    vertically_aligned="""sidebar => {
                        const selectors = ['.logo', '#sidebar-toggle', '#open-settings', '[data-page=discover]', '[data-page=library]', '[data-page=profile]'];
                        const bounds = selectors.map(selector => sidebar.querySelector(selector).getBoundingClientRect());
                        const center = bounds[0].x + bounds[0].width / 2;
                        return bounds.every((box, index) => box.width > 0 && Math.abs(box.x + box.width / 2 - center) < 1 &&
                            (index === 0 || box.top >= bounds[index - 1].bottom));
                    }"""
                    await page.locator('#message').fill('留在输入框的草稿')
                    assert await history_rail.evaluate('rail => {const bounds = rail.getBoundingClientRect(); return bounds.left >= document.querySelector(".sidebar").getBoundingClientRect().right && bounds.right < document.querySelector(".discover-content").getBoundingClientRect().left;}')
                    await toggle.click()
                    await page.wait_for_function('sidebar => {const width=sidebar.getBoundingClientRect().width;return width>66&&width<244}',arg=await sidebar.element_handle())
                    await page.wait_for_function('document.querySelector(".sidebar").getBoundingClientRect().width===66')
                    assert await toggle.get_attribute('aria-expanded')=='false'
                    assert await sidebar.evaluate(vertically_aligned)
                    assert await sidebar.locator('.nav-icon').all_inner_texts()==symbols
                    assert not await sidebar.locator('.nav-label').first.is_visible()
                    assert await history_rail.is_visible()
                    await sidebar.get_by_role('button',name='我的资料库').click()
                    await page.locator('#library').wait_for(state='visible')
                    await sidebar.get_by_role('button',name='偏好').click()
                    await page.locator('#profile').wait_for(state='visible')
                    await sidebar.get_by_role('button',name='对话发现').click()
                    await page.locator('#discover').wait_for(state='visible')
                    assert await page.locator('#message').input_value()=='留在输入框的草稿'
                    await page.locator('#open-settings').click()
                    await page.wait_for_selector('#model-config-list .model-config-row.selected')
                    await page.locator('#close-settings').click()
                    await page.wait_for_selector('#settings-dialog',state='hidden')
                    expansion=await sidebar.evaluate("""sidebar => new Promise(resolve => {
                        const settings = sidebar.querySelector('#open-settings');
                        const measure = () => {
                            const box = settings.getBoundingClientRect();
                            return {width:sidebar.getBoundingClientRect().width, y:box.y + box.height / 2};
                        };
                        const frames = [measure()];
                        const started = performance.now();
                        sidebar.querySelector('#sidebar-toggle').click();
                        function sample(now) {
                            frames.push(measure());
                            const settled = frames.at(-1).width === 244 && sidebar.parentElement.dataset.sidebarMoving === 'false';
                            if (!settled && now - started < 1500) requestAnimationFrame(sample);
                            else resolve(frames);
                        }
                        requestAnimationFrame(sample);
                    })""")
                    start,end=expansion[0],expansion[-1]
                    assert start['width']==66 and end['width']==244 and start['y']-end['y']>50,(start,end)
                    moving_frames=[
                        ((frame['width']-start['width'])/(end['width']-start['width']),
                         (start['y']-frame['y'])/(start['y']-end['y'])) for frame in expansion
                    ]
                    assert any(.25<width<.8 and .25<icon<.8 for width,icon in moving_frames)
                    assert max(abs(width-icon) for width,icon in moving_frames)<.2
                    assert await toggle.get_attribute('aria-expanded')=='true'
                    await page.locator('#message').fill('留在输入框的草稿')
                    composer=page.locator('.composer-wrap')
                    before=await composer.bounding_box()
                    await page.locator(f'[data-delete-session="{sid}"]').press('Enter')
                    await page.wait_for_selector('.history-falling')
                    during=await composer.bounding_box()
                    await page.wait_for_selector('.history-falling',state='detached')
                    await page.wait_for_selector('#welcome-panel',state='visible')
                    after=await composer.bounding_box()
                    assert before and during and after and max(abs(before['y']-box['y']) for box in (during,after))<2
                    assert await page.locator('#message').input_value()=='留在输入框的草稿'
                    assert await page.locator('#history-list .history-row').count()==0
                    assert await page.evaluate('document.activeElement.id')=='history-new'
                    await page.set_viewport_size({'width':390,'height':844})
                    assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    await toggle.click()
                    await page.wait_for_function('document.querySelector(".sidebar").getBoundingClientRect().width===66')
                    assert await sidebar.evaluate(vertically_aligned)
                    assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    await toggle.click()
                    await page.wait_for_function('document.querySelector(".sidebar").getBoundingClientRect().width===innerWidth')
                    assert not errors,errors
                    await browser.close()
                print('Design alignment browser passed: conditions, evidence, feedback, request recovery, space isolation, model settings, history deletion and mobile layout.')
        finally:
            AlignmentModel.release.set()
            for process in reversed(processes):
                process.terminate()
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:process.kill();process.wait()
            server.shutdown();server.server_close();thread.join(timeout=5)
            AlignmentModel.release=None;AlignmentModel.entered=None


if __name__=='__main__':asyncio.run(main())

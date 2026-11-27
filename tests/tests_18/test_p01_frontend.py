"""P01 前端交互包单元测试：静态产物完整性、V1.4 界面边界与 watch-accumulator.js 规则验证。"""
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))

from vivideo.p01_frontend import index_file, static_dir


def test_static_bundle_and_v14_boundaries():
    root = static_dir()
    assert index_file().is_file()
    for name in ('index.html', 'style.css', 'ui.js', 'watch-accumulator.js'):
        assert (root / name).is_file()

    bundle = (root / 'ui.js').read_text(encoding='utf-8')
    for expected in ('/collections', '/trait-proposals/', '/cache/settings', '/model-selection'):
        assert expected in bundle
    # V1.4 移除个人笔记编辑入口及底部原型页脚
    assert '我的学习笔记' not in bundle
    assert 'save-note' not in bundle
    assert '课程原型' not in bundle
    assert '少一点漫无目的' not in bundle


def test_watch_accumulator_js_rules():
    node = shutil.which('node') or '/home/daking/.conda/envs/vivideo/bin/node'
    assert Path(node).is_file()
    watch_js = str(static_dir() / 'watch-accumulator.js')
    script = f"""
const assert = require('node:assert/strict');
const Watch = require({watch_js!r});
function sample(w, position, now, extra={{}}) {{
  w.sample({{position, duration: 100, playing: true, visible: true, rate: 1, ...extra}}, now);
}}
const exact = new Watch();
for (let i = 0; i <= 25; i++) sample(exact, i, i * 1000);
assert.equal(exact.watched, 25);
assert.equal(exact.qualified, false);
sample(exact, 25.01, 25010);
assert.equal(exact.qualified, true);
const seek = new Watch();
sample(seek, 0, 0); sample(seek, 80, 1000);
assert.equal(seek.watched, 0);
const paused = new Watch();
sample(paused, 0, 0); sample(paused, 1, 1000); sample(paused, 1, 2000, {{playing: false}}); sample(paused, 2, 3000);
assert.equal(paused.watched, 1);
const speed = new Watch();
for (let i = 0; i <= 20; i++) sample(speed, i * 2, i * 1000, {{rate: 2}});
assert.equal(speed.watched, 20);
assert.equal(speed.qualified, false);
"""
    res = subprocess.run([node, '-e', script], capture_output=True, text=True, check=True)
    assert res.returncode == 0

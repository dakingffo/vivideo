import {useLayoutEffect, useRef, useState} from 'react';
import {Slot} from "./views";

const sidebarControls = '.logo, #sidebar-toggle, #open-settings, .nav-icon';

function Sidebar({collapsed, toggle, sidebarRef}) {
  return (<>
<aside className="sidebar" ref={sidebarRef}>
<div className="sidebar-body">
<div className="brand-row">
<a className="brand" href="/" aria-label="ViVideo 首页"><span className="logo">v<span>ı</span></span><span className="brand-wordmark" aria-hidden="true">vivideo</span></a>
<button id="sidebar-toggle" className="sidebar-toggle" type="button" aria-label={collapsed ? '展开侧栏' : '收起侧栏'} title={collapsed ? '展开侧栏' : '收起侧栏'}
  aria-controls="sidebar-panel" aria-expanded={!collapsed} onClick={toggle}>
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m14 6-6 6 6 6" /></svg>
</button>
<div id="sidebar-settings" className="sidebar-settings"><button id="open-settings" className="settings-button" aria-label="模型 API 列表" title="模型 API 列表"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m9 3-1 3-3 1-2 3 2 2-1 3 3 2 3-1 2 3 3-1 1-3 3-1 2-3-2-2 1-3-3-2-3 1-2-3Z"/><circle cx="12" cy="12" r="3"/></svg></button></div>
</div>
<div id="sidebar-panel" className="sidebar-panel">
<div className="space-picker"><button id="space-toggle" className="workspace" aria-expanded="false" aria-controls="space-menu"><span><i className="space-dot"></i><span id="space-name">学习空间</span></span><span className="space-chevron">⌄</span></button><div id="space-menu" className="space-menu hidden" aria-label="选择空间"><div className="space-menu-label">切换你的探索空间</div><div id="space-options"><Slot name="space-options" /></div><p>独立对话 · 独立收藏 · 独立偏好</p></div></div>
<nav aria-label="主导航">
  <button className="nav active" data-page="discover" aria-label="对话发现" title="对话发现"><span className="nav-icon" aria-hidden="true">✦</span><span className="nav-label">对话发现</span></button>
  <button className="nav" data-page="library" aria-label="我的资料库" title="我的资料库"><span className="nav-icon" aria-hidden="true">▤</span><span className="nav-label">我的资料库</span><small id="saved-count">0</small></button>
  <button className="nav" data-page="profile" aria-label="偏好" title="偏好"><span className="nav-icon" aria-hidden="true">⚙</span><span className="nav-label">偏好</span></button>
</nav>
<div className="side-note"><span className="tiny-label">让每一次观看都有方向</span><p><Slot name="space-note" /></p><div id="space-art" className="space-art" aria-hidden="true"><Slot name="space-art" /></div></div>
<div className="sidebar-bottom"><span className="avatar">我</span><div><span id="sidebar-space-name">学习空间</span><small>本地体验 · 无需登录</small></div><span className="online"></span></div>
</div>
</div>
</aside>
  </>);
}

function Header() {
  return (<>
<header><div><span className="breadcrumb">工作空间</span><span className="slash">/</span><span id="page-title">对话发现</span></div><div className="header-right"><div className="service-statuses" role="status" aria-live="polite"><span id="database-status" className="status" data-state="checking">数据库服务检测中</span><span id="model-api-status" className="status" data-state="checking">模型 API 检测中</span></div></div></header>
  </>);
}

function Discovery() {
  return (<>
<section id="discover" className="page discover-layout">
<HistorySidebar />
<div className="discover-content"><div className="watch-region" id="watch-region"><div className="conversation-stage"><div id="welcome-panel" className="welcome-panel"><div className="welcome-content"><section className="recommendations" id="welcome-recommendations" aria-labelledby="result-title" hidden><div className="section-heading"><h2 id="result-title">为你的好奇心准备</h2><div className="shelf-tools"><button id="carousel-prev" aria-label="向左滚动推荐" hidden>←</button><button id="carousel-next" aria-label="向右滚动推荐" hidden>→</button></div></div>
<div id="video-grid" className="video-grid recommendation-track" tabIndex={-1} aria-label="本地缓存视频"><Slot name="video-grid" /></div>
</section>
<div className="section-heading conversation-heading"><h2>我们从哪里开始？</h2></div>
<div className="suggestions"><span>从这里开始</span><button data-prompt="想了解 AI Agent，适合入门，偏实战，20 分钟以内">✧ AI Agent 入门</button><button data-prompt="推荐一些能拓宽视野的科技视频">↗ 拓宽科技视野</button><button data-prompt="只有十分钟，想学一个有趣的新知识">◷ 十分钟学点新知</button></div>
</div></div>
<div className="conversation hidden" id="conversation" aria-live="polite"><Slot name="conversation" /></div></div>
<div className="composer-wrap"><form id="chat-form" className="composer"><label className="sr-only" htmlFor="message">描述你想看的视频</label><div className="composer-field"><textarea id="message" rows="2" data-max-codepoints="4000" placeholder="想学点什么？试试「推荐一些 AI Agent 入门视频，偏实战，20 分钟以内」"></textarea><Slot name="current-need" /></div><div className="composer-bottom"><span>✦ 用自然语言描述主题、时长或更多细节</span><button id="send" type="submit" aria-label="发送推荐需求">↗</button></div></form><div className="composer-meta"><label className="toggle-label"><input type="checkbox" id="personalized" defaultChecked /><span className="switch"></span>结合我的长期偏好</label><span>Enter 发送 · Shift + Enter 换行</span></div></div>

<WatchPlayer /></div>
</div>
</section>
  </>);
}

function WatchPlayer() {
  return (<>
<section id="watch-player" className="watch-player" aria-labelledby="watch-title" hidden><div className="watch-toolbar"><div><span id="watch-provider"></span><strong id="watch-title">视频播放</strong></div><a id="watch-source" target="_blank" rel="noopener noreferrer">原网页 ↗</a><button id="close-watch" type="button" aria-label="关闭视频，返回对话">返回对话 ×</button></div><div className="watch-screen"><div id="watch-mount"></div><p id="watch-loading" role="status">正在加载播放器…</p></div><p id="watch-note" className="watch-note" role="status"></p></section>
  </>);
}

function HistorySidebar() {
  return (<>
<aside className="history-sidebar" aria-label="历史对话"><div className="history-heading"><h2>历史对话</h2><button id="history-new" aria-label="开始新对话">＋</button></div><p className="history-caption">每一次好奇，都有迹可循</p><div id="history-list"><Slot name="history-list" /></div><div className="history-local">仅保存在当前浏览器</div></aside>
  </>);
}

function Library() {
  return (<>
<section id="library" className="page hidden"><div className="intro"><span className="eyebrow">YOUR KNOWLEDGE SHELF</span><h1>把好内容，留下来。</h1><p>收藏的推荐与个人笔记，慢慢组成你的学习资料库。</p></div><div id="library-grid" className="video-grid"><Slot name="library-grid" /></div><section id="local-library" className="local-library" aria-labelledby="local-library-title"><div className="section-heading"><div><h2 id="local-library-title">本地视频缓存</h2><p id="cache-summary">正在读取当前空间缓存…</p></div><button id="refresh-cache" className="text-button" type="button">刷新</button></div><form id="import-video-form" className="cache-import"><label className="sr-only" htmlFor="import-video-url">视频来源链接</label><input id="import-video-url" type="url" required maxLength="2000" placeholder="粘贴 Bilibili、YouTube 或 Vimeo 视频链接" /><button className="primary" type="submit">下载到当前空间</button></form><form id="cache-quota-form" className="cache-quota"><label htmlFor="cache-quota">缓存上限（GB）</label><input id="cache-quota" type="number" min="1" max="10000" step="1" /><button className="text-button" type="submit">保存</button><span id="cache-message" role="status"></span></form><div id="local-cache-list"><Slot name="local-cache-list" /></div></section></section>
  </>);
}

function Profile() {
  return (<>
<section id="profile" className="page hidden"><div className="intro"><span className="eyebrow">MADE FOR YOU, BY YOU</span><h1>你的兴趣，由你定义。</h1><p>查看和调整长期偏好。新的对话需求不会自动写入你的画像。</p></div><div className="profile-panel"><h2>长期兴趣</h2><p>来源：首次体验的示例标签及你的手动编辑 · 仅保存在当前浏览器</p><div id="tags"><Slot name="tags" /></div><form id="tag-form"><label className="sr-only" htmlFor="tag-input">添加兴趣标签</label><input id="tag-input" maxLength="24" placeholder="添加兴趣，例如：机器学习" /><button className="primary">添加兴趣 +</button></form><div className="profile-info">偏好只在开启「结合我的长期偏好」时随推荐请求发送。你可以随时删除标签。</div></div></section>
  </>);
}

function Dialogs() {
  return (<>
<dialog id="detail"><button id="close-detail" className="close" aria-label="关闭详情">×</button><div id="detail-content"><Slot name="detail-content" /></div></dialog><div id="toast" role="status"></div>
<dialog id="settings-dialog" aria-labelledby="settings-title"><button id="close-settings" className="close" aria-label="关闭模型设置">×</button><span className="eyebrow">MODEL CONNECTION</span><h2 id="settings-title">模型 API</h2><p className="settings-description">为<span id="settings-space-name">学习空间</span>选择模型。已保存的配置可在不同空间复用。</p><div className="model-list-heading"><span>已保存的模型</span><button id="new-model-config" className="text-button" type="button">＋ 新增</button></div><div id="model-config-list" aria-label="已保存的模型"><Slot name="model-config-list" /></div><p id="model-settings-status" role="status" aria-live="polite"></p><form id="settings-form"><h3 id="model-editor-title">新增配置</h3><label htmlFor="api-name">配置名称</label><input id="api-name" placeholder="例如：日常对话 · Qwen" maxLength="80" required /><label htmlFor="api-base">API Base URL</label><input id="api-base" type="url" placeholder="https://your-api.example/v1" autoComplete="off" maxLength="500" required /><label htmlFor="api-model">模型名称</label><input id="api-model" placeholder="填写服务商提供的模型 ID" autoComplete="off" maxLength="120" required /><label htmlFor="api-key">API Key</label><div className="secret-field"><input id="api-key" type="password" placeholder="填写 API Key" autoComplete="off" spellCheck="false" maxLength="1000" /><button id="toggle-api-key" type="button" aria-label="显示 API Key" aria-pressed="false">显示</button></div><label className="remove-key-label"><input id="remove-api-key" type="checkbox" />移除已保存的密钥</label><p className="settings-help">配置和密钥会保存，重新打开仍可使用。编辑时密钥留空表示保留原值。</p><div className="settings-mode">演示推荐暂不调用模型 API。</div><div className="settings-actions"><button id="cancel-model-edit" className="text-button" type="button">收起编辑</button><button className="primary" type="submit">保存配置</button></div></form></dialog>
  </>);
}

export function App() {
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem('vivideo.sidebarCollapsed') === 'true'; }
    catch { return false; }
  });
  const [moving, setMoving] = useState(false);
  const sidebarRef = useRef(null);
  const previousPositions = useRef(null);
  const controlAnimations = useRef([]);

  useLayoutEffect(() => {
    const positions = previousPositions.current;
    previousPositions.current = null;
    if (!positions) return;
    for (const animation of controlAnimations.current) animation.cancel();
    controlAnimations.current = [];
    const sidebar = sidebarRef.current;
    const widthTransition = sidebar.getAnimations().find(animation => animation.transitionProperty === 'width');
    if (!widthTransition) {
      setMoving(false);
      return;
    }
    const duration = widthTransition.effect.getComputedTiming().duration;
    const easing = getComputedStyle(sidebar).getPropertyValue('--sidebar-easing').trim();
    const destinations = positions.map(([control, before]) => [control, before, control.getBoundingClientRect()]);
    for (const [control, before, after] of destinations) {
      const x = before.left + before.width / 2 - after.left - after.width / 2;
      const y = before.top + before.height / 2 - after.top - after.height / 2;
      if (!after.width || !after.height) continue;
      const scaleX = before.width / after.width;
      const scaleY = before.height / after.height;
      if (Math.abs(x) + Math.abs(y) < 0.5 && Math.abs(scaleX - 1) + Math.abs(scaleY - 1) < 0.01) continue;
      controlAnimations.current.push(control.animate(
        [{transform:`translate(${x}px,${y}px) scale(${scaleX},${scaleY})`}, {transform:'none'}],
        {duration, easing, fill:'backwards'}));
    }
    let cancelled = false;
    Promise.allSettled([widthTransition, ...controlAnimations.current].map(animation => animation.finished)).then(() => {
      if (!cancelled) setMoving(false);
    });
    return () => { cancelled = true; };
  }, [collapsed]);

  function toggleSidebar() {
    const next = !collapsed;
    const animate = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (animate) {
      previousPositions.current = Array.from(sidebarRef.current.querySelectorAll(sidebarControls),
        control => [control, control.getBoundingClientRect()]);
    } else {
      for (const animation of controlAnimations.current) animation.cancel();
      controlAnimations.current = [];
    }
    setMoving(animate);
    setCollapsed(next);
    try { localStorage.setItem('vivideo.sidebarCollapsed', String(next)); }
    catch {}
  }
  return <>
    <div className="workspace-layout" data-sidebar-collapsed={collapsed} data-sidebar-moving={moving}>
      <Sidebar collapsed={collapsed} toggle={toggleSidebar} sidebarRef={sidebarRef} />
      <main>
        <Header />
        <Discovery />
        <Library />
        <Profile />
        <footer>vivideo <span>少一点漫无目的，多一点有所收获。</span><small>课程原型 / V0.1</small></footer>
      </main>
    </div>
    <Dialogs />
  </>;
}

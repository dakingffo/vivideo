import {Fragment, useCallback, useEffect, useRef, useState, useSyncExternalStore} from 'react';
import {flushSync} from 'react-dom';

const views = new Map();
const subscriptions = new Map();

export function Slot({name}) {
  const subscribe = useCallback(listener => {
    if (!subscriptions.has(name)) subscriptions.set(name, new Set());
    subscriptions.get(name).add(listener);
    return () => {
      const group = subscriptions.get(name);
      group.delete(listener);
      if (!group.size) subscriptions.delete(name);
    };
  }, [name]);
  return useSyncExternalStore(subscribe, () => views.get(name) ?? null);
}

function update(name, element) {
  if (element == null) views.delete(name);
  else views.set(name, element);
  subscriptions.get(name)?.forEach(listener => listener());
}

function show(name, element) {
  flushSync(() => update(name, element));
}

export function clearView(name) {
  show(name, null);
}

export function showText(name, text) {
  show(name, text);
}

function CurrentNeed({lines, version}) {
  const [hovered, setHovered] = useState(false);
  const [engaged, setEngaged] = useState(false);
  const trigger = useRef(null);
  const panel = useRef(null);
  const open = hovered || engaged;

  useEffect(() => {
    if (!open) return;
    const button = trigger.current;
    const scrollPanel = event => {
      event.preventDefault();
      const target = panel.current;
      const scale = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? target.clientHeight : 1;
      target.scrollTop += event.deltaY * scale;
    };
    button.addEventListener('wheel', scrollPanel, {passive:false});
    return () => button.removeEventListener('wheel', scrollPanel);
  }, [open]);

  return <div id="current-need" className="current-need"
    onPointerEnter={event => { if (event.pointerType === 'mouse') setHovered(true); }}
    onPointerLeave={event => { if (event.pointerType === 'mouse') setHovered(false); }}
    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setEngaged(false); }}
    onKeyDown={event => {
      if (event.key !== 'Escape' || !open) return;
      event.stopPropagation();
      setHovered(false);
      setEngaged(false);
      trigger.current.focus();
    }}>
    <button ref={trigger} type="button" className="current-need-trigger" id="current-need-trigger"
      aria-controls="need-values" aria-expanded={open}
      onClick={event => { if (!hovered || event.detail === 0) setEngaged(!engaged); }}>本轮条件</button>
    <div className="current-need-window" hidden={!open}>
      <div id="need-values" ref={panel} role="region" aria-labelledby="current-need-trigger" tabIndex={0}>
        <p className="current-need-version">条件版本 · {version}</p>
        {lines.map((line, index) => <p key={index}>{line}</p>)}
      </div>
    </div>
  </div>;
}

export function showCurrentNeed(session, lines, version) {
  show('current-need', lines.length ? <CurrentNeed key={session} {...{lines, version}} /> : null);
}

function HistoryList({sessions, activeId, onSelect, onDelete}) {
  if (!sessions.length) return <div className="history-empty">还没有历史对话<br /><span>发送第一条需求，<br />让探索从这里开始。</span></div>;
  return sessions.map(session => <div className="history-row" data-history-id={session.id} key={session.id}>
    <button className={'history-item' + (session.id === activeId ? ' active' : '')} data-session={session.id}
      aria-current={session.id === activeId ? 'true' : undefined} onClick={() => onSelect(session.id)}>
      <span className="history-icon">◌</span><span><strong>{session.title}</strong><small>
        {new Date(session.updated).toLocaleDateString('zh-CN', {month:'short', day:'numeric', timeZone:'Asia/Shanghai'})} · {Math.floor(session.history.length / 2)} 轮对话
      </small></span>
    </button>
    <button className="history-delete" data-delete-session={session.id} title="删除对话" aria-label={'删除对话：' + session.title}
      onClick={event => onDelete(session.id, event.currentTarget.parentElement)}>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7" /></svg>
    </button>
  </div>);
}

export function showHistory(space, sessions, activeId, onSelect, onDelete) {
  show('history-list', <HistoryList key={space} {...{sessions, activeId, onSelect, onDelete}} />);
}

function Cover({video, tabIndex}) {
  const color = ['mint', 'purple', 'peach', 'blue', 'yellow'].includes(video.color) ? video.color : 'mint';
  return video.url ? <button type="button" className={'cover video-cover ' + color} data-action="watch" data-id={video.id}
    data-video-cover-id={video.id} aria-label={'播放 ' + video.title} tabIndex={tabIndex}>
    <img className="video-poster" alt="" hidden loading="lazy" referrerPolicy="no-referrer" /><span className="cover-loading">正在获取封面</span>
    <span className="cover-play" aria-hidden="true">▶</span><small className="duration" data-cover-duration="" hidden />
  </button> : <div className={'cover ' + color}><b>{video.mark || 'VIDEO'}</b>{video.minutes ? <small className="duration">{video.minutes} 分钟</small> : null}</div>;
}

function VideoCard({video, compact, saved, feedback, duplicate}) {
  const tabIndex = duplicate ? -1 : undefined;
  return <article className={'card' + (compact ? ' compact-card' : '') + (video.url ? ' video-card' : '')}
    data-loop-copy={duplicate ? 'true' : undefined} aria-hidden={duplicate || undefined}>
    <Cover {...{video, tabIndex}} />
    <div className="card-body">
      <h3 title={compact ? video.title : undefined}>{video.title}</h3>
      {!compact && <><div className="author">{video.author}{!video.url && ' · 示例视频元数据'}</div><div className="card-tags">
        {[video.level, video.style].filter(Boolean).map((tag, index) => <span key={index}>{tag}</span>)}
      </div><div className="reason"><strong>✦ AI 推荐理由</strong><br />{video.reason || '根据当前需求选择的视频。'}</div></>}
      <div className="card-actions">
        <button data-action="detail" data-id={video.id} tabIndex={tabIndex}>查看详情 ↗</button>
        <button data-action="save" data-id={video.id} tabIndex={tabIndex} className={saved ? 'selected' : ''}
          aria-label={compact ? (saved ? '取消收藏 ' : '收藏 ') + video.title : undefined}>{saved ? '★ 已收藏' : '☆ 收藏'}</button>
        {!compact && <><button data-action="like" data-id={video.id} className={feedback === 'like' ? 'selected' : ''} aria-label="喜欢这条推荐">♡</button>
          <button data-action="dislike" data-id={video.id} className={feedback === 'dislike' ? 'selected' : ''} aria-label="不感兴趣">−</button></>}
      </div>
    </div>
  </article>;
}

export function showCards(name, space, items, saved, feedback, copies = 1) {
  const compact = name !== 'library-grid';
  show(name, <Fragment key={space}>{!compact && !items.length ? <div className="empty">你的资料库还空着。<br />在对话发现中收藏一条视频，从这里开始积累。</div>
    : Array.from({length: copies}, (_, index) => items.map(video => <VideoCard key={index + ':' + video.id}
      {...{video, compact, saved: Boolean(saved[video.id]), feedback: feedback[video.id], duplicate:index > 0}} />))}</Fragment>);
}

export function showTraits(space, mode, traits, tags) {
  show('tags', <Fragment key={space}>{mode === 'zmq' ?
    (traits.length ? traits.map(trait => <span className="trait-chip" key={trait.id}>
      <button data-trait-edit={trait.id} aria-label={'编辑偏好 ' + trait.text}>{trait.text} ✎</button>
      <button data-trait={trait.id} aria-label={'删除特征 ' + trait.text}>×</button></span>) : <p>还没有已确认的长期偏好。</p>)
    : (tags.length ? tags.map((tag, index) => <button key={tag} data-tag={index} aria-label={'删除兴趣 ' + tag}>{tag} ×</button>)
      : <p>还没有长期兴趣，可以在下方添加。</p>)}</Fragment>);
}

function Evidence({load}) {
  const [state, setState] = useState(null);
  async function onToggle(event) {
    if (!event.currentTarget.open || state?.loading || state?.lines) return;
    setState({loading:true});
    try { setState({lines:await load()}); }
    catch (error) { setState({error:error.message}); }
  }
  return <details className="round-evidence" onToggle={onToggle}>
    <summary>查看本轮推荐依据</summary>
    {state?.loading && <div>正在读取…</div>}
    {state?.error && <div className="error">{state.error}</div>}
    {state?.lines && <div>{state.lines.map((line, index) => <p key={index}>{line}</p>)}</div>}
  </details>;
}

function TraitProposals({proposals}) {
  if (!proposals?.length) return null;
  return <div className="trait-proposals"><p>这些偏好要记在当前空间吗？你可以修改后保存。</p>
    {proposals.map(proposal => <div className="trait-proposal" data-proposal={proposal.id} key={proposal.id}>
      <input maxLength={200} defaultValue={proposal.text} aria-label="待确认的用户特征" /><small>依据：{proposal.evidence}</small>
      <div><button className="text-button" type="button" data-trait-decision="accept">记住</button>
        <button className="text-button" type="button" data-trait-decision="reject">忽略</button></div>
    </div>)}
  </div>;
}

function Bubble({item, onScroll}) {
  const shelf = 'shelf-' + item.id;
  return <div className={'bubble ' + item.role + (item.status ? ' ' + item.status : '')} data-bubble-id={item.id}
    data-message-index={item.index} style={item.noAnimation ? {animation:'none'} : undefined}>
    {item.text}
    {item.videos?.length > 0 && <>
      <div className="bubble-results-heading"><span className="bubble-results-label">{item.demo ? '示例推荐' : '推荐结果'} · {item.videos.length} 条</span>
        <div className="shelf-tools"><button data-shelf-scroll="-1" aria-label="向左滚动推荐">←</button>
          <button data-shelf-scroll="1" aria-label="向右滚动推荐">→</button></div></div>
      <div className="bubble-results recommendation-track" data-shelf={shelf} tabIndex={0} aria-label="视频推荐，左右方向键滚动"
        onKeyDown={event => {
          if (event.target !== event.currentTarget || !['ArrowLeft','ArrowRight'].includes(event.key)) return;
          event.preventDefault();
          onScroll(event.currentTarget, event.key === 'ArrowLeft' ? -1 : 1);
        }}><Slot name={shelf} /></div>
    </>}
    {item.evidence && <Evidence key={item.evidence.id} load={item.evidence.load} />}
    <TraitProposals proposals={item.proposals} />
    {item.preparation && <p className="preparation-status" role="status">{item.preparation}</p>}
  </div>;
}

export function showConversation(items, onScroll) {
  flushSync(() => {
    for (const name of views.keys()) {
      if (name.startsWith('shelf-') && !items.some(item => item.videos?.length && name === 'shelf-' + item.id)) update(name, null);
    }
    update('conversation', items.map(item => <Bubble key={item.id} {...{item, onScroll}} />));
  });
}

export function showDetail(video, kind, note, destination, onSave) {
  show('detail-content', <Fragment key={video.id}><span className="eyebrow">VIDEO NOTES</span><h2 style={{marginTop:20}}>{video.title}</h2>
    {video.url && <button type="button" className="primary" data-action="watch" data-id={video.id}>在这里播放 ▶</button>}
    <p>{video.summary}</p><p>{video.author}{video.minutes ? ' · ' + video.minutes + ' 分钟' : ''}{video.level ? ' · ' + video.level : ''}</p>
    <div className="card-tags"><span>{video.category}</span><span>{video.style}</span></div>
    <p className="detail-reason">✦ AI 推荐理由<br />{video.reason || '示例推荐：探索 AI 与工程实践，找到下一步学习方向。'}</p>
    <div className="card-actions detail-feedback"><button data-action="like" data-id={video.id} className={kind === 'like' ? 'selected' : ''}>♡ 喜欢</button>
      <button data-action="dislike" data-id={video.id} className={kind === 'dislike' ? 'selected' : ''}>− 不感兴趣</button></div>
    <label htmlFor="note">我的学习笔记</label><textarea id="note" defaultValue={note} placeholder="记下你想学的内容或观看心得…" />
    <button id="save-note" className="primary" onClick={onSave}>保存笔记</button><br />
    <a className="external" target="_blank" rel="noopener noreferrer" href={destination}>{video.url ? '打开原视频 ↗' : '在 Bilibili 搜索此主题 ↗'}</a>
    <p style={{fontSize:10}}>{video.url ? '来自网络搜索，内容与可用性以来源平台为准。' : '当前为虚构示例元数据，搜索链接不代表已核验的视频来源。'}</p>
  </Fragment>);
}

export function showSpaces(spaces, activeId) {
  show('space-options', spaces.map(space => <button key={space.id} className={'space-option' + (space.id === activeId ? ' selected' : '')}
    data-space={space.id} style={{'--option-hue':space.hue}} aria-pressed={space.id === activeId}>
    <span className="space-option-icon">{space.icon}</span><span><strong>{space.name}</strong><small>{space.description}</small></span>
    <span className="space-check">{space.id === activeId ? '✓' : ''}</span>
  </button>));
}

export function showArt(space, icons) {
  const group = offset => <div className="icon-group">{icons.map((_, index) =>
    <span className="art-tile" key={index}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round">
      {icons[(index + offset) % icons.length]}
    </svg></span>)}</div>;
  show('space-art', <Fragment key={space}>{[0,3].map(offset => <div className="icon-lane" key={offset}>
    <div className="icon-belt">{group(offset)}{group(offset)}</div>
  </div>)}</Fragment>);
  show('space-note', space === 'learning' ? <>从你的好奇心出发，<br />找到值得花时间的内容。</>
    : <>跟着好奇心走走，<br />偶然遇见，也值得停留。</>);
}

export function showModels(configs, selectedId, disabled, onSelect) {
  show('model-config-list', configs.length ? configs.map(config => <div key={config.id} className={'model-config-row' + (config.id === selectedId ? ' selected' : '')}>
    <label className="model-choice"><input type="radio" name="model-config" value={config.id} checked={config.id === selectedId} disabled={disabled}
      onChange={() => onSelect(config.id)} /><span><strong>{config.name}</strong><small>{config.model} · {config.has_api_key ? '已保存密钥' : '无密钥'}</small>
      <small>{config.base_url}</small></span></label>
    <div className="model-row-actions"><button type="button" className="text-button" data-edit-model={config.id} disabled={disabled}>编辑</button>
      <button type="button" className="text-button" data-delete-model={config.id} aria-label={'删除 ' + config.name} disabled={disabled}>删除</button></div>
  </div>) : <p className="model-list-empty">还没有配置，添加一个模型开始。</p>);
}

export function showCache(space, assets, jobs, formatBytes) {
  const labels = {missing:'待准备', queued:'等待下载', downloading:'下载中', processing:'处理中', ready:'可播放', failed:'下载失败'};
  const visible = assets.filter(asset => asset.state !== 'evicted');
  show('local-cache-list', <Fragment key={space}>{visible.length ? visible.map(asset => {
    const job = jobs.find(item => item.kind === 'download' && item.target === asset.video_id && ['queued','running'].includes(item.status));
    const latest = jobs.find(item => item.kind === 'download' && item.target === asset.video_id);
    const failure = job?.error || (asset.state === 'failed' ? latest?.error : '');
    return <article className="cache-row" key={asset.video_id}><div><strong>{asset.title || '正在获取视频信息'}</strong>
      <small>{labels[asset.state] || asset.state} · {formatBytes(asset.bytes)}{failure ? ' · ' + failure : ''}</small></div>
      <div className="cache-actions">
        {asset.state === 'ready' && <button className="text-button" data-action="watch" data-id={asset.video_id}>播放</button>}
        <button className="text-button" data-cache-pin={asset.video_id} data-pinned={asset.pinned ? '1' : '0'}>{asset.pinned ? '取消保留' : '保留'}</button>
        {job ? <button className="text-button" data-cache-cancel={job.id}>取消下载</button> :
          ['failed','missing'].includes(asset.state) && <button className="text-button" data-cache-retry={asset.video_id}>重新下载</button>}
        <button className="text-button" data-cache-delete={asset.video_id}>清理</button>
      </div></article>;
  }) : <p className="cache-empty">当前空间还没有本地视频。提出一个感兴趣的领域，或粘贴视频链接开始准备。</p>}</Fragment>);
}

const artIcons={
 book:<><path d="M12 5v15M3 4c3-1 6-1 9 1 3-2 6-2 9-1v15c-3-1-6-1-9 1-3-2-6-2-9-1Z"/></>,
 code:<><path d="m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18"/></>,
 bulb:<><path d="M9 18h6m-6 3h6M8 14a7 7 0 1 1 8 0l-1 2H9Z"/></>,
 cap:<><path d="m2 9 10-5 10 5-10 5Zm4 3v6c4 3 8 3 12 0v-6m4-3v8"/></>,
 flask:<><path d="M9 3h6m-5 0v7l-6 9c-1 2 0 3 2 3h12c2 0 3-1 2-3l-6-9V3M7 16h10"/></>,
 pencil:<><path d="m4 16-1 5 5-1L21 7l-4-4Zm10-10 4 4"/></>,
 compass:<><circle cx="12" cy="12" r="9"/><path d="m16 8-3 5-5 3 3-5Z"/></>,
 mountain:<><path d="m2 20 8-15 5 9 3-5 5 11Zm5-9 3 2 2-1"/></>,
 planet:<><circle cx="12" cy="12" r="7"/><ellipse cx="12" cy="12" rx="12" ry="4" transform="rotate(-30 12 12)"/></>,
 map:<><path d="m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2Zm6-2v16m6-14v16"/></>,
 wave:<><path d="M2 7c3-5 5 5 10 0s7 5 10 0M2 12c3-5 5 5 10 0s7 5 10 0M2 17c3-5 5 5 10 0s7 5 10 0"/></>,
 camera:<><rect x="2" y="6" width="20" height="15" rx="3"/><path d="m7 6 2-3h6l2 3"/><circle cx="12" cy="13" r="4"/></>
};
export function showSpaceArt(space) {
  const names = space === 'learning' ? ['book','code','bulb','cap','flask','pencil'] : ['compass','mountain','planet','map','wave','camera'];
  showArt(space, names.map(name => artIcons[name]));
}

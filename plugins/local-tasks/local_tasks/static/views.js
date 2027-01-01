import {icon,esc,brand,views,groups,priority,events,status,badge,avatar,agent,closeBtn,
        empty,dt,bytes,ref,copyBtn,snippet,material,shellDialog} from './ui.js'

export function catalog(projects, command) {
  return `<main class="catalog">
    <header>${brand}<span class="connection"><i></i>Local</span></header>
    <div class="catalog-main">
      <div class="headline"><h1>Projects</h1><button class="primary" data-go="create">${icon('plus',17)}New project</button></div>
      <p class="lead">Each project has its own queue, artifacts, dependencies, and history.</p>
      <div class="project-list">
        ${projects.map(p => `<a class="project-link" href="/p/${esc(p.key)}/">
          <span class="folder">${icon('folder',21)}</span><span class="grow"><b>${esc(p.name)}</b>
          <span class="key">${esc(p.key)}</span></span>${icon('next')}</a>`).join('')}
      </div>
      <a class="demo-preview" href="/demo/">
        <div><div class="cap">DEMO PROJECT</div><h2>Order checkout</h2>
        <p>Follow a handoff and see which tasks become available as agents finish their work.</p>
        <span class="demo-cta">Open demo ${icon('right')}</span></div>
        <div class="example" aria-hidden="true">
          <div>${icon('done')}<b>WEB-1</b>Contract</div>
          <div>${icon('done')}<b>WEB-2</b>Rates</div>
          <div>${icon('review')}<b>WEB-3</b>API</div>
          <svg viewBox="0 0 64 100" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M0 18 C42 18 22 50 64 50 M0 82 C42 82 22 50 64 50"/>
          </svg>
        </div>
      </a>
      <div class="terminal-label">${icon('terminal',17)}Create a project in the terminal</div>
      ${snippet(command+' init APP "My project"')}
    </div>
  </main>`
}
export const createView = () => shellDialog('New project',`
  <form id="create">
    <label>Project name<input name="name" autofocus required maxlength="80" placeholder="Online store"></label>
    <label>Project key<input name="key" required maxlength="12" pattern="[A-Za-z][A-Za-z0-9]{0,11}" placeholder="SHOP"></label>
    <p class="muted">Use up to 12 letters (A–Z) and digits, starting with a letter. This key prefixes task IDs like SHOP-1.</p>
    <div class="error" role="alert"></div><button class="primary">Create project ${icon('right',16)}</button>
  </form>`)

export function layout(s) {
  const project = s.board.project
  const pinned = s.mode === 'pinned'
  const demo = s.mode === 'demo'
  const projectTitle = `<span class="project-box">${icon('folder',18)}</span><span class="grow">
     <b>${esc(project.name)}</b><span class="key">${esc(project.key)}</span></span>`
  return `<button id="scrim" data-go="menu" tabindex="-1" aria-label="Close menu"></button>
    <aside id="side">
      ${brand}
      ${pinned ? `<div class="switch">${projectTitle}</div>` :
        `<a class="switch" href="/" title="Back to projects">${projectTitle}${icon('swap',17)}</a>`}
      <div class="cap">WORKSPACE</div>
      <nav aria-label="Navigation">${Object.entries(views).map(([key,label]) =>
        `<a href="#${key}" data-nav="${key}">${icon(key,19)}${label}</a>`).join('')}</nav>
      <div id="workers"></div>
      <div class="side-bottom">${demo ? `<a href="/">${icon('back')}Back to projects</a>` :
        `<button data-go="config">${icon('terminal')}MCP setup</button>`}
        <span>${icon('local',16)} 127.0.0.1</span>
      </div>
    </aside>
    <div id="frame">
      <header class="topline">
        <button data-go="menu" class="mobile square" aria-label="Open menu">${icon('menu',21)}</button>
        <span class="key">${esc(project.key)}</span>${icon('next',13)}<span id="crumb"></span>
        ${demo ? '<span class="demo-tag">Demo</span>' : ''}
        <div class="grow"></div>
        <span class="connection" id="connection"><i></i>Local</span>
        <button class="secondary" data-go="commands">${icon('terminal',16)}<span>Commands</span></button>
      </header>
      <nav class="compact-nav" aria-label="Project navigation">
        ${Object.entries(views).map(([key,label])=>`<a href="#${key}" data-nav="${key}">${icon(key,16)}${label}</a>`).join('')}
      </nav>
      <main id="panel">
        <div id="heading" class="headline"><h1></h1>
          <label class="search">${icon('search',17)}
            <input id="search" type="search" autocomplete="off" placeholder="Search tasks" aria-label="Search tasks">
            <kbd>/</kbd></label>
        </div>
        <div id="controls"></div>
        <section id="content"></section>
      </main>
    </div>
    <div class="detail-shadow" data-go="back"></div>
    <aside id="detail" aria-label="Task context" hidden></aside>`
}
export function workers(s) {
  if (s.board.project.archived) return ''
  const roster = new Map()
  for (const t of s.tasks) {
    if (t.assignee && t.state!=='done') roster.set(t.assignee,(roster.get(t.assignee)||0)+1)
  }
  if (!roster.size) return ''
  return `<div class="cap">AGENTS</div>${Array.from(roster.entries()).sort().map(([name,count]) =>
    `<button data-worker="${esc(name)}" title="Tasks assigned to ${esc(name)}"
      aria-pressed="${s.worker===name}">${agent(name)}<small>${count}</small></button>`).join('')}`
}
export function tabs(s) {
  const items = s.tasks.filter(t=>!s.worker || t.assignee===s.worker)
  if (s.board.project.archived) return '<div class="warning">This project is archived. Agents cannot claim tasks.</div>'
  return `<div class="tabs" role="group" aria-label="Status">
    ${Object.entries(groups).map(([key,label])=>`<button data-state="${key}" aria-pressed="${key===s.filter}">
      ${label}<span>${key==='all'?items.length:items.filter(t=>t.state===key).length}</span></button>`).join('')}
    </div>${s.worker ? `<button data-worker="${esc(s.worker)}" class="worker-chip">${agent(s.worker)}${icon('close',14)}</button>`:''}`
}
function priorityIcon(level) {
  return `<span class="priority ${level}" role="img" aria-label="${priority[level]} priority" title="${priority[level]} priority"><i></i><i></i><i></i></span>`
}
export function queue(s, tasks) {
  if (!s.tasks.length && s.board.project.archived) return empty("No tasks in this project", "", "archive")
  if (!s.tasks.length) return `<div class="new-project">${empty('The queue is empty',
    'An agent can call create_task. You can also run the command below in a terminal.','terminal')}
    ${snippet(`${s.board.command} add "First task"`)}
    <button class="secondary" data-go="config">${icon('code',16)}MCP setup</button></div>`
  if (!tasks.length) return `<div class="new-project">${empty('No matching tasks','Try a different search or filter.','search')}
    <button class="secondary" data-go="reset">Clear filters</button></div>`
  return `<div class="queue">
    <div class="row row-head"><span>Task</span><span>Status</span><span>Agent</span></div>
    ${tasks.map(t => `<button class="row task-row${t.key===s.selected?' selected':''}" data-task="${t.key}">
      <span class="task-cell">
        <span class="eyebrow">${priorityIcon(t.priority)}<span class="key">${t.key}</span>
        ${t.artifact_count?`<span class="attach">${icon('attach',12)}${t.artifact_count}</span>`:''}</span>
        <b>${esc(t.title)}</b>
        ${t.blocked_by.length?`<small>Waiting for ${t.blocked_by.join(', ')}</small>`:''}
      </span>
      ${badge(t)}${agent(t.assignee)}
    </button>`).join('')}</div>`
}

function related(s, title, list, incoming) {
  if (!list.length) return ''
  return `<section class="section"><h3>${title}<span>${list.length}</span></h3>
    ${list.map(dep => {
      const item = s.byKey.get(dep.key)
      const outputs = dep.report?.artifacts || dep.artifacts || []
      return `<div class="relation">
        <button class="related" data-task="${dep.key}">
          ${item?`<span class="${status(item)}">${icon(status(item),16)}</span>`:icon('file',16)}
          <span class="grow"><span class="key">${dep.key}</span>${esc(dep.title)}</span>${icon('next',15)}
        </button>
        ${dep.reason?`<p>${esc(dep.reason)}</p>`:''}
        ${incoming && dep.report ? `<details><summary>Report · ${esc(dep.report.actor)}</summary>
          <p>${esc(dep.report.summary)}</p><p>${esc(dep.report.verification)}</p>
          ${outputs.map(a=>material(a)).join('')}</details>`:outputs.map(a=>material(a)).join('')}
      </div>`
    }).join('')}</section>`
}
export function detail(s, t) {
  const report = t.last_report
  const pinned = new Set(report?.artifacts.map(a=>a.id))
  const other = t.artifacts.filter(a=>!pinned.has(a.id))
  const heading = {task_reviewed:'In review', task_handed_off:'Handoff',
    task_finished:'Result', task_recovered:'Returned to queue', task_released:'Returned to queue'}
  return `<header class="detail-head"><span class="key">${t.key}</span>${copyBtn(t.key,'Copy task key')}
      <span class="version">v${t.version}</span><span class="grow"></span>
      <button class="square" data-go="back" aria-label="Close task context">${icon('close')}</button>
    </header>
    <div class="detail-body">
      <h2>${esc(t.title)}</h2>
      <div class="task-meta">${badge(t)}${agent(t.assignee)}</div>
      ${t.description?`<p class="description">${esc(t.description)}</p>`:''}
      ${(t.tags.length || t.due)?`<div class="tags">${t.due?`<span>Due ${esc(t.due)}</span>`:''}
         ${t.tags.map(v=>`<span>${esc(v)}</span>`).join('')}</div>`:''}
      ${t.blocked_by.length ? `<div class="waiting">${icon('block',16)}<span>Waiting for ${t.blocked_by.join(', ')}</span></div>`:''}
      ${t.last_return?`<div class="return-note">
        <b>${t.last_return.kind==='task_reopened'?'Reopened':'Returned to queue'} · ${esc(t.last_return.actor)}</b>
        <p>${esc(t.last_return.reason)}</p></div>`:''}
      ${report?`<div class="report">
        <h3>${icon('handoff',17)}${t.last_return?'Last report':heading[report.kind] || 'Report'}</h3>
        <div class="byline">${esc(report.actor)}${report.to_agent?` ${icon('right',13)} ${esc(report.to_agent)}`:''}</div>
        <p>${esc(report.summary)}</p>
        ${report.verification ? `<div class="verified">${icon('done',15)}<span>${esc(report.verification)}</span></div>`:''}
        ${report.next_step?`<h4>Next step</h4><p>${esc(report.next_step)}</p>`:''}
        ${report.artifacts.length ? `<h4>Pinned revisions</h4>${report.artifacts.map(a=>material(a)).join('')}`:''}
      </div>`:''}
      ${t.notes.length?`<section class="section"><h3>Comments</h3>${t.notes.map(n=>
        `<article class="note"><b>${esc(n.actor)}</b> <small>${dt(n.created_at)}</small><p>${esc(n.text)}</p></article>`).join('')}</section>`:''}
      ${related(s,'Prerequisites',t.inputs,true)}
      ${other.length?`<section class="section"><h3>${report?'Other artifacts':'Artifacts'}<span>${other.length}</span></h3>
         ${other.map(a=>material(a)).join('')}</section>`:''}
      ${related(s,'Dependent tasks',t.dependents,false)}
      ${related(s,'Parent',t.parent?[t.parent]:[],false)}
      ${related(s,'Subtasks',t.children||[],false)}
      ${related(s,'Related tasks',t.related_to||[],false)}
      ${s.mode!=='demo'?`<div class="terminal-label">Check available actions as an agent</div>${snippet(`${s.board.command} context ${t.key} --actor worker`)}`:''}
      <button class="history-link" data-events="${t.key}">${icon('history',16)}Task history ${icon('right',15)}</button>
    </div>`
}

export function graph(s) {
  if(!s.tasks.length) return empty('No tasks to show','','graph')
  const edges = s.board.dependencies
  const ids = new Set(s.tasks.map(t=>t.key))
  // Keep archived prerequisites that explain how an active task became eligible.
  for(const edge of edges) if(ids.has(edge.task)) ids.add(edge.requires)
  const tasks = s.board.tasks.filter(t=>ids.has(t.key))
  const deps = edges.filter(e=>ids.has(e.task) && ids.has(e.requires))
  const layer = new Map(tasks.map(t=>[t.key,0]))
  const pending = new Map(tasks.map(t=>[t.key,0]))
  const children = new Map(tasks.map(t=>[t.key,[]]))
  for(const e of deps) {
    children.get(e.requires).push(e.task)
    pending.set(e.task,pending.get(e.task)+1)
  }
  const queue = tasks.filter(t=>pending.get(t.key)===0).map(t=>t.key)
  for(const k of queue) {
    for(const child of children.get(k)) {
      layer.set(child,Math.max(layer.get(child),layer.get(k)+1))
      pending.set(child,pending.get(child)-1)
      if(pending.get(child)===0) queue.push(child)
    }
  }
  const cols = []
  for(const t of tasks) (cols[layer.get(t.key)]??=[]).push(t)
  return `<p class="muted graph-help">Arrows point from each prerequisite to the task that depends on it.</p>
   <div class="graph-scroll"><div id="graph"><svg aria-hidden="true" id="wires"></svg>
    ${cols.map(col=>`<div class="layer">${col.map(t=>`<button class="node" id="node-${t.key}" data-task="${t.key}">
      <span class="eyebrow"><span class="key">${t.key}</span>${t.assignee?agent(t.assignee):''}</span>
      <b>${esc(t.title)}</b>${badge(t)}</button>`).join('')}</div>`).join('')}</div></div>
    <div class="legend"><span>Done</span><span>Open</span><span>${deps.length} ${deps.length===1?'link':'links'}</span></div>`
}
export function archive(s) {
  if(!s.assets.length) return empty('No artifacts in this project','An agent can add a file with publish_artifact.','archive')
  const byName = new Map()
  for (const a of s.assets) {
    const key = a.task+'/'+a.name
    if (!byName.has(key)) byName.set(key, [])
    byName.get(key).push(a)
  }
  return `<div class="assets">${Array.from(byName.values()).map(([latest,...old])=>`
     <article>${material(latest,true)}
      <div class="asset-foot">${ref(latest.task,s.byKey.get(latest.task)?.title)} <small>${dt(latest.created_at)}</small></div>
      ${old.length?`<details><summary>Earlier revisions · ${old.length}</summary>
        ${old.map(item=>material(item,true)).join('')}</details>`:''}</article>`).join('')}</div>`
}
export function artifactView(a) {
  return shellDialog(a.name, `<div class="asset-description">${ref(a.task)}<span class="version">v${a.revision}</span>
      ${esc(a.actor)} · ${bytes(a.size)} · ${esc(a.media_type)}</div>
      ${a.text!=null?`<pre>${esc(a.text)}</pre>`:`<p class="muted">Download this revision to view the full file.</p>`}
      <div class="terminal-label">Revision ID</div>${snippet(a.id)}
      <div class="terminal-label">SHA-256</div>${snippet(a.sha256)}
      <div class="modal-actions"><span>${dt(a.created_at,true)}</span>
      <button class="primary" data-go="download">${icon('download',16)}Download</button></div>`)
}

function eventDetails(item) {
  const data = item.data
  if(item.kind==='artifact_published') return material(data)
  const labels = {title:'Title',description:'Description',status:'Status',priority:'Priority',
    tags:'Tags',assignee:'Agent',due:'Due date',archived:'Archived',name:'Name',directory:'Directory',color:'Color'}
  const statuses = {todo:'To do',in_progress:'In progress',review:'In review',done:'Done'}
  const value = (field, v) => {
    if(typeof v==='boolean') return v?'Yes':'No'
    if(Array.isArray(v)) return esc(v.join(', ')||'—')
    if(field==='status' && Object.hasOwn(statuses,v)) return esc(statuses[v])
    if(field==='priority' && Object.hasOwn(priority,v)) return esc(priority[v])
    return esc(v||'—')
  }
  const changes=Object.entries(data.changes||{}).map(([name,change])=>
     `<div class="diff">${esc(labels[name]||name)} · ${Array.isArray(change)
        ? `${value(name,change[0])} → ${value(name,change[1])}`:'Changed'}</div>`).join('')
  const text=data.summary||data.reason||data.text||data.title||data.name
  const artifacts = data.artifact_ids || []
  return `${data.requires?`<span>Prerequisite ${ref(data.requires)}</span>`:''}
          ${data.target && data.relation?`<span>${data.relation==='parent'?'Parent':'Related task'} · ${ref(data.target)}</span>`:''}
          ${data.to_agent?`<div>Recipient · ${esc(data.to_agent)}</div>`:''}
          ${Object.hasOwn(data,'ready_for')?`<div>${data.ready_for?'Ready for '+esc(data.ready_for):'Ready in the shared queue'}</div>`:''}
          ${text?`<p>${esc(text)}</p>`:''}
          ${data.verification?`<p>Verification · ${esc(data.verification)}</p>`:''}
          ${data.next_step?`<p>Next step · ${esc(data.next_step)}</p>`:''}
          ${artifacts.map((id,i)=>`<button data-artifact="${esc(id)}" class="link">${icon('file',13)}Artifact ${i+1}</button>`).join(' ')}
          ${changes}
          ${data.blocked_by && !Object.hasOwn(data,'ready_for')?`<div>${data.blocked_by.length?'Waiting for '+esc(data.blocked_by.join(', ')):'All prerequisites are complete'}</div>`:''}`
}
export function history(s) {
  const rows=s.events.map(item => `<article class="event">
    <span class="event-mark">${icon(({comment:'note',task_claimed:'work',task_finished:'done',
      artifact_published:'file',task_created:'plus',dependency_added:'graph',task_handed_off:'handoff',
      task_reviewed:'review'})[item.kind]||'events',16)}</span>
    <div class="grow">
      <div class="event-top">${item.task?ref(item.task):''}<b>${esc(events[item.kind]||item.kind)}</b>
        <small>#${item.id} · ${dt(item.created_at,true)}</small></div>
      <div class="event-actor">${esc(item.actor)}</div>
      <div class="event-body">${eventDetails(item)}</div>
    </div></article>`).join('')
  return `<div class="timeline">${rows||empty('No events yet','','history')}
    ${s.hasMore?'<button class="secondary" data-go="more">Load earlier events</button>':''}</div>`
}

export function commands(s) {
  const prefix=s.board.command || './tasks --project PROJECT_KEY'
  return shellDialog('Agent commands', `
    ${s.mode==='demo'?`<p class="warning">The demo is temporary. To run these commands in your project, replace PROJECT_KEY with its key.</p>`:''}
    <div class="terminal-label">Find work to resume</div>
    ${snippet(`${prefix} workspace --actor worker --pretty`)}
    <div class="terminal-label">Claim the next task</div>
    ${snippet(`${prefix} next --actor worker`)}
    <div class="terminal-label">Read agent notifications</div>
    ${snippet(`${prefix} inbox --actor worker --after 0`)}
    <div class="terminal-label">Read events from the beginning</div>
    ${snippet(`${prefix} log --after 0`)}
    <div class="terminal-label">Show MCP configuration</div>
    ${snippet(`${prefix} config --actor worker`)}
    <p class="muted">Run these commands from the Local Tasks directory. Give each agent a distinct, stable name.</p>`)
}
export function config(board, data) {
  const prefix=board.command
  return shellDialog(`MCP · ${board.project.key}`,`<p>This session can access only this project. Set a stable agent name in the command.</p>
    <div class="terminal-label">Print the Codex project configuration</div>
    ${snippet(`${prefix} config --actor worker --format codex`)}
    <div class="terminal-label">Print JSON for other MCP clients</div>
    ${snippet(`${prefix} config --actor worker`)}
    <div class="terminal-label">Configuration with a generated session name</div>
    ${snippet(JSON.stringify(data,null,2))}
    <p class="muted">Copy these settings into your MCP client. The board leaves client settings unchanged.</p>`)
}

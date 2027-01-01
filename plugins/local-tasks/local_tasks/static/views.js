import {icon,esc,brand,views,groups,priority,events,status,badge,avatar,agent,closeBtn,
        empty,dt,bytes,ref,copyBtn,snippet,material,shellDialog} from './ui.js'

export function catalog(projects, command) {
  return `<main class="catalog">
    <header>${brand}<span class="connection"><i></i>Локально</span></header>
    <div class="catalog-main">
      <div class="headline"><h1>Проекты</h1><button class="primary" data-go="create">${icon('plus',17)}Новый проект</button></div>
      <p class="lead">У каждого проекта своя очередь, артефакты, зависимости и история.</p>
      <div class="project-list">
        ${projects.map(p => `<a class="project-link" href="/p/${esc(p.key)}/">
          <span class="folder">${icon('folder',21)}</span><span class="grow"><b>${esc(p.name)}</b>
          <span class="key">${esc(p.key)}</span></span>${icon('next')}</a>`).join('')}
      </div>
      <a class="demo-preview" href="/demo/">
        <div><div class="cap">ДЕМОПРОЕКТ</div><h2>Оформление заказа</h2>
        <p>Проследите, как агенты передают результаты и открывают работу друг другу.</p>
        <span class="demo-cta">Открыть демо ${icon('right')}</span></div>
        <div class="example" aria-hidden="true">
          <div>${icon('done')}<b>WEB-1</b>Контракт</div>
          <div>${icon('done')}<b>WEB-2</b>Тарифы</div>
          <div>${icon('review')}<b>WEB-3</b>API</div>
          <svg viewBox="0 0 64 100" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M0 18 C42 18 22 50 64 50 M0 82 C42 82 22 50 64 50"/>
          </svg>
        </div>
      </a>
      <div class="terminal-label">${icon('terminal',17)}Создать проект из терминала</div>
      ${snippet(command+' init APP "Мой проект"')}
    </div>
  </main>`
}
export const createView = () => shellDialog('Новый проект',`
  <form id="create">
    <label>Название<input name="name" autofocus required maxlength="80" placeholder="Например, Магазин"></label>
    <label>Ключ<input name="key" required maxlength="12" pattern="[A-Za-z][A-Za-z0-9]{0,11}" placeholder="SHOP"></label>
    <p class="muted">До 12 латинских букв и цифр. Начните с буквы. Этот ключ войдёт в номера задач.</p>
    <div class="error" role="alert"></div><button class="primary">Создать проект ${icon('right',16)}</button>
  </form>`)

export function layout(s) {
  const project = s.board.project
  const pinned = s.mode === 'pinned'
  const demo = s.mode === 'demo'
  const projectTitle = `<span class="project-box">${icon('folder',18)}</span><span class="grow">
     <b>${esc(project.name)}</b><span class="key">${esc(project.key)}</span></span>`
  return `<button id="scrim" data-go="menu" tabindex="-1" aria-label="Закрыть меню"></button>
    <aside id="side">
      ${brand}
      ${pinned ? `<div class="switch">${projectTitle}</div>` :
        `<a class="switch" href="/" title="К проектам">${projectTitle}${icon('swap',17)}</a>`}
      <div class="cap">ОБЛАСТЬ</div>
      <nav aria-label="Разделы">${Object.entries(views).map(([key,label]) =>
        `<a href="#${key}" data-nav="${key}">${icon(key,19)}${label}</a>`).join('')}</nav>
      <div id="workers"></div>
      <div class="side-bottom">${demo ? `<a href="/">${icon('back')}К проектам</a>` :
        `<button data-go="config">${icon('terminal')}Запуск MCP</button>`}
        <span>${icon('local',16)} 127.0.0.1</span>
      </div>
    </aside>
    <div id="frame">
      <header class="topline">
        <button data-go="menu" class="mobile square" aria-label="Открыть меню">${icon('menu',21)}</button>
        <span class="key">${esc(project.key)}</span>${icon('next',13)}<span id="crumb"></span>
        ${demo ? '<span class="demo-tag">Демо</span>' : ''}
        <div class="grow"></div>
        <span class="connection" id="connection"><i></i>Локально</span>
        <button class="secondary" data-go="commands">${icon('terminal',16)}<span>Команды</span></button>
      </header>
      <nav class="compact-nav" aria-label="Разделы проекта">
        ${Object.entries(views).map(([key,label])=>`<a href="#${key}" data-nav="${key}">${icon(key,16)}${label}</a>`).join('')}
      </nav>
      <main id="panel">
        <div id="heading" class="headline"><h1></h1>
          <label class="search">${icon('search',17)}
            <input id="search" type="search" autocomplete="off" placeholder="Поиск задач" aria-label="Поиск задач">
            <kbd>/</kbd></label>
        </div>
        <div id="controls"></div>
        <section id="content"></section>
      </main>
    </div>
    <div class="detail-shadow" data-go="back"></div>
    <aside id="detail" aria-label="Контекст задачи" hidden></aside>`
}
export function workers(s) {
  if (s.board.project.archived) return ''
  const roster = new Map()
  for (const t of s.tasks) {
    if (t.assignee && t.state!=='done') roster.set(t.assignee,(roster.get(t.assignee)||0)+1)
  }
  if (!roster.size) return ''
  return `<div class="cap">АГЕНТЫ</div>${Array.from(roster.entries()).sort().map(([name,count]) =>
    `<button data-worker="${esc(name)}" title="Задачи агента ${esc(name)}"
      aria-pressed="${s.worker===name}">${agent(name)}<small>${count}</small></button>`).join('')}`
}
export function tabs(s) {
  const items = s.tasks.filter(t=>!s.worker || t.assignee===s.worker)
  if (s.board.project.archived) return '<div class="warning">Проект в архиве. Выдача задач приостановлена.</div>'
  return `<div class="tabs" role="group" aria-label="Состояние">
    ${Object.entries(groups).map(([key,label])=>`<button data-state="${key}" aria-pressed="${key===s.filter}">
      ${label}<span>${key==='all'?items.length:items.filter(t=>t.state===key).length}</span></button>`).join('')}
    </div>${s.worker ? `<button data-worker="${esc(s.worker)}" class="worker-chip">${agent(s.worker)}${icon('close',14)}</button>`:''}`
}
function priorityIcon(level) {
  return `<span class="priority ${level}" role="img" aria-label="${priority[level]} приоритет" title="${priority[level]} приоритет"><i></i><i></i><i></i></span>`
}
export function queue(s, tasks) {
  if (!s.tasks.length && s.board.project.archived) return empty("Нет задач в проекте", "", "archive")
  if (!s.tasks.length) return `<div class="new-project">${empty('Очередь пуста',
    'Агент может создать первую задачу через create_task. Из терминала выполните команду ниже.','terminal')}
    ${snippet(`${s.board.command} add "Первая задача"`)}
    <button class="secondary" data-go="config">${icon('code',16)}Параметры MCP</button></div>`
  if (!tasks.length) return `<div class="new-project">${empty('Подходящих задач нет','Попробуйте другой запрос или фильтр.','search')}
    <button class="secondary" data-go="reset">Сбросить фильтры</button></div>`
  return `<div class="queue">
    <div class="row row-head"><span>Задача</span><span>Состояние</span><span>Агент</span></div>
    ${tasks.map(t => `<button class="row task-row${t.key===s.selected?' selected':''}" data-task="${t.key}">
      <span class="task-cell">
        <span class="eyebrow">${priorityIcon(t.priority)}<span class="key">${t.key}</span>
        ${t.artifact_count?`<span class="attach">${icon('attach',12)}${t.artifact_count}</span>`:''}</span>
        <b>${esc(t.title)}</b>
        ${t.blocked_by.length?`<small>Ждёт ${t.blocked_by.join(', ')}</small>`:''}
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
          <span class="${status(item)}">${icon(status(item),16)}</span>
          <span class="grow"><span class="key">${dep.key}</span>${esc(dep.title)}</span>${icon('next',15)}
        </button>
        ${dep.reason?`<p>${esc(dep.reason)}</p>`:''}
        ${incoming && dep.report ? `<details><summary>Отчёт · ${esc(dep.report.actor)}</summary>
          <p>${esc(dep.report.summary)}</p><p>${esc(dep.report.verification)}</p>
          ${outputs.map(a=>material(a)).join('')}</details>`:outputs.map(a=>material(a)).join('')}
      </div>`
    }).join('')}</section>`
}
export function detail(s, t) {
  const report = t.last_report
  const pinned = new Set(report?.artifacts.map(a=>a.id))
  const other = t.artifacts.filter(a=>!pinned.has(a.id))
  const heading = {task_reviewed:'На проверке', task_handed_off:'Передача работы',
    task_finished:'Результат', task_recovered:'Возврат в очередь', task_released:'Возврат в очередь'}
  return `<header class="detail-head"><span class="key">${t.key}</span>${copyBtn(t.key,'Скопировать ключ')}
      <span class="version">v${t.version}</span><span class="grow"></span>
      <button class="square" data-go="back" aria-label="Закрыть контекст">${icon('close')}</button>
    </header>
    <div class="detail-body">
      <h2>${esc(t.title)}</h2>
      <div class="task-meta">${badge(t)}${agent(t.assignee)}</div>
      ${t.description?`<p class="description">${esc(t.description)}</p>`:''}
      ${(t.tags.length || t.due)?`<div class="tags">${t.due?`<span>До ${esc(t.due)}</span>`:''}
         ${t.tags.map(v=>`<span>${esc(v)}</span>`).join('')}</div>`:''}
      ${t.blocked_by.length ? `<div class="waiting">${icon('block',16)}<span>Ожидает завершения ${t.blocked_by.join(', ')}</span></div>`:''}
      ${t.last_return?`<div class="return-note">
        <b>${t.last_return.kind==='task_reopened'?'Открыта повторно':'Возвращена в очередь'} · ${esc(t.last_return.actor)}</b>
        <p>${esc(t.last_return.reason)}</p></div>`:''}
      ${report?`<div class="report">
        <h3>${icon('handoff',17)}${t.last_return?'Последний отчёт':heading[report.kind] || 'Отчёт'}</h3>
        <div class="byline">${esc(report.actor)}${report.to_agent?` ${icon('right',13)} ${esc(report.to_agent)}`:''}</div>
        <p>${esc(report.summary)}</p>
        ${report.verification ? `<div class="verified">${icon('done',15)}<span>${esc(report.verification)}</span></div>`:''}
        ${report.next_step?`<h4>Следующий шаг</h4><p>${esc(report.next_step)}</p>`:''}
        ${report.artifacts.length ? `<h4>Версии в отчёте</h4>${report.artifacts.map(a=>material(a)).join('')}`:''}
      </div>`:''}
      ${t.notes.length?`<section class="section"><h3>Заметки</h3>${t.notes.map(n=>
        `<article class="note"><b>${esc(n.actor)}</b> <small>${dt(n.created_at)}</small><p>${esc(n.text)}</p></article>`).join('')}</section>`:''}
      ${related(s,'Входные задачи',t.inputs,true)}
      ${other.length?`<section class="section"><h3>${report?'Другие артефакты':'Артефакты'}<span>${other.length}</span></h3>
         ${other.map(a=>material(a)).join('')}</section>`:''}
      ${related(s,'Зависят от задачи',t.dependents,false)}
      ${s.mode!=='demo'?`<div class="terminal-label">Контекст для агента</div>${snippet(`${s.board.command} context ${t.key}`)}`:''}
      <button class="history-link" data-events="${t.key}">${icon('history',16)}История задачи ${icon('right',15)}</button>
    </div>`
}

export function graph(s) {
  if(!s.tasks.length) return empty('Нет задач для графа','','graph')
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
  return `<p class="muted graph-help">Стрелка ведёт от входной задачи к зависимой.</p>
   <div class="graph-scroll"><div id="graph"><svg aria-hidden="true" id="wires"></svg>
    ${cols.map(col=>`<div class="layer">${col.map(t=>`<button class="node" id="node-${t.key}" data-task="${t.key}">
      <span class="eyebrow"><span class="key">${t.key}</span>${t.assignee?agent(t.assignee):''}</span>
      <b>${esc(t.title)}</b>${badge(t)}</button>`).join('')}</div>`).join('')}</div></div>
    <div class="legend"><span>Завершена</span><span>Не завершена</span><span>${deps.length} связей</span></div>`
}
export function archive(s) {
  if(!s.assets.length) return empty('В проекте нет артефактов','Агент может опубликовать материал через publish_artifact.','archive')
  const byName = new Map()
  for (const a of s.assets) {
    const key = a.task+'/'+a.name
    if (!byName.has(key)) byName.set(key, [])
    byName.get(key).push(a)
  }
  return `<div class="assets">${Array.from(byName.values()).map(([latest,...old])=>`
     <article>${material(latest,true)}
      <div class="asset-foot">${ref(latest.task,s.byKey.get(latest.task)?.title)} <small>${dt(latest.created_at)}</small></div>
      ${old.length?`<details><summary>Предыдущие версии · ${old.length}</summary>
        ${old.map(item=>material(item,true)).join('')}</details>`:''}</article>`).join('')}</div>`
}
export function artifactView(a) {
  return shellDialog(a.name, `<div class="asset-description">${ref(a.task)}<span class="version">v${a.revision}</span>
      ${esc(a.actor)} · ${bytes(a.size)} · ${esc(a.media_type)}</div>
      ${a.text!=null?`<pre>${esc(a.text)}</pre>`:`<p class="muted">Скачайте полную версию, чтобы открыть этот файл.</p>`}
      <div class="terminal-label">ID версии</div>${snippet(a.id)}
      <div class="terminal-label">SHA-256</div>${snippet(a.sha256)}
      <div class="modal-actions"><span>${dt(a.created_at,true)}</span>
      <button class="primary" data-go="download">${icon('download',16)}Скачать</button></div>`)
}

function eventDetails(item) {
  const data = item.data
  if(item.kind==='artifact_published') return material(data)
  const labels = {title:'Заголовок',description:'Описание',status:'Состояние',priority:'Приоритет',
    tags:'Метки',assignee:'Агент',due:'Срок',archived:'Архив',name:'Имя',directory:'Папка',color:'Цвет'}
  const value = v => {
    if(typeof v==='boolean') return v?'Да':'Нет'
    if(Array.isArray(v)) return esc(v.join(', ')||'—')
    const label = {todo:'В очереди',in_progress:'В работе',review:'Проверка',done:'Готово'}
    return esc(Object.hasOwn(label,v)?label[v]:v||'—')
  }
  const changes=Object.entries(data.changes||{}).map(([name,change])=>
     `<div class="diff">${esc(labels[name]||name)} · ${Array.isArray(change)
        ? `${value(change[0])} → ${value(change[1])}`:'Изменено'}</div>`).join('')
  const text=data.summary||data.reason||data.text||data.title||data.name
  const artifacts = data.artifact_ids || []
  return `${data.requires?`<span>Предпосылка ${ref(data.requires)}</span>`:''}
          ${text?`<p>${esc(text)}</p>`:''}
          ${data.verification?`<p>Проверка · ${esc(data.verification)}</p>`:''}
          ${data.next_step?`<p>Следующий шаг · ${esc(data.next_step)}</p>`:''}
          ${artifacts.map((id,i)=>`<button data-artifact="${esc(id)}" class="link">${icon('file',13)}Версия ${i+1}</button>`).join(' ')}
          ${changes}
          ${data.blocked_by?`<div>${data.blocked_by.length?'Ждёт '+esc(data.blocked_by.join(', ')):'Все входы готовы'}</div>`:''}`
}
export function history(s) {
  const rows=s.events.map(item => `<article class="event">
    <span class="event-mark">${icon(({comment:'note',task_claimed:'work',task_finished:'done',
      artifact_published:'file',task_created:'plus',dependency_added:'graph',task_handed_off:'handoff',
      task_reviewed:'review'})[item.kind]||'events',16)}</span>
    <div class="grow">
      <div class="event-top">${item.task?ref(item.task):''}<b>${esc(events[item.kind]||item.kind)}</b>
        <small>№${item.id} · ${dt(item.created_at,true)}</small></div>
      <div class="event-actor">${esc(item.actor)}</div>
      <div class="event-body">${eventDetails(item)}</div>
    </div></article>`).join('')
  return `<div class="timeline">${rows||empty('Событий пока нет','','history')}
    ${s.hasMore?'<button class="secondary" data-go="more">Загрузить предыдущие события</button>':''}</div>`
}

export function commands(s) {
  const prefix=s.board.command || './tasks --project PROJECT_KEY'
  return shellDialog('Команды агента', `
    ${s.mode==='demo'?`<p class="warning">Это временный пример. Команды ниже предназначены для своего проекта. Замените PROJECT_KEY на его ключ.</p>`:''}
    <div class="terminal-label">Узнать, что можно продолжить</div>
    ${snippet(`${prefix} workspace --actor worker --pretty`)}
    <div class="terminal-label">Взять следующую задачу</div>
    ${snippet(`${prefix} next --actor worker`)}
    <div class="terminal-label">Получить события с начала</div>
    ${snippet(`${prefix} log --after 0`)}
    <div class="terminal-label">Показать конфигурацию MCP</div>
    ${snippet(`${prefix} config --actor worker`)}
    <p class="muted">Запускайте команды из папки трекера. Используйте отдельное постоянное имя для каждого агента.</p>`)
}
export function config(board, data) {
  const prefix=board.command
  return shellDialog(`MCP · ${board.project.key}`,`<p>Сеанс видит только этот проект. Для постоянного имени исполнителя задайте его в команде.</p>
    ${snippet(`${prefix} config --actor worker`)}
    <div class="terminal-label">Конфигурация со случайным именем на сеанс</div>
    ${snippet(JSON.stringify(data,null,2))}
    <p class="muted">Здесь можно скопировать настройки. Доска сама ничего не подключает.</p>`)
}

const PATHS = {
  queue:'M4 5h16M4 12h16M4 19h16M8 3v4m6 3v4m-4 3v4',
  graph:'M3 9h6v6H3zM15 3h6v6h-6zM15 15h6v6h-6zM9 12h3m3-6h-1a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h1',
  archive:'M3 4h18v4H3zM5 8v12h14V8m-9 4h4',
  history:'M3 11a9 9 0 1 1 2.2 7M3 5v6h6M12 7v5l3 2',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0M16 16l5 5',
  next:'m9 6 6 6-6 6', right:'M4 12h16m-6-6 6 6-6 6', down:'m6 9 6 6 6-6',
  back:'M20 12H4m6-6-6 6 6 6', close:'m6 6 12 12M18 6 6 18', menu:'M3 6h18M3 12h18M3 18h18',
  ok:'m5 12 4 4L19 6', done:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7.5 12l3 3 6-6',
  work:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v12a6 6 0 0 0 0-12Z',
  review:'M2 12s3.4-7 10-7 10 7 10 7-3.4 7-10 7S2 12 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  ready:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0',
  block:'M5 10h14a1 1 0 0 1 1 1v9H4v-9a1 1 0 0 1 1-1Zm2 0V7a5 5 0 0 1 10 0v3m-5 4v2',
  file:'M14 2H5v20h14V7l-5-5Zm0 0v6h5M9 12h6m-6 4h4',
  terminal:'M3 5h18v14H3zM7 9l3 3-3 3m6 0h4', code:'m8 7-5 5 5 5m8-10 5 5-5 5M14 4l-4 16',
  plus:'M12 5v14M5 12h14', download:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  copy:'M8 8h12v13H8zM16 8V3H3v13h5',
  folder:'M3 5h7l2 3h9v12H3z', grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  robot:'M12 3v4m-8 0h16v13H4zM2 12v3m20-3v3M9 12v2m6-2v2m-5 3h4',
  events:'M2 12h5l3-9 4 18 3-9h5', swap:'m7 9 5-5 5 5M7 15l5 5 5-5',
  pin:'M7 4h10l-1 7 3 3H5l3-3-1-7Zm5 10v7',
  attach:'M20 11 10.5 20.5a5 5 0 0 1-7-7l11-11a3.5 3.5 0 0 1 5 5l-11 11a2 2 0 0 1-3-3L15 6',
  filter:'M3 5h18l-7 8v6l-4 2v-8z', note:'M3 4h18v13H9l-6 4ZM7 9h10m-10 4h6',
  handoff:'M3 7h17l-4-4m4 4-4 4M21 17H4l4 4m-4-4 4-4',
  local:'M3 4h18v13H3zM9 21h6m-3-4v4',
  arrow:'M5 19 19 5M7 5h12v12', stack:'M12 3 2 8l10 5 10-5L12 3Zm-10 9 10 5 10-5M2 16l10 5 10-5',
}
export const icon = (name, size=18) =>
  `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor"
     stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="${PATHS[name] || PATHS.file}"/></svg>`
export const esc = (s='') => String(s ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
export const brand = `<div class="brand"><img src="/icon.svg" width="30" height="30" alt="">Local Tasks</div>`
export const views = {queue:'Queue', graph:'Dependencies', archive:'Artifacts', history:'History'}
export const types = {ready:'Ready', work:'In progress', review:'In review', block:'Blocked', done:'Done', archive:'Archived'}
export const groups = {all:'All', work:'Active', queue:'Ready', block:'Blocked', done:'Done'}
export const priority = {urgent:'Urgent', high:'High', normal:'Normal', low:'Low'}
export const events = {
  project_created:'Project created', project_updated:'Project updated', task_created:'Task created',
  task_claimed:'Task claimed', task_updated:'Task updated', task_finished:'Task completed',
  task_handed_off:'Task handed off', task_reviewed:'Sent for review', task_released:'Task released',
  task_recovered:'Operator returned the task to the queue', task_reopened:'Task reopened',
  dependency_added:'Dependency added', dependency_removed:'Dependency removed',
  relation_added:'Task link added', relation_removed:'Task link removed',
  prerequisite_changed:'Prerequisite changed', artifact_published:'Artifact published', comment:'Comment',
}
export const status = task => task.archived || task.project_archived ? 'archive' : task.status === 'review' ? 'review'
  : task.state === 'queue' ? 'ready' : task.state
export function badge(task) {
  const kind = status(task)
  return `<span class="badge ${kind}">${icon(kind, 14)}${types[kind]}</span>`
}
export function avatar(name) {
  const seed = Array.from(name).reduce((s,c) => s + c.codePointAt(0), 0)
  return `<span class="avatar hue-${seed%6}">${icon('robot',15)}</span>`
}
export function agent(name) {
  return name ? `<span class="agent">${avatar(name)}<span>${esc(name)}</span></span>`
              : '<span class="quiet">Unassigned</span>'
}
export const closeBtn = `<button data-go="close" class="square" aria-label="Close">${icon('close')}</button>`
export const empty = (title, text='', name='queue') => `<div class="empty">
  ${icon(name,28)}<b>${esc(title)}</b>${text && `<span>${esc(text)}</span>`}</div>`
export const dt = (raw, secs=false) => {
  const d = new Date(raw)
  return esc(d.toLocaleString('en-US', {day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',
    second:secs?'2-digit':undefined}))
}
export const bytes = n => n<1024 ? n+' B' : n<1048576 ? (n/1024).toFixed(1)+' KiB' : (n/1048576).toFixed(1)+' MiB'
export const ref = (key, text=key) => `<button class="key link" data-task="${esc(key)}">${esc(text)}</button>`
export const copyBtn = (text,label='Copy') => `<button class="square" data-copy="${esc(text)}"
  aria-label="${esc(label)}" title="${esc(label)}">${icon('copy',15)}</button>`
export const snippet = text => `<div class="snippet"><code>${esc(text)}</code>${copyBtn(text)}</div>`
export function material(a, full=false) {
  return `<button data-artifact="${esc(a.id)}" class="material">
    <span class="file-icon">${icon('file',17)}</span>
    <span class="grow"><b>${esc(a.name)}</b>
    <small>${full ? esc(a.task)+' · '+esc(a.actor)+' · ' : ''}${bytes(a.size)}</small></span>
    <span class="version">v${a.revision}</span>${icon('next',14)}</button>`
}
export function shellDialog(title, content) {
  return `<div class="modal-title"><h2 id="dialog-title">${esc(title)}</h2>${closeBtn}</div>${content}`
}

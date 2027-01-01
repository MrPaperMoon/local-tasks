import {esc,icon,empty,views,shellDialog} from './ui.js'
import {layout,catalog,workers,tabs,queue,graph,archive,history,detail,artifactView,commands,
        createView,config} from './views.js'

const $ = selector => document.querySelector(selector)
const modal = $('#modal')
const app = $('#app')
const s = {view:'queue',filter:'all',worker:'',q:'',selected:'',events:[],assets:[],busy:false}
let generation = 0, detailSerial = 0, noticeTimer
const wide = matchMedia('(min-width: 1180px)')

async function api(method, args, revision) {
  const headers = {'X-Local-Tasks':'1'}
  if (s.scope) headers['X-Local-Scope']=s.scope
  const opts = {headers}
  if (args!==undefined) {
    opts.method='POST'
    opts.body=JSON.stringify(args)
    headers['Content-Type']='application/json'
  }
  if (revision!=null) headers['X-Local-Revision']=String(revision)
  const response = await fetch('api/'+method,opts)
  if (response.status===304) return null
  if (response.ok && method==='download') return response.blob()
  const data=await response.json()
  if (!response.ok) {
    if(s.scope && (['scope_changed','wrong_project'].includes(data.error?.code)
        || (method==='board' && response.status===404))) {
      // Discard all local state, including dialogs, commands and paginated history.
      // Never retry a write against the replacement.
      location.replace('/?area-changed')
    }
    throw new Error(data.error?.message || 'The local server returned an error.')
  }
  return data.unchanged ? null : data
}
function notice(message) {
  const target=$('#notice')
  target.textContent=message
  target.hidden=false
  clearTimeout(noticeTimer)
  noticeTimer=setTimeout(()=>target.hidden=true,4200)
}
function dialog(html) {
  modal.innerHTML=html
  if(!modal.open) modal.showModal()
}
function order(a,b) {
  const rank = {work:0,queue:1,block:2,done:3}
  const pr = {urgent:0,high:1,normal:2,low:3}
  return rank[a.state]-rank[b.state] || pr[a.priority]-pr[b.priority] ||
    (a.due||'~').localeCompare(b.due||'~') || a.number-b.number
}
function filtered() {
  const q=s.q.trim().toLocaleLowerCase()
  return s.tasks.filter(t=>(s.filter==='all' || t.state===s.filter)
    && (!s.worker || s.worker===t.assignee)
    && (!q || [t.key,t.title,t.assignee,...t.tags].some(v=>v.toLocaleLowerCase().includes(q))))
}
function board(data) {
  s.board=data
  if(data.project.archived) {s.worker='';s.filter='all'}
  s.tasks=data.tasks.filter(t=>!t.archived).sort(order)
  s.byKey=new Map(data.tasks.map(t=>[t.key,t]))
}
function nav() {
  document.title=`${s.board.project.key} · ${views[s.view]} · Local Tasks`
  $('#crumb').textContent=views[s.view]
  $('#heading h1').textContent=({queue:'Task queue',history:'Event history'})[s.view] || views[s.view]
  $('.search').hidden=s.view!=='queue'
  for(const a of document.querySelectorAll('[data-nav]')) {
    if(a.dataset.nav===s.view) a.setAttribute('aria-current','page')
    else a.removeAttribute('aria-current')
  }
  $('#workers').innerHTML=workers(s)
}
function hashParts() {
  const [path,query]=location.hash.slice(1).split('?')
  const [view,key]=path.split('/')
  const filterKey=new URLSearchParams(query).get('task')
  return {view:Object.hasOwn(views,view)?view:'queue',key:s.byKey.has(key)?key:'',
          eventKey:s.byKey.has(filterKey)?filterKey:''}
}
function route(first=false) {
  const part=hashParts()
  if(s.view!==part.view) {
    s.filter='all'; s.worker=''; s.q=''; $('#search').value=''
  }
  s.view=part.view
  s.eventKey=part.eventKey
  s.selected=part.key
  if(first && !s.selected && s.view==='queue' && wide.matches && s.tasks.length && !location.hash.includes('queue')) {
    s.selected=s.tasks[0].key
    window.history.replaceState({},'',`#queue/${s.selected}`)
  }
  app.classList.remove('menu-open')
  $('#frame').scrollTop=0
  draw().catch(e=>notice(e.message))
}
function selectTask(key, replace=false) {
  const path=`#${s.view}${key?'/'+key:''}${s.eventKey?'?task='+s.eventKey:''}`
  if (replace) window.history.replaceState({},'',path)
  else if(location.hash!==path) window.history.pushState({},'',path)
  s.selected=key
  for(const row of document.querySelectorAll('.task-row,.node')) {
    row.classList.toggle('selected',row.dataset.task===key)
  }
  drawDetail().catch(e=>notice(e.message))
}
async function drawDetail() {
  const stamp=++detailSerial
  const target=$('#detail')
  target.hidden=!s.selected
  app.classList.toggle('inspect',!!s.selected)
  app.classList.toggle('split',!!s.selected && s.view==='queue')
  if(!s.selected) {
    target.innerHTML=''
    delete target.dataset.key
    return
  }
  const moved=target.dataset.key!==s.selected
  if(moved) target.innerHTML='<div class="starting">Loading task context…</div>'
  try {
    const data=await api('get_context',{key:s.selected})
    if(stamp!==detailSerial) return
    const oldScroll=target.scrollTop
    const expanded=Array.from(target.querySelectorAll('details')).map(d=>d.open)
    target.innerHTML=detail(s,data)
    target.dataset.key=s.selected
    if(!moved) target.querySelectorAll('details').forEach((d,i)=>d.open=!!expanded[i])
    target.scrollTop=moved?0:oldScroll
  } catch(e) {
    if(stamp===detailSerial) {
      target.innerHTML=`<div class="detail-body"><button data-go="back" class="secondary">Close</button><p>${esc(e.message)}</p></div>`
    }
  }
}

function drawQueue() {
  const tasks=filtered()
  if(s.selected && !tasks.find(t=>t.key===s.selected)) selectTask('',true)
  $('#controls').innerHTML=tabs(s)
  $('#content').innerHTML=queue(s,tasks)
  $('#workers').innerHTML=workers(s)
}
async function fetchEvents(after, seq) {
  const data=await api('list_events',{...(s.eventKey?{key:s.eventKey}:{}),
    ...(after?{before:s.events.at(-1).id}:{}), limit:30})
  if(seq!==generation) return
  s.events=after?s.events.concat(data.events):data.events
  s.hasMore=data.has_more
  $('#content').innerHTML=history(s)
}
async function draw(refresh=false) {
  const seq=++generation
  nav()
  const content=$('#content')
  const controls=$('#controls')
  if(s.view==='queue') drawQueue()
  else {
    controls.innerHTML=''
    if (!refresh) content.innerHTML=''
    if(s.view==='graph') {
      content.innerHTML=graph(s)
      const g=$('#graph')
      observer.disconnect()
      if(g) observer.observe(g)
    } else if(s.view==='history') {
      if (s.eventKey) controls.innerHTML=`<a class="worker-chip" href="#history">${esc(s.eventKey)}${icon('close',14)}</a>`
      if(refresh && s.events.length && s.events.length>30) {
        let after=s.events[0].id, data, fresh=[]
        do {
          data=await api('list_events',{...(s.eventKey?{key:s.eventKey}:{}),after,limit:100})
          if(seq!==generation) return
          fresh.push(...data.events)
          if(data.events.length) after=data.events.at(-1).id
        } while(data.has_more)
        s.events=fresh.reverse().concat(s.events)
        content.innerHTML=history(s)
      } else await fetchEvents(false,seq)
    } else if(s.view==='archive') {
      let offset=0, assets=[]
      do {
        const data=await api('list_artifacts',{offset,limit:200})
        if(seq!==generation) return
        assets.push(...data.artifacts)
        offset=data.next_offset
      } while(offset!=null)
      s.assets=assets
      content.innerHTML=archive(s)
    }
  }
  if(seq===generation) await drawDetail()
}

function wires() {
  const svg=$('#wires')
  if(!svg) return
  const bounds=svg.getBoundingClientRect()
  const vertical=innerWidth<=970
  // Work in (flow, cross-axis) coordinates for both orientations.
  const point=(x,y)=>vertical?`${y} ${x}`:`${x} ${y}`
  const boxes=new Map()
  const layers=Array.from(document.querySelectorAll('.layer')).map((el,index)=>{
    let min=Infinity,max=0,end=0,start=Infinity
    for(const node of el.querySelectorAll('.node')) {
      const rect=node.getBoundingClientRect()
      const x=rect.left-bounds.left, y=rect.top-bounds.top
      const box=vertical?{from:y,to:y+rect.height,low:x,high:x+rect.width}
                        :{from:x,to:x+rect.width,low:y,high:y+rect.height}
      min=Math.min(min,box.low)
      max=Math.max(max,box.high)
      start=Math.min(start,box.from)
      end=Math.max(end,box.to)
      boxes.set(node.dataset.task,{...box,index,inputs:[],outputs:[]})
    }
    return {min,max,start,end}
  })
  const edges=s.board.dependencies.filter(e=>boxes.has(e.requires) && boxes.has(e.task))
  for(const e of edges) {
    boxes.get(e.requires).outputs.push(e)
    boxes.get(e.task).inputs.push(e)
  }
  const port=(box,list,e)=>(box.low+box.high)/2 +
    (list.indexOf(e)-(list.length-1)/2)*Math.min(18,(box.high-box.low)/(list.length+1))
  const paths=[]
  for(const e of edges) {
    const a=boxes.get(e.requires), b=boxes.get(e.task)
    const x1=a.to, y1=port(a,a.outputs,e)
    const x2=b.from-4, y2=port(b,b.inputs,e)
    const color=s.byKey.get(e.requires)?.status==='done'?'finished':'pending'
    const first=layers[a.index], last=layers[b.index]
    const curve=(mid,y,end,z)=>`C${point(mid,y)} ${point(mid,z)} ${point(end,z)}`
    let d=`M${point(x1,y1)} `
    if(b.index===a.index+1) {
      d+=curve((first.end+last.start)/2,y1,x2,y2)
    } else {
      // Route a long edge outside the intervening cards rather than underneath them.
      const middle=layers.slice(a.index+1,b.index)
      const start=middle[0].start, end=middle.at(-1).end
      const lower=Math.min(...middle.map(l=>l.min))-9
      const upper=Math.max(...middle.map(l=>l.max))+9
      const lane=(y1+y2)/2<(lower+upper)/2?Math.min(lower,y1):Math.max(upper,y1)
      d+=curve((first.end+start)/2,y1,start,lane)+`L${point(end,lane)}`+
         curve((end+last.start)/2,lane,x2,y2)
    }
    paths.push(`<g class="${color}"><path d="${d}"/>
       <path d="M${point(x2-5,y2-4)} L${point(x2,y2)} L${point(x2-5,y2+4)}"/></g>`)
  }
  svg.innerHTML=paths.join('')
}
const observer=new ResizeObserver(wires)


async function action(el) {
  const a=el.dataset
  if (a.copy!==undefined) {
    await navigator.clipboard.writeText(a.copy)
    notice('Copied')
  } else if (a.task) {
    modal.close()
    selectTask(a.task)
  } else if (a.events) {
    location.hash='history?task='+a.events
  } else if (a.artifact) {
    const art=await api('get_artifact',{id:a.artifact})
    s.artifact=art
    dialog(artifactView(art))
  } else if (a.worker) {
    const name=s.worker===a.worker?'':a.worker
    if(s.view!=='queue') {
      window.history.pushState({},'','#queue')
      s.view='queue'; s.selected=''; s.eventKey=''
    }
    app.classList.remove('menu-open')
    s.worker=name; s.filter='all'; s.q=''; $('#search').value=''
    await draw()
  } else if (a.state) {
    s.filter=a.state
    drawQueue()
  } else if (a.go==='reset') {
    s.worker='';s.filter='all';s.q='';$('#search').value='';drawQueue()
  } else if (a.go==='menu') app.classList.toggle('menu-open')
  else if (a.go==='back') selectTask('')
  else if (a.go==='close') modal.close()
  else if (a.go==='create') dialog(createView())
  else if (a.go==='commands') dialog(commands(s))
  else if (a.go==='config') dialog(config(s.board,await api('config')))
  else if (a.go==='download') {
    const item=s.artifact
    const blob=await api('download',{id:item.id})
    const a=document.createElement('a')
    a.href=URL.createObjectURL(blob)
    a.download=item.name
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),5000)
  } else if (a.go==='more') {
    el.disabled=true
    try { await fetchEvents(true,generation) } finally { el.disabled=false }
  }
}
document.addEventListener('click',e=>{
  const el=e.target.closest('button,[data-go]')
  if(el) action(el).catch(err=>notice(err.message))
  if(e.target.closest('[data-nav]')) {
    app.classList.remove('menu-open')
    if (e.target.closest('[data-nav]').dataset.nav==='queue' && s.view==='queue') {
      s.worker=''; s.filter='all'; s.q=''; $('#search').value=''
      drawQueue()
    }
  }
  if(e.target===modal) {
    const b=modal.getBoundingClientRect()
    if(e.clientX<b.left || e.clientX>b.right || e.clientY<b.top || e.clientY>b.bottom) modal.close()
  }
})
document.addEventListener('keydown',e=>{
  if(modal.open || !s.board) return
  if(e.key==='Escape') {
    if(app.classList.contains('menu-open')) app.classList.remove('menu-open')
    else if(e.target!==$('#search') && s.selected) selectTask('')
  } else if(e.key==='/' && s.view==='queue' && e.target!==$('#search') && !(e.metaKey||e.ctrlKey)) {
    e.preventDefault()
    $('#search').focus()
  }
})
modal.addEventListener('submit',async e=>{
  e.preventDefault()
  const form=e.target
  const button=form.querySelector('.primary')
  try {
    button.disabled=true
    const {key}=await api('projects',Object.fromEntries(new FormData(form)))
    location.assign('/p/'+key+'/')
  } catch(err) {
    form.querySelector('.error').textContent=err.message
    button.disabled=false
  }
})

async function refresh() {
  if(s.busy || document.hidden) return
  s.busy=true
  try {
    if(s.mode==='catalog') {
      const {projects}=await api('projects')
      if(JSON.stringify(projects)!==JSON.stringify(s.projects)) {
        s.projects=projects
        app.innerHTML=catalog(s.projects,s.command)
      }
    } else {
      const data=await api('board',undefined,s.board.revision)
      if(data) {
        if (s.board.project.name!==data.project.name) $('.switch b').textContent=data.project.name
        board(data)
        await draw(true)
      }
    }
    const status=$('.connection')
    if(status) {
      status.innerHTML='<i></i>Local'
      status.classList.remove('offline')
      status.removeAttribute('title')
    }
  } catch(err) {
    const el=$('.connection')
    if(el) {
      el.title=err.message
      el.classList.add('offline')
      el.innerHTML='<i></i>Disconnected'
    }
  } finally {s.busy=false}
}
async function start() {
  const info=await api('info')
  s.scope=info.instance
  s.mode=info.mode; s.command=info.command
  if(location.search==='?area-changed') {
    window.history.replaceState({},'','/')
    notice('Storage changed. The previous board has been closed.')
  }
  if(s.mode==='catalog') {
    s.projects=(await api('projects')).projects
    app.innerHTML=catalog(s.projects,s.command)
  } else {
    board(await api('board'))
    app.innerHTML=layout(s)
    $('#search').addEventListener('input',e=>{s.q=e.target.value;drawQueue()})
    window.addEventListener('hashchange',()=>route())
    route(true)
  }
  document.addEventListener('visibilitychange',refresh)
  setInterval(refresh,4000)
}
start().catch(e=>{
  app.innerHTML=`<main class="catalog">${empty('Could not open the workspace',e.message,'folder')}
    <a class="link" href="/">Back to projects</a></main>`
})

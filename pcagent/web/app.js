const $=s=>document.querySelector(s);
const chat=$('#chat'),input=$('#input'),sendBtn=$('#send');
let els={},items={},busy=false,configured=false,servers=[],PROF={},engine='',effectiveContextBudget=0;
let savedChatDisplay=null,assetRenderer=null,assetFrame=0,assetResize=null,assetScene=null,assetViewSeq=0;
const NAMES={list_media:'Просмотр медиафайлов',make_video:'Создание видео',make_voice:'Озвучка',check_video:'Проверка видео',publish_project:'Публикация',check_page:'Автопроверка страницы',screenshot_page:'Скриншот',read_document:'Чтение документа',create_docx:'Создание Word',create_xlsx:'Создание Excel',web_search:'Поиск в интернете',fetch_url:'Чтение страницы',open_preview:'Предпросмотр',preview_errors:'Ошибки страницы',list_dir:'Просмотр папки',read_file:'Чтение файла',write_file:'Запись файла',edit_file:'Правка файла',make_dir:'Создание папки',move_file:'Перемещение',delete_file:'Удаление',search:'Поиск',run_command:'Команда',run_blender:'Запуск Blender',generate_3d_model:'Генерация 3D-модели',create_pixel_art:'Создание пиксель-арта'};
const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
function md(s){return s.split('```').map((p,i)=>{
  if(i%2)return '<pre><code>'+esc(p.replace(/^[\w+#.-]*\n/,''))+'</code></pre>';
  return esc(p).replace(/`([^`\n]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/^#{1,4} (.*)$/gm,'<b>$1</b>').replace(/\n/g,'<br>');
}).join('');}
async function api(p,b){try{const r=await fetch('/api/'+p,{method:'POST',headers:{'X-Token':TOKEN,'Content-Type':'application/json'},body:JSON.stringify(b||{})});return await r.json();}catch(e){return {error:String(e)};}}
function toast(t){const e=$('#toast');e.classList.remove('show');e.textContent=t;e.style.display='block';void e.offsetWidth;e.classList.add('show');clearTimeout(e.hideTimer);e.hideTimer=setTimeout(()=>{e.classList.remove('show');setTimeout(()=>{if(!e.classList.contains('show'))e.style.display='none';},220);},3500);}
const brief=a=>{a=a||{};return a.path||a.command||a.pattern||(a.src?a.src+' → '+a.dst:'')||'';};
const editorFiles=new Map();
let activeEditorPath='';
let editorWorkspace='';
function editorMaySwitchWorkspace(){
  const files=[...editorFiles.values()];
  if(files.some(file=>file.saving)){toast('Дождись завершения сохранения файла.');return false;}
  return !files.some(file=>file.dirty)||confirm('В редакторе есть несохранённые изменения. Закрыть их и сменить проект?');
}
function editorResetWorkspace(workspace){
  if(editorWorkspace&&editorWorkspace!==workspace&&editorFiles.size){
    editorFiles.clear();activeEditorPath='';
    $('#editor-content').value='';$('#editor-content').disabled=true;$('#editor-path').textContent='Открой файл из дерева проекта';
    $('#editor-status').textContent='';$('#editor-save').disabled=true;$('#editor-open-external').disabled=true;
    editorRenderTabs();
    toast('Рабочая папка изменилась: вкладки редактора закрыты.');
  }
  editorWorkspace=workspace;
}
function workbenchShow(panel){
  $('#workbench').style.display='flex';
  $('#hello').style.display='none';
  const isEditor=panel==='editor';
  $('#editor-panel').hidden=!isEditor;
  $('#terminal-panel').hidden=isEditor;
  $('#editor-tab').classList.toggle('active',isEditor);
  $('#terminal-tab').classList.toggle('active',!isEditor);
}
function editorRenderTabs(){
  const box=$('#editor-tabs');box.innerHTML='';
  editorFiles.forEach((file,path)=>{
    const tab=document.createElement('div');tab.className='editor-file-tab'+(path===activeEditorPath?' active':'');
    const select=document.createElement('button');select.className='editor-file-name';select.textContent=path.split('/').pop()+(file.dirty?' •':'');
    select.title=path;select.onclick=()=>editorSelect(path);
    const close=document.createElement('button');close.className='editor-file-close';close.textContent='×';close.title='Закрыть файл';
    close.onclick=()=>editorClose(path);
    tab.append(select,close);box.appendChild(tab);
  });
}
function editorSelect(path){
  const file=editorFiles.get(path);if(!file)return;
  activeEditorPath=path;$('#editor-content').disabled=false;$('#editor-content').value=file.content;
  $('#editor-path').textContent=path;$('#editor-status').textContent=file.dirty?'Изменён':'Сохранён';
  $('#editor-save').disabled=!file.dirty||file.saving;
  $('#editor-open-external').disabled=file.isNew;
  editorRenderTabs();workbenchShow('editor');
}
function editorClose(path){
  const file=editorFiles.get(path);if(!file)return;
  if(file.saving){toast('Дождись завершения сохранения файла.');return;}
  if(file.dirty&&!confirm('Закрыть файл с несохранёнными изменениями?'))return;
  editorFiles.delete(path);
  if(activeEditorPath===path)activeEditorPath=editorFiles.size?[...editorFiles.keys()].pop():'';
  if(activeEditorPath)editorSelect(activeEditorPath);
  else{
    $('#editor-content').value='';$('#editor-content').disabled=true;$('#editor-path').textContent='Открой файл из дерева проекта';
    $('#editor-status').textContent='';$('#editor-save').disabled=true;$('#editor-open-external').disabled=true;
    editorRenderTabs();
  }
}
async function editorOpen(path){
  if(editorFiles.has(path)){editorSelect(path);return;}
  const r=await api('editor_read',{path});
  if(r.error){toast(r.error);return;}
  const content=r.content.replace(/\r\n/g,'\n');
  editorFiles.set(r.path,{path:r.path,content,original:content,hash:r.hash,newline:r.newline||'\n',dirty:false,saving:false});
  editorSelect(r.path);
}
function editorCreate(){
  const path=prompt('Путь нового файла относительно рабочей папки (например, notes.txt):');
  if(!path)return;
  const normalized=path.replace(/\\/g,'/').replace(/^\.\/+/,'');
  if(editorFiles.has(normalized)){editorSelect(normalized);return;}
  editorFiles.set(normalized,{path:normalized,content:'',original:'',hash:'',newline:'\n',dirty:true,saving:false,isNew:true});
  editorSelect(normalized);
  $('#editor-content').focus();
}
async function editorSave(){
  const file=editorFiles.get(activeEditorPath);if(!file||!file.dirty||file.saving)return;
  const content=$('#editor-content').value;
  const savedContent=file.newline==='\r\n'?content.replace(/\r?\n/g,'\r\n'):content;
  file.saving=true;$('#editor-save').disabled=true;$('#editor-status').textContent='Сохранение… проверь подтверждение изменений в чате';
  const r=await api('editor_save',{path:file.path,content:savedContent,hash:file.hash});
  file.saving=false;
  if(r.error){
    if(activeEditorPath===file.path){
      $('#editor-status').textContent=r.declined?'Изменения отклонены':'Ошибка сохранения';
      $('#editor-save').disabled=false;
    }
    toast(r.error);return;
  }
  file.hash=r.hash;file.original=content;file.content=content;file.dirty=false;file.isNew=false;
  if(activeEditorPath===file.path){
    $('#editor-status').textContent='Сохранён';$('#editor-save').disabled=true;$('#editor-open-external').disabled=false;
  }
  editorRenderTabs();
}
$('#editor-content').addEventListener('input',()=>{
  const file=editorFiles.get(activeEditorPath);if(!file)return;
  file.content=$('#editor-content').value;file.dirty=file.content!==file.original;
  $('#editor-status').textContent=file.dirty?'Есть несохранённые изменения':'Сохранён';
  $('#editor-save').disabled=!file.dirty||file.saving;editorRenderTabs();
});
$('#editor-content').addEventListener('keydown',e=>{
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){e.preventDefault();editorSave();}
  else if(e.key==='Tab'){e.preventDefault();const el=e.target,start=el.selectionStart,end=el.selectionEnd;
    el.setRangeText('  ',start,end,'end');el.dispatchEvent(new Event('input',{bubbles:true}));}
});
$('#editor-save').onclick=editorSave;
$('#editor-new').onclick=editorCreate;
$('#editor-tab').onclick=()=>workbenchShow('editor');
$('#terminal-tab').onclick=()=>workbenchShow('terminal');
$('#workbench-close').onclick=()=>{$('#workbench').style.display='none';};
$('#editor-open-external').onclick=async()=>{if(activeEditorPath){const r=await api('open',{path:activeEditorPath});if(r.error)toast(r.error);}};
function scrollDown(force){if(force||chat.scrollHeight-chat.scrollTop-chat.clientHeight<160)chat.scrollTop=chat.scrollHeight;}
function fillTool(el,it){
  const done=it.result!==null&&it.result!==undefined;
  el.innerHTML='<summary>'+(done?'✓':'⏳')+' <b>'+esc(NAMES[it.name]||it.name)+'</b> <span class="br">'+esc(brief(it.args).slice(0,90))+'</span>'+(it.undo?'<button class="ub">↩ Отменить</button>':'')+(it.undone?' <span class="dim">↩ отменено</span>':'')+'</summary><pre>'+esc(JSON.stringify(it.args,null,1).slice(0,3000))+'</pre>'+(done?'<pre class="res">'+esc(it.result)+'</pre>':'');
  if(done&&typeof it.result==='string'){
    const match=it.result.match(/^(?:3D-модель создана|Пиксель-арт создан): ([^\r\n]+)$/m);
    if(match){
      const path=match[1].trim();
      const open=document.createElement('button');open.className='open-generated';
      open.textContent=it.name==='generate_3d_model'?'Открыть GLB':'Открыть PNG';
      open.onclick=async()=>{const r=await api('open',{path});if(r.error)toast(r.error);};
      el.appendChild(open);
    }
  }
}
function fillConfirm(el,it){
  el.className='confirm '+it.state;
  let h='<div>'+(it.state==='pending'?'❓ ':it.state==='yes'?'✅ ':'⛔ ')+esc(it.title)+'</div>';
  if(it.detail)h+='<pre>'+esc(it.detail)+'</pre>';
  if(it.state==='pending')h+='<div class="btns"><button data-a="yes">Разрешить</button><button data-a="always">Всегда разрешать</button><button data-a="no" class="no">Отклонить</button></div>';
  el.innerHTML=h;
  el.querySelectorAll('button').forEach(b=>b.onclick=()=>api('confirm',{id:it.id,answer:b.dataset.a}));
}
function fillDiff(el,it){renderDiff(el,it,body=>api('diff_answer',Object.assign({id:it.id},body)));}
function fillPlan(el,it){
  el.className='plan '+it.state;
  if(it.state==='pending'){
    el.innerHTML='<b>📋 План действий</b><div class="dim">Можно отредактировать шаги перед запуском.</div><textarea></textarea><div class="btns row"><button class="go">✅ Выполнять</button><button class="no">Отклонить</button></div>';
    const ta=el.querySelector('textarea');ta.value=it.steps;
    el.querySelector('.go').onclick=()=>api('plan',{id:it.id,answer:'yes',text:ta.value});
    el.querySelector('.no').onclick=()=>api('plan',{id:it.id,answer:'no'});
  }else el.innerHTML='<b>'+(it.state==='yes'?'✅ План утверждён':'⛔ План отклонён')+'</b><pre>'+esc(it.steps)+'</pre>';
}
function fillSummary(el,it){
  el.className='task-summary';
  el.innerHTML='';
  const files=it.files||[];
  const title=document.createElement('b');title.textContent=`Готово · файлы в задаче: ${files.length}`;el.appendChild(title);
  const list=document.createElement('ul');
  files.slice(0,12).forEach(file=>{
    const path=typeof file==='string'?file:file.path;
    const row=document.createElement('li');row.className='task-summary-file';
    const name=document.createElement('span');name.textContent=path;row.appendChild(name);
    if(typeof file==='string'||file.openable){
      const open=document.createElement('button');open.textContent='Открыть';open.onclick=async()=>{const r=await api('open',{path});if(r.error)toast(r.error);};
      row.appendChild(open);
    }
    list.appendChild(row);
  });
  if(files.length>12){const more=document.createElement('li');more.className='dim';more.textContent=`И ещё файлов: ${files.length-12}`;list.appendChild(more);}
  el.appendChild(list);
  if(it.undo_task){
    const undo=document.createElement('button');undo.className='task-undo';undo.dataset.taskUndo=it.undo_task;
    undo.textContent='↩ Отменить все изменения задачи';el.appendChild(undo);
  }else if(it.undone){
    const status=document.createElement('span');status.className='dim';status.textContent='↩ Изменения задачи отменены';el.appendChild(status);
  }
}
function showCtx(c){const el=$('#ctx');if(!c){el.textContent='';return;}effectiveContextBudget=c.budget||0;el.textContent='Контекст '+c.pct+'%'+(c.warning?' ⚠':'');el.title=c.warning||'';el.style.color=c.pct>=80?'var(--bad)':c.pct>=60?'var(--warn)':'var(--dim)';}
function fmtN(n){if(n>=1e6)return (n/1e6).toFixed(n%1e6?1:0)+'M';if(n>=1e3)return (n/1e3).toFixed(n%1e3?1:0)+'k';return String(n);}
function showUsage(u){const used=u?(Number(u.prompt||0)+Number(u.completion||0)):0;$('#usage').textContent=used||effectiveContextBudget?('Токены '+fmtN(used)+' / '+fmtN(effectiveContextBudget)+(u&&u.cost!=null?' · ≈$'+u.cost.toFixed(4):'')):'';}
function hostUrl(u){try{const x=new URL(u);x.hostname=location.hostname;return x.href;}catch(e){return u;}}
function refreshPendingStatus(){
  const pending=Object.values(items).filter(it=>['confirm','plan','diff'].includes(it.role)&&it.state==='pending');
  const button=$('#pending-status');
  button.hidden=!pending.length;
  button.textContent=pending.length===1?'Нужно ваше решение':`Нужно ваше решение · ${pending.length}`;
  button.onclick=()=>{
    const item=items[pending[0].id],el=els[item.id];
    if(el){
      el.scrollIntoView({block:'center',behavior:'smooth'});
      const action=el.querySelector('button');
      if(action)action.focus({preventScroll:true});
    }
  };
}
function addItem(it){
  let el;
  if(it.role==='user'){el=document.createElement('div');el.className='msg user';el.textContent=it.text;}
  else if(it.role==='assistant'){el=document.createElement('div');el.className='msg bot';el.dataset.raw=it.text||'';el.innerHTML=md(el.dataset.raw);}
  else if(it.role==='tool'){el=document.createElement('details');el.className='tool';fillTool(el,it);}
  else if(it.role==='confirm'){el=document.createElement('div');fillConfirm(el,it);}
  else if(it.role==='image'){el=document.createElement('div');el.className='linkcard';el.innerHTML='📷 '+esc(it.title)+'<br><img style="max-width:100%;border-radius:8px;margin-top:6px;cursor:zoom-in" src="'+esc(it.url)+'?t='+TOKEN+'">';el.querySelector('img').onclick=e=>window.open(e.target.src,'_blank');}
  else if(it.role==='plan'){el=document.createElement('div');fillPlan(el,it);}
  else if(it.role==='diff'){el=document.createElement('div');fillDiff(el,it);}
  else if(it.role==='summary'){el=document.createElement('section');fillSummary(el,it);}
  else if(it.role==='link'){el=document.createElement('div');el.className='linkcard';el.innerHTML='▶ <a target="_blank" rel="noopener" href="'+esc(hostUrl(it.url))+'">Открыть в браузере: '+esc(it.title)+'</a>';}
  else{el=document.createElement('div');el.className=it.role;el.textContent=it.text;}
  items[it.id]=it;els[it.id]=el;chat.appendChild(el);refreshPendingStatus();
  $('#hello').style.display='none';scrollDown(it.role==='user');
}
function renderTree(list){
  const t=$('#tree');t.innerHTML='';
  if(!list.length){t.innerHTML='<div class="dim">Пока пусто</div>';return;}
  list.forEach(f=>{const d=document.createElement('div');d.style.paddingLeft=(f.depth*13+4)+'px';
    d.textContent=(f.d?'📁 ':'📄 ')+f.p.split('/').pop();d.title=f.p;
    d.onclick=async()=>{if(f.d){const r=await api('open',{path:f.p});if(r.error)toast(r.error);}else{editorOpen(f.p);setSidebarOpen(false);}};
    t.appendChild(d);});
}
function assetUrl(path){return '/assets/'+path.split('/').map(encodeURIComponent).join('/')+'?t='+encodeURIComponent(TOKEN);}
async function gamedevRefresh(){
  const r=await api('gamedev_status');
  if(r.error){$('#gamedev-status-text').textContent=r.error;return;}
  $('#gamedev-status-text').textContent=r.status==='running'?('Запущен'+(r.pid?' · PID '+r.pid:'')):
    (r.status==='failed'?'Завершился с ошибкой':'Проект не запущен');
  $('#gamedev-url').textContent=r.url?'Адрес: '+r.url:'';
  $('#gamedev-log').textContent=(r.log||[]).join('\n')||'Лога процесса нет.';
}
async function gamedevAction(action,extra){
  const r=await api(action,extra||{});
  if(r.error){toast(r.error);return;}
  if(r.message)$('#gamedev-log').textContent=r.message;
  await gamedevRefresh();
}
$('#gamedev-start').onclick=()=>gamedevAction('gamedev_start',{
  project_path:$('#gamedev-path').value.trim(),type:$('#gamedev-type').value});
$('#gamedev-reload').onclick=()=>gamedevAction('gamedev_reload');
$('#gamedev-stop').onclick=()=>gamedevAction('gamedev_stop');
$('#gamedev-tools').onclick=async()=>{
  const r=await api('gamedev_tools');
  if(r.error){toast(r.error);return;}
  const box=$('#gamedev-tools-status');box.innerHTML='';
  Object.entries(r.tools||{}).forEach(([name,item])=>{
    const row=document.createElement('div');
    row.textContent=name+': '+item.status+(item.available?'':' · '+item.install_hint)+' ';
    if(!item.available){
      const install=document.createElement('button');install.type='button';install.textContent='Установить';
      install.onclick=()=>showGamedevInstall(name,item.install_hint);row.appendChild(install);
    }
    box.appendChild(row);
  });
};
let gamedevInstallTool='';
async function showGamedevInstall(tool,hint){
  const r=await api('gamedev_install',{tool,confirmed:false});
  gamedevInstallTool=tool;
  $('#gamedev-install-title').textContent='Установка: '+tool+' · '+hint;
  $('#gamedev-install-command').textContent=r.command||hint;
  $('#gamedev-tool-install').hidden=false;
}
$('#gamedev-install-confirm').onclick=async()=>{
  if(!gamedevInstallTool)return;
  if(!confirm('Подтвердить установку '+gamedevInstallTool+' и внешнего установщика?'))return;
  const r=await api('gamedev_install',{tool:gamedevInstallTool,confirmed:true});
  $('#gamedev-install-command').textContent=r.message||'Установка не запущена автоматически.';
};
$('#gamedev-install-cancel').onclick=()=>{$('#gamedev-tool-install').hidden=true;gamedevInstallTool='';};
$('#gamedev-checks').onclick=async()=>{
  const path=$('#gamedev-path').value.trim();
  const r=await api('gamedev_checks',{paths:path?[path]:[]});
  if(r.error){$('#gamedev-check-report').textContent=r.error;return;}
  const passed=(r.passed||[]).length,failed=(r.failed||[]).length,skipped=(r.skipped||[]).length;
  $('#gamedev-check-report').textContent=`Проверки: прошли ${passed}, упали ${failed}, пропущены ${skipped}.`;
  $('#gamedev-log').textContent=JSON.stringify(r,null,2);
};
$('#gamedev-playtest').onclick=async()=>{
  const path=$('#gamedev-path').value.trim();
  if(!path){toast('Укажи путь к HTML-файлу для playtest');return;}
  const r=await api('gamedev_playtest',{html_path:path});
  const report=r.report||r.error||'Playtest завершён.';
  $('#gamedev-log').textContent=report;
  const consoleMatch=report.match(/Ошибки console:\n([\s\S]*?)(?=\nОшибки страницы:|$)/);
  const pageMatch=report.match(/Ошибки страницы:\n([\s\S]*?)(?=\nСкриншоты:|$)/);
  $('#gamedev-console-errors').textContent=consoleMatch?consoleMatch[1].trim(): 'Ошибок console нет.';
  $('#gamedev-page-errors').textContent=pageMatch?pageMatch[1].trim(): 'Ошибок страницы нет.';
  const shots=report.match(/Скриншоты: ([^\n]+)/);
  const box=$('#gamedev-shots');box.innerHTML='';
  if(shots){
    shots[1].split(/,\s*/).forEach(entry=>{
      const parts=entry.split('='),name=parts[0],file=parts.slice(1).join('=');
      if(file){
        const link=document.createElement('a');link.target='_blank';link.rel='noopener';
        link.href='/shots/'+file.split('/').pop();link.textContent=name+' — '+file;box.appendChild(link);box.appendChild(document.createElement('br'));
      }
    });
  }
};
async function loadAssets(){
  const status=$('#assets-status'),grid=$('#assets-grid');
  status.textContent='Загружаю список ассетов…';grid.innerHTML='';
  const r=await api('assets_list');
  if(r.error){status.textContent=r.error;return;}
  const allAssets=r.assets||[];
  const kind=document.querySelector('.assets-tabs button.active')?.dataset.assetKind||'all';
  const query=($('#assets-search').value||'').trim().toLowerCase();
  const assets=allAssets.filter(asset=>(kind==='all'||asset.kind===kind)&&
    (!query||asset.path.toLowerCase().includes(query)));
  status.textContent=assets.length?`Файлов: ${assets.length}${r.truncated?' · показана первая часть списка':''}`:'В assets/ пока нет изображений или GLB-моделей.';
  assets.forEach(asset=>{
    const card=document.createElement('article');card.className='asset-card';
    const button=document.createElement('button');button.className='asset-open';button.type='button';
    button.setAttribute('aria-label',(asset.kind==='model'?'Открыть 3D-модель ':'Открыть изображение ')+asset.path);
    if(asset.kind==='image'||asset.kind==='texture'){
      const image=document.createElement('img');image.src=assetUrl(asset.path);image.alt=asset.path;image.loading='lazy';
      button.appendChild(image);
    }else if(asset.kind==='audio'){
      const audio=document.createElement('span');audio.className='asset-model-icon';audio.textContent='♪';button.appendChild(audio);
    }else{
      const model=document.createElement('span');model.className='asset-model-icon';model.textContent='3D';button.appendChild(model);
    }
    const name=document.createElement('span');name.className='asset-name';name.textContent=asset.path.split('/').pop();name.title=asset.path;
    const kindName={image:'Изображение',texture:'Текстура',model:'3D-модель',audio:'Звук'}[asset.kind]||'Ассет';
    const details=[kindName,asset.format,asset.resolution,Math.ceil(asset.size/1024)+' КБ'].filter(Boolean).join(' · ');
    const info=document.createElement('span');info.className='dim';info.textContent=details;
    button.onclick=()=>openAsset(asset);
    const use=document.createElement('button');use.type='button';use.className='asset-use';
    use.textContent='Использовать в чате';
    use.onclick=()=>quickPrompt('Используй ассет '+JSON.stringify(asset.path)+' в задаче по этому игровому проекту.');
    card.append(button,name,info,use);grid.appendChild(card);
  });
  if(r.truncated)status.textContent+=' · список ограничен 300 файлами';
}
function disposeAssetRenderer(){
  if(assetFrame)cancelAnimationFrame(assetFrame);
  assetFrame=0;
  if(assetResize)window.removeEventListener('resize',assetResize);
  assetResize=null;
  if(assetScene)disposeAssetScene(assetScene);
  assetScene=null;
  if(assetRenderer)assetRenderer.dispose();
  assetRenderer=null;
}
function disposeAssetScene(root){
  root.traverse(object=>{
    if(object.geometry)object.geometry.dispose();
    if(object.material)(Array.isArray(object.material)?object.material:[object.material]).forEach(material=>{
      Object.values(material).forEach(value=>{if(value&&value.isTexture)value.dispose();});
      material.dispose();
    });
  });
}
async function openAsset(asset){
  closeAssetViewer();
  const generation=assetViewSeq;
  $('#asset-viewer-title').textContent=asset.path;
  $('#asset-viewer-status').textContent='';
  $('#asset-viewer').style.display='flex';
  const image=$('#asset-viewer-image'),stage=$('#asset-model-stage'),audio=$('#asset-viewer-audio');
  image.hidden=!['image','texture'].includes(asset.kind);stage.hidden=asset.kind!=='model';audio.hidden=asset.kind!=='audio';
  if(asset.kind==='image'||asset.kind==='texture'){
    image.src=assetUrl(asset.path);
    image.onerror=()=>{$('#asset-viewer-status').textContent='Не удалось загрузить изображение.';};
    return;
  }
  if(asset.kind==='audio'){
    audio.src=assetUrl(asset.path);
    $('#asset-viewer-status').textContent='Воспроизведение звука.';
    return;
  }
  $('#asset-viewer-status').textContent='Загружаю Three.js и GLB-модель… Для этого нужен доступ к CDN.';
  try{
    const THREE=await import('three');
    const {GLTFLoader}=await import('three/addons/loaders/GLTFLoader.js');
    if(generation!==assetViewSeq)return;
    const canvas=$('#asset-model-canvas');
    const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});
    renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,2));
    assetRenderer=renderer;
    const scene=new THREE.Scene();assetScene=scene;
    scene.background=new THREE.Color('#11151e');
    scene.add(new THREE.HemisphereLight(0xffffff,0x35405b,2));
    const keyLight=new THREE.DirectionalLight(0xffffff,2.2);keyLight.position.set(4,6,5);scene.add(keyLight);
    const camera=new THREE.PerspectiveCamera(42,1,0.01,1000);camera.position.set(3,2.4,4);
    let model=null;
    const resize=()=>{
      const width=Math.max(1,stage.clientWidth),height=Math.max(1,stage.clientHeight);
      renderer.setSize(width,height,false);camera.aspect=width/height;camera.updateProjectionMatrix();
    };
    assetResize=resize;window.addEventListener('resize',resize);resize();
    new GLTFLoader().load(assetUrl(asset.path),gltf=>{
      if(generation!==assetViewSeq){disposeAssetScene(gltf.scene);return;}
      model=gltf.scene;
      const bounds=new THREE.Box3().setFromObject(model),center=bounds.getCenter(new THREE.Vector3());
      const size=bounds.getSize(new THREE.Vector3()),largest=Math.max(size.x,size.y,size.z,0.001);
      model.position.sub(center);model.scale.setScalar(2.6/largest);scene.add(model);
      camera.position.set(3.2,2.4,4.2);camera.lookAt(0,0,0);
      const select=$('#asset-model-objects');select.innerHTML='';
      const objects=[];model.traverse(object=>{if(object.isObject3D&&object!==model){objects.push(object);}});
      (objects.length?objects:[model]).forEach((object,index)=>{
        const option=document.createElement('option');option.value=String(index);option.textContent=object.name||('Объект '+(index+1));select.appendChild(option);
      });
      let selected=objects[0]||model;
      const syncFields=()=>{
        $('#asset-pos-x').value=selected.position.x.toFixed(3);$('#asset-pos-y').value=selected.position.y.toFixed(3);$('#asset-pos-z').value=selected.position.z.toFixed(3);
        $('#asset-rot-x').value=(selected.rotation.x*180/Math.PI).toFixed(1);$('#asset-rot-y').value=(selected.rotation.y*180/Math.PI).toFixed(1);$('#asset-rot-z').value=(selected.rotation.z*180/Math.PI).toFixed(1);
        $('#asset-scale').value=selected.scale.x.toFixed(3);
      };
      select.onchange=()=>{const index=Number(select.value);selected=(objects[index]||model);syncFields();};
      syncFields();
      const raycaster=new THREE.Raycaster(),pointer=new THREE.Vector2();
      canvas.addEventListener('pointerdown',event=>{
        if(generation!==assetViewSeq)return;
        const rect=canvas.getBoundingClientRect();
        pointer.x=((event.clientX-rect.left)/Math.max(1,rect.width))*2-1;
        pointer.y=-((event.clientY-rect.top)/Math.max(1,rect.height))*2+1;
        raycaster.setFromCamera(pointer,camera);
        const intersections=raycaster.intersectObject(model,true);
        if(!intersections.length)return;
        let hit=intersections[0].object,index=-1;
        while(hit&&hit!==scene){
          index=objects.indexOf(hit);
          if(index>=0)break;
          hit=hit.parent;
        }
        if(index>=0){select.value=String(index);selected=objects[index];syncFields();
          $('#asset-viewer-status').textContent='Выбран объект: '+(selected.name||'Объект '+(index+1));}
      });
      ['asset-pos-x','asset-pos-y','asset-pos-z'].forEach((id,axis)=>{
        $('#'+id).oninput=e=>{selected.position.setComponent(axis,Number(e.target.value)||0);};
      });
      ['asset-rot-x','asset-rot-y','asset-rot-z'].forEach((id,axis)=>{
        $('#'+id).oninput=e=>{selected.rotation.setComponent(axis,(Number(e.target.value)||0)*Math.PI/180);};
      });
      $('#asset-scale').oninput=e=>{const scale=Number(e.target.value)||1;selected.scale.set(scale,scale,scale);};
      const grid=new THREE.GridHelper(10,20,'#5d728f','#263247');scene.add(grid);
      const ground=new THREE.Mesh(new THREE.PlaneGeometry(10,10),new THREE.MeshStandardMaterial({color:'#151a24',roughness:1}));
      ground.rotation.x=-Math.PI/2;ground.position.y=-1.3;scene.add(ground);
      $('#asset-grid').onchange=e=>{grid.visible=e.target.checked;};
      $('#asset-ground').onchange=e=>{ground.visible=e.target.checked;};
      $('#asset-light').onchange=e=>{scene.traverse(object=>{if(object.isLight)object.visible=e.target.checked;});};
      $('#asset-reset-camera').onclick=()=>{camera.position.set(3.2,2.4,4.2);camera.lookAt(0,0,0);};
      $('#asset-center-model').onclick=()=>{const box=new THREE.Box3().setFromObject(model);const c=box.getCenter(new THREE.Vector3());model.position.sub(c);camera.lookAt(0,0,0);syncFields();};
      $('#asset-save-scene').onclick=async()=>{
        const sceneObjects=(objects.length?objects:[model]).map((object,index)=>({
          index,name:object.name||('Объект '+(index+1)),
          position:[object.position.x,object.position.y,object.position.z],
          rotation:[object.rotation.x*180/Math.PI,object.rotation.y*180/Math.PI,object.rotation.z*180/Math.PI],
          scale:[object.scale.x,object.scale.y,object.scale.z]
        }));
        const r=await api('gamedev_save_scene',{asset:asset.path,scene:{
          objects:sceneObjects,camera:{position:[camera.position.x,camera.position.y,camera.position.z]}
        }});
        $('#asset-viewer-status').textContent=r.message||r.error||'Сцена сохранена.';
      };
      $('#asset-viewer-status').textContent='Модель загружена · объект можно выбрать и изменить.';
    },undefined,error=>{
      if(generation===assetViewSeq)$('#asset-viewer-status').textContent='Не удалось прочитать GLB: '+String(error&&error.message||error);
    });
    const animate=()=>{
      if(generation!==assetViewSeq)return;
      if(model)model.rotation.y+=0.005;
      renderer.render(scene,camera);assetFrame=requestAnimationFrame(animate);
    };
    animate();
  }catch(error){
    if(generation===assetViewSeq)$('#asset-viewer-status').textContent='Предпросмотр недоступен: не удалось загрузить Three.js. Проверь подключение к интернету. '+String(error&&error.message||error);
  }
}
function closeAssetViewer(){
  assetViewSeq++;disposeAssetRenderer();
  $('#asset-viewer').style.display='none';
  $('#asset-viewer-image').removeAttribute('src');
  $('#asset-viewer-audio').pause();
  $('#asset-viewer-audio').removeAttribute('src');
}
$('#assets-refresh').onclick=loadAssets;
$('#assets-search').oninput=loadAssets;
document.querySelectorAll('.assets-tabs button').forEach(button=>{
  button.onclick=()=>{
    document.querySelectorAll('.assets-tabs button').forEach(item=>item.classList.remove('active'));
    button.classList.add('active');loadAssets();
  };
});
$('#asset-viewer-close').onclick=closeAssetViewer;
$('#asset-viewer').addEventListener('click',event=>{if(event.target===$('#asset-viewer'))closeAssetViewer();});
function setBusy(b,l){busy=b;if(l!==undefined)engine=l;sendBtn.textContent=b?'Стоп':'Отправить';sendBtn.className=b?'stop':'';$('#stt').setAttribute('aria-busy',String(b));$('#stt').textContent=b?'Агент работает'+(engine?' ('+engine+')':'')+'…':'';}
function renderProfiles(p,mode){
  PROF=p||{};const box=$('#pm');box.innerHTML='';
  [['cloud','☁ Облако'],['local','💻 Локально']].forEach(([k,label])=>{
    if(!PROF[k])return;
    const d=document.createElement('div');d.innerHTML='<div class="dim">'+label+' — модель'+(PROF[k].tools==='text'?' · текстовый режим':'')+'</div>';
    const i=document.createElement('input');i.type='text';i.setAttribute('list','models');i.value=PROF[k].model||'';
    i.onfocus=async()=>{const r=await api('models',{profile:k});if(r.error){toast(r.error);return;}const dl=$('#models');dl.innerHTML='';(r.models||[]).forEach(m=>{const o=document.createElement('option');o.value=m;dl.appendChild(o);});};
    i.onchange=()=>api('model',{profile:k,model:i.value});
    d.appendChild(i);box.appendChild(d);
  });
  const m=$('#mode');m.options[0].disabled=Object.keys(PROF).length<2;m.options[1].disabled=!PROF.cloud;m.options[2].disabled=!PROF.local;m.value=mode||'auto';
}
async function loadCreative3d(){
  const r=await api('creative_3d');
  if(r.error){$('#creative3d-status').textContent=r.error;return;}
  $('#creative3d-provider').value=r.provider||'meshy';
  $('#replicate-model').value=r.replicate_model||'';
  $('#creative3d-status').textContent='Meshy: '+(r.meshy_configured?'ключ настроен':'ключ не задан')+
    ' · Replicate: '+(r.replicate_configured?'токен настроен':'токен не задан');
}
function onEvent(e){
  if(e.type==='snapshot'){
    loadCreative3d();
    editorResetWorkspace(e.workspace);
    $('#ws').textContent=e.workspace;$('#auto').checked=e.auto;$('#plan').checked=e.plan;$('#pin').value=e.prices[0]??'';$('#pout').value=e.prices[1]??'';renderProfiles(e.profiles,e.mode);
    chat.innerHTML='';els={};items={};e.transcript.forEach(addItem);
    refreshPendingStatus();
    $('#hello').style.display=e.transcript.length?'none':'block';
    $('#perr').style.display='none';$('#verify').checked=!!e.verify;renderReview(e);showRag(e.rag);$('#sbmode').value=e.sandbox||'guard';$('#autopilot').disabled=!e.autopilot_enabled;$('#autopilot').title=e.autopilot_enabled?'':'Автопилот отключён (см. config.json: autopilot_enabled)';showCtx(e.ctx);$('#ctxlocal').value=(e.profiles.local&&e.profiles.local.ctx)||'';$('#ctxcloud').value=(e.profiles.cloud&&e.profiles.cloud.ctx)||'';$('#autopilot').checked=!!e.autopilot;$('#forcetext').checked=!!e.force_text;const dk=e.docker||{};$('#dockon').checked=!!dk.on;$('#dockimg').value=dk.image||'';$('#docknet').checked=dk.net===false;
    showUsage(e.usage);
    renderTunnel(e.tunnel||{});
    const presets=[100,1000,8000,16000,32000,64000,128000,200000,500000,1000000];
    const budget=Number(e.token_budget||200000);
    let presetIndex=presets.reduce((best,v,i)=>Math.abs(v-budget)<Math.abs(presets[best]-budget)?i:best,7);
    $('#token-budget').value=String(presetIndex);
    updateTokenBudget(presets[presetIndex]);
    $('#confirm-mode').value=e.confirm_mode||'danger';
    $('#trusted-folder').checked=!!e.trusted_folder;
    renderTree(e.tree);setBusy(e.busy);
    const rs=$('#recent');rs.innerHTML='';(e.recent||[]).forEach(p=>{const o=document.createElement('option');o.value=p;o.textContent=p.split(/[\\/]/).filter(Boolean).pop()+' — '+p;if(p===e.workspace)o.selected=true;rs.appendChild(o);});configured=e.configured;
    $('#setup').style.display=e.configured?'none':'flex';scrollDown(true);
  }else if(e.type==='item')addItem(e.item);
  else if(e.type==='delta'){const el=els[e.id];if(el){el.dataset.raw+=e.delta;el.innerHTML=md(el.dataset.raw);scrollDown();}}
  else if(e.type==='update'){const it=Object.assign(items[e.id]||{},e.patch),el=els[e.id];if(el){if(it.role==='tool')fillTool(el,it);else if(it.role==='confirm')fillConfirm(el,it);else if(it.role==='plan')fillPlan(el,it);else if(it.role==='diff')fillDiff(el,it);else if(it.role==='summary')fillSummary(el,it);else if(it.role==='assistant'){el.dataset.raw=it.text||'';el.innerHTML=md(el.dataset.raw);}}refreshPendingStatus();scrollDown();}
  else if(e.type==='tree')renderTree(e.items);
  else if(e.type==='auto')$('#auto').checked=e.value;
  else if(e.type==='busy')setBusy(e.value,e.engine);
  else if(e.type==='engine'){engine=e.label;if(busy)setBusy(true);}
  else if(e.type==='preview_errors'){$('#perr').style.display=e.count?'block':'none';$('#perrt').textContent='⚠ В предпросмотре ошибок: '+e.count;}
  else if(e.type==='usage')showUsage(e);
  else if(e.type==='stream')termOpen(e.id,e.command);
  else if(e.type==='ctx')showCtx(e);
  else if(e.type==='status'){if(e.text){$('#stt').textContent=e.text;$('#stt').setAttribute('aria-busy',String(busy));}else if(busy)setBusy(true);}
  else if(e.type==='toast')toast(e.text);
  else if(e.type==='confirm_mode'){$('#confirm-mode').value=e.mode;}
  else if(e.type==='mode')$('#mode').value=e.value;
  else if(e.type==='profiles'){renderProfiles(e.profiles,e.mode);$('#forcetext').checked=!!e.force_text;}
}
chat.addEventListener('click',async e=>{
  const taskButton=e.target.closest('.task-undo');
  if(taskButton){
    taskButton.disabled=true;
    const r=await api('undo',{task_id:taskButton.dataset.taskUndo});
    if(r.error){toast(r.error);taskButton.disabled=false;}
    return;
  }
  const b=e.target.closest('.ub');if(!b)return;e.preventDefault();e.stopPropagation();
  const d=b.closest('details');const id=Object.keys(els).find(k=>els[k]===d);const r=await api('undo',{id:items[id].undo});if(r.error)toast(r.error);
});
const es=new EventSource('/api/events?t='+TOKEN);
es.onmessage=m=>onEvent(JSON.parse(m.data));
async function send(){
  if(busy){api('stop');return;}
  const t=input.value.trim();if(!t)return;
  const r=await api('chat',{message:t});
  if(r.error){toast(r.error);return;}
  input.value='';autosize();
}
function autosize(){input.style.height='auto';input.style.height=Math.min(input.scrollHeight,200)+'px';}
input.addEventListener('input',autosize);
input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!busy)send();}});
sendBtn.onclick=send;
document.querySelectorAll('.chips button').forEach(b=>b.onclick=()=>{input.value=b.textContent;input.focus();autosize();});
$('#auto').onchange=e=>api('auto',{value:e.target.checked});
$('#newchat').onclick=async()=>{const r=await api('reset');if(r.error)toast(r.error);};
$('#openws').onclick=()=>api('open',{path:'.'});
$('#preview').onclick=async()=>{const r=await api('preview',{});if(r.error){toast(r.error);return;}window.open(hostUrl(r.url),'_blank');if(r.missing&&r.missing.length)toast('Нет файлов: '+r.missing.slice(0,5).join(', '));};
$('#undolast').onclick=async()=>{const r=await api('undo',{id:'last'});if(r.error)toast(r.error);};
$('#perrhide').onclick=()=>$('#perr').style.display='none';
$('#perrfix').onclick=async()=>{const r=await api('chat',{message:'В предпросмотре страницы появились ошибки. Вызови preview_errors, найди причину и исправь, потом снова открой предпросмотр.'});if(r.error)toast(r.error);else $('#perr').style.display='none';};
const sidebar=document.querySelector('aside');
function setSidebarOpen(open){
  sidebar.classList.toggle('open',open);
  $('#menu').setAttribute('aria-expanded',String(open));
}
$('#menu').onclick=()=>setSidebarOpen(!sidebar.classList.contains('open'));
$('#sidebar-close').onclick=()=>setSidebarOpen(false);
$('#sidebar-backdrop').onclick=()=>setSidebarOpen(false);
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&sidebar.classList.contains('open'))setSidebarOpen(false);});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('#asset-viewer').style.display==='flex')closeAssetViewer();});
document.querySelectorAll('#menu-groups button').forEach(button=>{
  button.onclick=()=>{
    const section=button.dataset.section;
    setSidebarOpen(false);
    if(section==='assets'){
      if(savedChatDisplay===null)savedChatDisplay=['#hello','#workbench','#chat','#gamedev-view'].map(id=>$(id).style.display);
      $('#hello').style.display='none';$('#workbench').style.display='none';$('#chat').style.display='none';
      $('#gamedev-view').hidden=true;$('#assets-view').hidden=false;loadAssets();return;
    }
    if(section==='gamedev'){
      if(savedChatDisplay===null)savedChatDisplay=['#hello','#workbench','#chat','#gamedev-view'].map(id=>$(id).style.display);
      $('#hello').style.display='none';$('#workbench').style.display='none';$('#chat').style.display='none';
      $('#assets-view').hidden=true;$('#gamedev-view').hidden=false;gamedevRefresh();return;
    }
    if(savedChatDisplay!==null){
      ['#hello','#workbench','#chat','#gamedev-view'].forEach((id,index)=>$(id).style.display=savedChatDisplay[index]);
      savedChatDisplay=null;$('#assets-view').hidden=true;
    }
    if(section==='chat'){$('#input').focus();return;}
    const target=section==='actions'?$('#actions-tools'):$('#settings-mode');
    target.scrollIntoView({block:'start',behavior:'smooth'});
  };
});
window.matchMedia('(min-width: 801px)').addEventListener('change',()=>setSidebarOpen(false));
async function loadHist(){
  const r=await api('history');const box=$('#hbox');box.innerHTML='';
  $('#purl').value=(r.publish&&r.publish.url)||'';$('#pbranch').value=(r.publish&&r.publish.branch)||'';
  if(!r.git){$('#hmsg').textContent='Git не установлен — поставь с git-scm.com, тогда заработает история.';return;}
  if(!r.repo){$('#hmsg').textContent='История выключена для этой папки.';
    const b=document.createElement('button');b.textContent='Включить историю (git)';b.onclick=async()=>{const x=await api('git_init');if(x.error)toast(x.error);else loadHist();};box.appendChild(b);return;}
  $('#hmsg').textContent='Каждое задание агента сохраняется как версия. Можно вернуться к любой.';
  const l=document.createElement('label');l.innerHTML='<input type="checkbox"> Сохранять каждое задание автоматически';l.firstChild.checked=r.auto;
  l.firstChild.onchange=e=>api('git_auto',{value:e.target.checked});box.appendChild(l);
  (r.commits||[]).forEach(c=>{const d=document.createElement('div');d.className='hrow';
    d.innerHTML='<span>'+esc(c.h)+' · '+esc(c.date)+' · '+esc(c.subject)+'</span>';
    const b=document.createElement('button');b.textContent='Вернуть';b.onclick=async()=>{if(!confirm('Вернуть проект к версии '+c.h+'? Текущее состояние сохранится в истории.'))return;
      const x=await api('restore',{hash:c.h});if(x.error)toast(x.error);else{loadHist();}};d.appendChild(b);box.appendChild(d);});
}
$('#histbtn').onclick=()=>{$('#hist').style.display='flex';$('#pres').textContent='';loadHist();};
$('#pclose').onclick=()=>$('#hist').style.display='none';
$('#pgo').onclick=async()=>{$('#pres').style.color='var(--dim)';$('#pres').textContent='Отправляю… (может занять до пары минут)';
  const r=await api('publish',{url:$('#purl').value,branch:$('#pbranch').value});
  $('#pres').style.color=r.error?'var(--bad)':'var(--ok)';$('#pres').textContent=r.error||('✅ '+(r.msg||'Готово'));loadHist();};
function tgShow(r){const e=$('#tgst');e.style.color=r.error?'var(--bad)':'var(--dim)';
  e.textContent=r.error||(r.on?('✅ Бот @'+r.bot+' включён. Подключено чатов: '+r.chats+'\nЧтобы подключить телефон, отправь боту:  /pair '+r.pair):'Бот выключен.');}
$('#tgbtn').onclick=async()=>{$('#tg').style.display='flex';tgShow(await api('tg_status'));};
$('#tgok').onclick=async()=>{$('#tgst').textContent='Проверяю…';const r=await api('tg_setup',{token:$('#tgtoken').value});if(!r.error)$('#tgtoken').value='';tgShow(r);};
$('#tgoff').onclick=async()=>tgShow(await api('tg_off'));
$('#tgclose').onclick=()=>$('#tg').style.display='none';
$('#recent').onchange=async e=>{if(!editorMaySwitchWorkspace()){e.target.value=editorWorkspace;return;}const r=await api('workspace',{path:e.target.value});if(r.error){toast(r.error);e.target.value=editorWorkspace;}};
const SR=window.SpeechRecognition||window.webkitSpeechRecognition;let rec=null,recOn=false;
if(SR)$('#mic').style.display='inline-block';
$('#mic').onclick=()=>{
  if(recOn){rec.stop();return;}
  rec=new SR();rec.lang='ru-RU';rec.interimResults=true;rec.continuous=true;
  const base=input.value;let fin='';
  rec.onresult=e=>{let tmp='';for(let i=e.resultIndex;i<e.results.length;i++){const r=e.results[i];if(r.isFinal)fin+=r[0].transcript+' ';else tmp+=r[0].transcript;}
    input.value=(base?base+' ':'')+fin+tmp;autosize();};
  rec.onerror=e=>toast(e.error==='not-allowed'||e.error==='service-not-allowed'?'Нет доступа к микрофону. По сети (http) браузер его блокирует — на телефоне используй диктовку клавиатуры или Telegram.':'Голос: '+e.error);
  rec.onend=()=>{recOn=false;$('#mic').textContent='🎤';$('#mic').classList.remove('rec');};
  rec.start();recOn=true;$('#mic').textContent='⏹';$('#mic').classList.add('rec');
};
function kindText(t){return t.kind==='every'?('каждые '+t.minutes+' мин'):(t.kind==='weekdays'?'по будням ':'каждый день ')+t.time;}
function schRender(r){
  if(r.error){$('#scherr').textContent=r.error;return;}$('#scherr').textContent='';
  $('#schws').textContent=r.ws;const box=$('#schlist');box.innerHTML='';
  if(!r.tasks.length)box.innerHTML='<div class="dim">Заданий пока нет.</div>';
  r.tasks.forEach(t=>{const d=document.createElement('div');d.className='hrow';
    d.innerHTML='<span>'+(t.enabled===false?'⏸ ':'⏰ ')+esc(kindText(t))+' · '+esc(t.workspace.split(/[\\/]/).filter(Boolean).pop())+' · «'+esc(t.text.slice(0,70))+'»'+(t.last_run?' <span class="dim">(последний запуск '+esc(t.last_run.replace('T',' '))+')</span>':'')+'</span>';
    const mk=(txt,fn)=>{const b=document.createElement('button');b.textContent=txt;b.onclick=fn;d.appendChild(b);};
    mk('▶',async()=>{const x=await api('sched_run',{id:t.id});if(x.error)toast(x.error);else{$('#sch').style.display='none';}});
    mk(t.enabled===false?'Вкл':'Выкл',async()=>schRender(await api('sched_toggle',{id:t.id})));
    mk('✖',async()=>schRender(await api('sched_del',{id:t.id})));box.appendChild(d);});
}
$('#schbtn').onclick=async()=>{$('#sch').style.display='flex';schRender(await api('sched_list'));};
$('#schclose').onclick=()=>$('#sch').style.display='none';
$('#schkind').onchange=e=>{const ev=e.target.value==='every';$('#schmin').style.display=ev?'block':'none';$('#schtime').style.display=ev?'none':'block';};
$('#schadd').onclick=async()=>{const r=await api('sched_add',{text:$('#schtext').value,kind:$('#schkind').value,time:$('#schtime').value,minutes:$('#schmin').value,auto:$('#schauto').checked});
  schRender(r);if(!r.error)$('#schtext').value='';};
$('#probe').onclick=async()=>{const r=await api('probe');if(r.error)toast(r.error);else toast('Проверяю… результат появится в чате');};
$('#forcetext').onchange=e=>api('force_text',{value:e.target.checked});
$('#autopilot').onchange=e=>api('autopilot',{value:e.target.checked});
async function vidLoad(){
  const r=await api('media_list'),c=r.counts||{};
  const box=$('#vmedia');
  box.innerHTML=(r.ffmpeg?'':'<div style="color:var(--warn)">⚠ ffmpeg не найден — без него видео не собрать. Нажми «Установить ffmpeg».</div>')+
    '<div>Найдено: 🖼 фото '+(c.image||0)+' · 🎞 видео '+(c.video||0)+' · 🎵 музыка '+(c.audio||0)+' · 📝 тексты '+(c.text||0)+'</div>'+
    ((r.files||[]).length?'<div class="dim" style="margin-top:4px;word-break:break-all">'+esc(r.files.slice(0,12).join(', '))+((r.files.length>12)?' …':'')+'</div>':'<div class="dim">Пока пусто — добавь файлы.</div>');
  $('#vinstall').style.display=r.ffmpeg?'none':'inline-block';
}
async function uploadMedia(files){
  $('#vst').textContent='Загружаю файлы…';
  for(const f of files){const r=await fetch('/api/upload?name='+encodeURIComponent(f.name),{method:'POST',headers:{'X-Token':TOKEN},body:f});
    const j=await r.json();if(!j.path)toast(j.error||'Ошибка загрузки');}
  $('#vst').textContent='';vidLoad();
}
$('#videobtn').onclick=()=>{$('#video').style.display='flex';vidLoad();};
$('#vclose').onclick=()=>$('#video').style.display='none';
$('#vadd').onclick=()=>$('#vfile').click();
$('#vfile').onchange=e=>{uploadMedia(e.target.files);e.target.value='';};
$('#vinstall').onclick=async()=>{$('#vst').textContent='Устанавливаю ffmpeg (до пары минут)…';const r=await api('video_install');
  $('#vst').textContent=r.error?('Не вышло: '+r.error):'ffmpeg установлен.';vidLoad();};
$('#vgo').onclick=async()=>{const r=await api('make_video',{idea:$('#videa').value,format:$('#vfmt').value,captions:$('#vcap').checked,music:$('#vmus').checked,voice:$('#vvoice').checked,seconds:$('#vsec').value});
  if(r.error){$('#vst').style.color='var(--bad)';$('#vst').textContent=r.error;return;}$('#video').style.display='none';$('#videa').value='';if(r.autopilot===false)toast('Автопилот отключён: задание идёт в обычном режиме (с подтверждениями)');};
function showRag(r){if(!r)return;$('#ragon').checked=!!r.enabled;if(document.activeElement!==$('#ragemb'))$('#ragemb').value=r.embed_model||'';
  $('#ragst').textContent=r.skipped?r.skipped:(r.enabled?('Проиндексировано: '+r.files+' файлов · '+r.chunks+' фрагментов'+(r.embed_model?(' · с векторами '+r.embedded):'')+(r.indexing?' · идёт индексация…':'')+(r.embed_error?(' · ⚠ эмбеддинги: '+r.embed_error):'')):'Индекс выключен');}
async function ragRefresh(){showRag(await api('rag_status'));}
$('#ragon').onchange=async e=>showRag(await api('rag_set',{enabled:e.target.checked}));
$('#ragemb').onchange=async e=>{showRag(await api('rag_set',{embed_model:e.target.value}));setTimeout(ragRefresh,3000);};
$('#ragre').onclick=async()=>{await api('rag_reindex',{full:true});[800,3000,8000].forEach(t=>setTimeout(ragRefresh,t));};
document.querySelector('aside details').addEventListener('toggle',()=>ragRefresh());
let mcpTimer=null;
function mcpRow(s){
  const box=document.createElement('div');box.className='mcpbox';
  const h=document.createElement('div');h.className='mh';
  const name=document.createElement('b');name.textContent=s.name+' ';
  const st=document.createElement('span');st.className='ms '+s.status;
  st.textContent={ready:'✅ подключён · инструментов: '+s.tools.length,connecting:'⏳ подключается…',error:'⛔ ошибка',stopped:'⏸ остановлен'}[s.status]||s.status;
  const left=document.createElement('div');left.appendChild(name);left.appendChild(st);h.appendChild(left);
  const right=document.createElement('div');
  const trust=document.createElement('label');const cb=document.createElement('input');cb.type='checkbox';cb.checked=!!s.trusted;
  cb.onchange=async()=>{const r=await api('mcp_trust',{name:s.name,value:cb.checked});if(r.error)toast(r.error);else mcpShow(r.servers);};
  trust.appendChild(cb);trust.appendChild(document.createTextNode(' доверенный'));right.appendChild(trust);
  const re=document.createElement('button');re.textContent='↻';re.title='Переподключить';
  re.onclick=async()=>{const r=await api('mcp_restart',{name:s.name});if(r.error)toast(r.error);else mcpShow(r.servers);};
  const rm=document.createElement('button');rm.textContent='✖ Удалить';rm.className='no';
  rm.onclick=async()=>{if(!confirm('Удалить сервер «'+s.name+'»?'))return;const r=await api('mcp_remove',{name:s.name});if(r.error)toast(r.error);else mcpShow(r.servers);};
  right.appendChild(re);right.appendChild(rm);h.appendChild(right);box.appendChild(h);
  const line=document.createElement('div');line.className='mline';line.textContent=s.kind+': '+s.line;box.appendChild(line);
  if(s.error){const e=document.createElement('div');e.style.color='var(--bad)';e.style.fontSize='12.5px';e.textContent=s.error;box.appendChild(e);}
  if(s.tools&&s.tools.length){const t=document.createElement('div');t.className='mt';
    t.textContent=s.tools.map(x=>(x.readonly?'👁 ':'🔧 ')+x.name+(x.description?' — '+x.description:'')).join('\n');box.appendChild(t);}
  return box;
}
function mcpShow(servers){
  const list=$('#mcplist');list.innerHTML='';
  if(!servers||!servers.length){const d=document.createElement('div');d.className='dim';d.textContent='Серверов пока нет.';list.appendChild(d);}
  (servers||[]).forEach(s=>list.appendChild(mcpRow(s)));
  const busy=(servers||[]).some(s=>s.status==='connecting');
  clearTimeout(mcpTimer);
  if(busy&&$('#mcp').style.display==='flex')mcpTimer=setTimeout(async()=>{const r=await api('mcp_list');mcpShow(r.servers);},1200);
}
async function mcpOpen(){$('#mcp').style.display='flex';$('#mcperr').textContent='';const r=await api('mcp_list');mcpShow(r.servers);}
$('#mcpbtn').onclick=mcpOpen;
$('#mcpclose').onclick=()=>{$('#mcp').style.display='none';clearTimeout(mcpTimer);};
$('#mcpadd').onclick=async()=>{
  $('#mcperr').textContent='';
  const r=await api('mcp_add',{line:$('#mcpinput').value,name:$('#mcpname').value});
  if(r.error){$('#mcperr').textContent=r.error;return;}
  $('#mcpinput').value='';$('#mcpname').value='';mcpShow(r.servers);
};
async function mcpMarketSearch(){
  const box=$('#mcp-market-results');box.innerHTML='Ищу…';
  const r=await api('mcp_market_search',{query:$('#mcp-market-query').value});
  box.innerHTML='';
  if(r.error||!r.servers.length){box.textContent=r.error||'Ничего не найдено';return;}
  r.servers.forEach(server=>{
    const row=document.createElement('div');row.className='mcpbox';
    const title=document.createElement('b');title.textContent=server.name;
    const desc=document.createElement('div');desc.className='dim';desc.textContent=server.description;
    const install=document.createElement('button');install.textContent='Установить';
    install.onclick=async()=>{
      install.disabled=true;
      const x=await api('mcp_market_install',{entry:server});
      if(x.confirmation_required){
        const command=x.url?`Адрес: ${x.url}`:`Команда: ${x.command}\nАргументы: ${JSON.stringify(x.args)}`;
        if(!confirm(`Запустить MCP-сервер «${x.name}»?\n\n${command}`)){install.disabled=false;return;}
        const installed=await api('mcp_market_install',{entry:server,confirmed:true});
        if(installed.error){toast(installed.error);install.disabled=false;return;}
        mcpShow(installed.servers);toast('MCP-сервер установлен: '+server.name);return;
      }
      if(x.error){toast(x.error);install.disabled=false;return;}
      mcpShow(x.servers);toast('MCP-сервер установлен: '+server.name);
    };
    row.appendChild(title);row.appendChild(desc);row.appendChild(install);box.appendChild(row);
  });
}
$('#mcp-market-search').onclick=mcpMarketSearch;
$('#mcp-market-query').addEventListener('keydown',e=>{if(e.key==='Enter')mcpMarketSearch();});
let termES=null,termId=null;
function termOpen(id,command){
  if(termES){termES.close();termES=null;}
  termId=id;workbenchShow('terminal');$('#terminal').style.display='flex';$('#tcmd').textContent='$ '+command;
  $('#tstat').textContent='⏳ работает';$('#tbody').textContent='';$('#tstop').disabled=false;
  const body=$('#tbody');
  termES=new EventSource('/api/stream/'+id+'?t='+TOKEN);
  termES.onmessage=m=>{
    const d=JSON.parse(m.data);
    const near=body.scrollHeight-body.scrollTop-body.clientHeight<40;
    const row=document.createElement('div');if(d.k==='err')row.className='terr';row.textContent=d.t;body.appendChild(row);
    while(body.childNodes.length>3000)body.removeChild(body.firstChild);
    if(near)body.scrollTop=body.scrollHeight;
  };
  termES.addEventListener('end',m=>{
    const d=JSON.parse(m.data);termES.close();termES=null;
    $('#tstat').textContent=(d.stopped?'■ остановлено':'✓ завершено')+' · код '+d.code;
    $('#tstop').disabled=true;
  });
  termES.onerror=()=>{if(termES&&termES.readyState===EventSource.CLOSED){termES=null;}};
}
$('#tstop').onclick=async()=>{if(termId){const r=await api('stream_stop',{id:termId});if(r.error)toast(r.error);}};
$('#tclear').onclick=()=>{$('#tbody').innerHTML='';};
$('#tclose').onclick=()=>{if(termES){termES.close();termES=null;}$('#terminal').style.display='none';};
let gameGenre='';
$('#gamebtn').onclick=()=>{$('#game').style.display='flex';};
$('#gameclose').onclick=()=>$('#game').style.display='none';
document.querySelectorAll('#game .chips button').forEach(b=>b.onclick=()=>{gameGenre=b.textContent;document.querySelectorAll('#game .chips button').forEach(x=>x.style.outline='');b.style.outline='2px solid var(--acc)';});
$('#gamego').onclick=async()=>{const r=await api('make_game',{idea:$('#gameidea').value,genre:gameGenre,publish:$('#gamepub').checked});
  if(r.error){toast(r.error);return;}$('#game').style.display='none';$('#gameidea').value='';if(r.autopilot===false)toast('Автопилот отключён: задание идёт в обычном режиме (с подтверждениями)');};
function quickPrompt(text){input.value=text;input.focus();autosize();}
$('#model3dbtn').onclick=()=>quickPrompt('Создай 3D-модель для игры через инструмент generate_3d_model. Сначала уточни у меня описание модели и при необходимости изображение-референс; сохраняй результат в assets/. После создания предложи открыть GLB-файл.');
$('#pixelartbtn').onclick=()=>$('#pixelart').style.display='flex';
$('#pixelart-close').onclick=()=>$('#pixelart').style.display='none';
$('#pixelart-go').onclick=()=>{
  const prompt=$('#pixelart-prompt').value.trim();
  const width=Number($('#pixelart-width').value),height=Number($('#pixelart-height').value);
  if(!prompt){toast('Опиши спрайт или текстуру.');return;}
  if(!Number.isInteger(width)||!Number.isInteger(height)||width<8||height<8||width>256||height>256){toast('Размеры должны быть от 8 до 256 пикселей.');return;}
  const args={prompt,width,height,kind:$('#pixelart-kind').value,palette:$('#pixelart-palette').value,style:$('#pixelart-style').value};
  quickPrompt('Создай PNG через инструмент create_pixel_art с параметрами '+JSON.stringify(args)+'. Сохрани результат в assets/.');
  $('#pixelart').style.display='none';
};
$('#creative3d-save').onclick=async()=>{
  const body={provider:$('#creative3d-provider').value,replicate_model:$('#replicate-model').value};
  if($('#meshy-api-key').value)body.meshy_api_key=$('#meshy-api-key').value;
  if($('#replicate-api-key').value)body.replicate_api_key=$('#replicate-api-key').value;
  if($('#meshy-key-clear').checked)body.clear_meshy_key=true;
  if($('#replicate-key-clear').checked)body.clear_replicate_key=true;
  $('#creative3d-status').textContent='Сохраняю…';
  const r=await api('creative_3d',body);
  if(r.error){$('#creative3d-status').textContent=r.error;return;}
  $('#meshy-api-key').value='';$('#replicate-api-key').value='';
  $('#meshy-key-clear').checked=false;$('#replicate-key-clear').checked=false;
  loadCreative3d();
};
$('#skills-sync').onclick=async()=>{const b=$('#skills-sync');b.disabled=true;b.textContent='↻ Обновление…';try{const r=await api('skills_sync');if(r.error)toast(r.error);else toast('Скиллы обновлены: '+r.repositories.join(', '));}finally{b.disabled=false;b.textContent='↻ Обновить скиллы';}};
$('#compact').onclick=async()=>{const r=await api('compact');if(r.error)toast(r.error);};
['#ctxlocal','#ctxcloud'].forEach(i=>$(i).onchange=()=>api('ctx_set',{local:$('#ctxlocal').value,cloud:$('#ctxcloud').value}));
function tokenBudgetDescription(value){
  if(value<=1000)return 'Минимум: агент видит только последнее сообщение, почти без памяти. Для крошечных задач.';
  if(value<=32000)return 'Экономно: дёшево и быстро, но забывает начало длинных задач.';
  if(value<=200000)return 'Баланс: хватает на большинство задач.';
  return 'Максимум: вся история и большие файлы. Дороже и медленнее, нужна модель с таким окном.';
}
function updateTokenBudget(value){
  $('#token-budget-value').textContent=fmtN(value);
  $('#token-budget-description').textContent=tokenBudgetDescription(value);
}
const tokenPresets=[100,1000,8000,16000,32000,64000,128000,200000,500000,1000000];
$('#token-budget').oninput=e=>{
  const value=tokenPresets[Number(e.target.value)];
  updateTokenBudget(value);
};
$('#token-budget').onchange=async()=>{const r=await api('ctx_set',{token_budget:String(tokenPresets[Number($('#token-budget').value)])});if(r.error)toast(r.error);};
$('#confirm-mode').onchange=async()=>{const r=await api('confirm_mode',{mode:$('#confirm-mode').value});if(r.error)toast(r.error);};
$('#trusted-folder').onchange=async()=>{const r=await api('trusted_folder',{value:$('#trusted-folder').checked});if(r.error)toast(r.error);};
$('#sbmode').onchange=async e=>{const r=await api('sandbox_set',{mode:e.target.value});if(r.error){toast(r.error);$('#sbmode').value='guard';}};
$('#verify').onchange=e=>api('verify',{value:e.target.checked});
function renderReview(e){
  const sel=$('#revmodel');if(sel.dataset.sig!==(e.review_profiles||[]).join(',')){sel.innerHTML='';sel.dataset.sig=(e.review_profiles||[]).join(',');
    const names={cloud:'☁ Облако (по умолчанию)',local:'💻 Локальная',same:'Та же, что работала'};
    (e.review_profiles||[]).forEach(k=>{const o=document.createElement('option');o.value=k;o.textContent=names[k]||k;sel.appendChild(o);});}
  sel.value=e.review_model||'cloud';
  const box=$('#revcrit');box.innerHTML='';const chosen=new Set(e.review_criteria||[]);
  Object.entries(e.review_options||{}).forEach(([k,label])=>{
    const l=document.createElement('label');const cb=document.createElement('input');cb.type='checkbox';cb.checked=chosen.has(k);
    cb.onchange=async()=>{const on=[...box.querySelectorAll('input')].map((c,i)=>c.checked?Object.keys(e.review_options)[i]:null).filter(Boolean);
      const r=await api('review_set',{criteria:on});if(r.error)toast(r.error);};
    l.appendChild(cb);l.appendChild(document.createTextNode(' '+label));box.appendChild(l);});
}
$('#revmodel').onchange=async e=>{const r=await api('review_set',{model:e.target.value});if(r.error)toast(r.error);};
async function dockSave(){const r=await api('docker_set',{on:$('#dockon').checked,image:$('#dockimg').value,nonet:$('#docknet').checked});if(r.error){toast(r.error);$('#dockon').checked=false;}}
['#dockon','#docknet'].forEach(i=>$(i).onchange=dockSave);$('#dockimg').onchange=dockSave;
function renderTunnel(t){
  const on=!!(t.running||t.enabled);
  $('#tunnel-on').checked=on;
  $('#tunnel-url').value=t.url||'';
  $('#tunnel-status').innerHTML='<span class="tunnel-dot '+(t.running?'on':'')+'"></span> '+(t.running?'Туннель работает':on?'Туннель запускается…':'Туннель выключен');
}
$('#tunnel-on').onchange=async()=>{
  const r=await api('tunnel_set',{enabled:$('#tunnel-on').checked});
  if(r.error){toast(r.error);renderTunnel(await api('tunnel_status'));return;}
  renderTunnel(r);
};
$('#tunnel-copy').onclick=async()=>{
  const url=$('#tunnel-url').value;
  if(!url){toast('Адрес туннеля ещё не получен');return;}
  try{await navigator.clipboard.writeText(url);toast('Адрес скопирован');}catch(e){toast(url);}
};
$('#plan').onchange=e=>api('plan_mode',{value:e.target.checked});
$('#rules').onclick=async()=>{const r=await api('rules');if(r.error)toast(r.error);};
['#pin','#pout'].forEach(id=>$(id).onchange=async()=>{const r=await api('prices',{inp:$('#pin').value,out:$('#pout').value});if(r.error)toast(r.error);});
$('#mode').onchange=e=>api('mode',{mode:e.target.value});
$('#rekey').onclick=()=>{$('#setup').style.display='flex';$('#sclose').style.display=configured?'block':'none';showTab(PROF.local&&!PROF.cloud?'local':'cloud');};
$('#sclose').onclick=()=>$('#setup').style.display='none';
function showTab(t){
  $('#pcloud').style.display=t==='cloud'?'flex':'none';$('#plocal').style.display=t==='local'?'flex':'none';
  $('#tabcloud').className=t==='cloud'?'on':'';$('#tablocal').className=t==='local'?'on':'';
  if(t==='local')scanLocal();
}
$('#tabcloud').onclick=()=>showTab('cloud');$('#tablocal').onclick=()=>showTab('local');
function fillModels(){const s=servers[$('#lsrv').value];const m=$('#lmodel');m.innerHTML='';
  (s?s.models:[]).forEach(x=>{const o=document.createElement('option');o.value=o.textContent=x;m.appendChild(o);});}
async function scanLocal(){
  $('#lerr').style.color='var(--dim)';$('#lerr').textContent='Ищу локальный сервер…';
  const r=await api('local_scan',{base_url:$('#lurl').value});servers=r.servers||[];
  const sel=$('#lsrv');sel.innerHTML='';
  servers.forEach((s,i)=>{const o=document.createElement('option');o.value=i;o.textContent=s.name+' — '+s.base_url+' ('+s.models.length+' мод.)';sel.appendChild(o);});
  fillModels();$('#lerr').style.color='var(--bad)';
  $('#lerr').textContent=r.error||(servers.length?(servers.some(s=>s.models.length)?'':'Сервер найден, но моделей нет. Скачай модель, например: ollama pull qwen2.5:7b'):'Сервер не найден. Запусти Ollama (ollama serve) или LM Studio (Developer → Start Server) и нажми «Найти снова».');
}
$('#lsrv').onchange=fillModels;$('#lscan').onclick=scanLocal;
$('#lok').onclick=async()=>{
  const s=servers[$('#lsrv').value];const url=s?s.base_url:$('#lurl').value;
  $('#lerr').style.color='var(--dim)';$('#lerr').textContent='Подключаю…';
  const r=await api('local_setup',{base_url:url,model:$('#lmodel').value});
  if(r.error){$('#lerr').style.color='var(--bad)';$('#lerr').textContent=r.error;}else{$('#lerr').style.color='var(--ok)';$('#lerr').textContent='Подключено. Начни с примера в чате.';}
};

$('#keyok').onclick=async()=>{$('#keyerr').textContent='Проверяю…';const r=await api('setup',{api_key:$('#key').value,base_url:$('#keyurl').value,model:$('#keymodel').value});
  if(r.error)$('#keyerr').textContent=r.error;else{$('#keyerr').style.color='var(--ok)';$('#keyerr').textContent='Подключено. Начни с примера в чате.';$('#key').value='';}};
$('#key').addEventListener('keydown',e=>{if(e.key==='Enter')$('#keyok').click();});
$('#pick').onclick=async()=>{
  if(!editorMaySwitchWorkspace())return;
  let r=await api('pick');let p=r.path;
  if(r.error==='no_tk')p=prompt('Путь к рабочей папке:');
  if(!p)return;const w=await api('workspace',{path:p});if(w.error)toast(w.error);
};
async function upload(files){
  for(const f of files){
    const r=await fetch('/api/upload?name='+encodeURIComponent(f.name),{method:'POST',headers:{'X-Token':TOKEN},body:f});
    const j=await r.json();
    if(j.path)input.value+=(input.value?' ':'')+'[файл: '+j.path+']';else toast(j.error||'Ошибка загрузки');
  }
  input.focus();autosize();
}
$('#attach').onclick=()=>$('#file').click();
$('#file').onchange=e=>{upload(e.target.files);e.target.value='';};
addEventListener('dragover',e=>e.preventDefault());
addEventListener('drop',e=>{e.preventDefault();if(!e.dataTransfer.files.length)return;if($('#video').style.display==='flex')uploadMedia(e.dataTransfer.files);else upload(e.dataTransfer.files);});

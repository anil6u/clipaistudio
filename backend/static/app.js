const $ = id => document.getElementById(id);
let timer, ctimer, curPid, length = 30, shown = 0;

function tab(which){
  const yt = which === 'yt';
  $('p-yt').classList.toggle('hidden', !yt);
  $('p-up').classList.toggle('hidden', yt);
  $('t-yt').setAttribute('aria-selected', yt);
  $('t-up').setAttribute('aria-selected', !yt);
}
$('t-yt').onclick = () => tab('yt');
$('t-up').onclick = () => tab('up');

function begin(){ $('err').textContent=''; $('result').classList.add('hidden'); $('status').classList.remove('hidden'); $('fill').style.width='0%'; $('pct').textContent=''; }
const NOSERVER = 'Cannot reach the ClipAI server. Start it with start.bat, then open http://127.0.0.1:8000 in your browser.';
const text = d => typeof d === 'string' ? d : JSON.stringify(d);
function fail(m){ $('status').classList.add('hidden'); $('err').textContent = text(m); $('goYt').disabled=false; }
if(location.protocol === 'file:') $('err').textContent = 'This page was opened as a file, so nothing will work. Open http://127.0.0.1:8000 instead.';

async function poll(pid){
  clearInterval(timer);
  timer = setInterval(async () => {
    try{
      const r = await (await fetch('/api/projects/'+pid)).json();
      $('msg').textContent = r.message;
      $('fill').style.width = r.progress + '%'; $('pct').textContent = r.status==='downloading' ? r.progress + '%' : '';
      if(r.status === 'ready'){
        clearInterval(timer); $('status').classList.add('hidden'); $('goYt').disabled=false;
        $('vtitle').textContent = r.title; $('player').src = r.video; $('result').classList.remove('hidden'); curPid = pid; resetClips();
      } else if(r.status === 'error'){ clearInterval(timer); fail(r.message); }
    }catch(e){ clearInterval(timer); fail('Lost connection to the server. Is it still running?'); }
  }, 1000);
}

$('goYt').onclick = async () => {
  const url = $('url').value.trim();
  if(!url){ $('err').textContent = 'Paste a YouTube link first.'; return; }
  begin(); $('goYt').disabled = true;
  try{
    const res = await fetch('/api/youtube', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({url})});
    const data = await res.json();
    if(!res.ok) return fail(data.detail);
    poll(data.project_id);
  }catch(e){ fail(NOSERVER); }
};

function sendFile(f){
  if(!f) return;
  begin(); $('msg').textContent = 'Uploading ' + f.name;
  const fd = new FormData(); fd.append('file', f);
  const x = new XMLHttpRequest();
  x.open('POST', '/api/upload');
  x.upload.onprogress = e => { if(e.lengthComputable){ const p = Math.round(e.loaded*100/e.total); $('fill').style.width = p+'%'; $('pct').textContent = p+'%'; } };
  x.onload = () => { let d = {}; try{ d = JSON.parse(x.responseText); }catch(e){} (x.status >= 200 && x.status < 300) ? poll(d.project_id) : fail(d.detail || 'Upload failed.'); };
  x.onerror = () => fail('Upload failed. Is the server running?');
  x.send(fd);
}

function resetClips(){
  clearInterval(ctimer); shown = 0; $('clips').innerHTML = ''; $('cerr').textContent = '';
  $('cstatus').classList.add('hidden'); $('goClips').disabled = false;
}
const mmss = t => Math.floor(t/60) + ':' + String(Math.floor(t%60)).padStart(2,'0');

const opt = {length: 30, count: 5, fmt: 'normal'};
document.querySelectorAll('.chips').forEach(g => g.querySelectorAll('.chip').forEach(c => c.onclick = () => {
  const v = c.dataset.v; opt[g.dataset.key] = isNaN(v) ? v : +v;
  g.querySelectorAll('.chip').forEach(o => o.setAttribute('aria-pressed', o === c));
}));

$('goClips').onclick = async () => {
  resetClips(); $('goClips').disabled = true; $('cstatus').classList.remove('hidden');
  $('cmsg').textContent = 'Starting...'; $('cfill').style.width = '0%'; $('cpct').textContent = '0%';
  let res;
  try{ res = await fetch('/api/projects/' + curPid + '/clips', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(opt)}); }
  catch(e){ $('cerr').textContent = NOSERVER; $('cstatus').classList.add('hidden'); $('goClips').disabled = false; return; }
  if(!res.ok){ const d = await res.json(); $('cerr').textContent = text(d.detail); $('cstatus').classList.add('hidden'); $('goClips').disabled = false; return; }
  ctimer = setInterval(async () => {
    try{
      const r = await (await fetch('/api/projects/' + curPid)).json();
      $('cmsg').textContent = r.clip_message; $('cfill').style.width = r.clip_progress + '%'; $('cpct').textContent = r.clip_progress + '%';
      (r.clips || []).slice(shown).forEach((c, i) => {
        const n = shown + i + 1;
        const d = document.createElement('div'); d.className = 'clip';
        d.innerHTML = '<div class="meta"><span>Clip ' + n + ' · ' + mmss(c.start) + ' – ' + mmss(c.end) + '</span><a href="' + c.url + '" download>Download</a></div><video controls src="' + c.url + '"></video>';
        $('clips').appendChild(d);
      });
      shown = (r.clips || []).length;
      if(r.clip_status === 'done'){ clearInterval(ctimer); $('goClips').disabled = false; }
      if(r.clip_status === 'error'){ clearInterval(ctimer); $('cerr').textContent = r.clip_message; $('goClips').disabled = false; }
    }catch(e){ clearInterval(ctimer); $('cerr').textContent = 'Lost connection to the server.'; $('goClips').disabled = false; }
  }, 800);
};
$('file').onchange = e => sendFile(e.target.files[0]);
const drop = $('drop');
['dragover','dragenter'].forEach(ev => drop.addEventListener(ev, e => {e.preventDefault(); drop.classList.add('over');}));
['dragleave','drop'].forEach(ev => drop.addEventListener(ev, e => {e.preventDefault(); drop.classList.remove('over');}));
drop.addEventListener('drop', e => sendFile(e.dataTransfer.files[0]));
// Dependency-free panel. All note content is rendered as text, never HTML.
function compareText(oldText,newText){
  const a=Array.from(oldText),b=Array.from(newText);let p=0,s=0;
  while(p<Math.min(a.length,b.length)&&a[p]===b[p])p++;
  while(s<Math.min(a.length,b.length)-p&&a[a.length-1-s]===b[b.length-1-s])s++;
  const x=a.slice(p,a.length-s),y=b.slice(p,b.length-s),runs=[];
  const add=(kind,text)=>{if(!text)return;const last=runs.at(-1);if(last?.kind===kind)last.text+=text;else runs.push({kind,text})};
  add('equal',a.slice(0,p).join(''));
  const coarse=x.length*y.length>250000;
  if(coarse||!x.length||!y.length){add('delete',x.join(''));add('insert',y.join(''))}
  else{const cols=y.length+1,dp=new Uint32Array((x.length+1)*cols);
    for(let i=x.length-1;i>=0;i--)for(let j=y.length-1;j>=0;j--)dp[i*cols+j]=x[i]===y[j]?1+dp[(i+1)*cols+j+1]:Math.max(dp[(i+1)*cols+j],dp[i*cols+j+1]);
    let i=0,j=0;while(i<x.length||j<y.length){if(i<x.length&&j<y.length&&x[i]===y[j]){add('equal',x[i++]);j++}else if(i<x.length&&(j===y.length||dp[(i+1)*cols+j]>=dp[i*cols+j+1]))add('delete',x[i++]);else add('insert',y[j++]);}}
  add('equal',a.slice(a.length-s).join(''));return {runs,coarse};
}
function mountPanel(root,reader,copy,{pageSize=20}={}){
  root.replaceChildren();root.classList.add('pale-history');const d=root.ownerDocument;
  const el=(tag,parent,text,cls)=>{const e=d.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;parent.append(e);return e};
  el('h3',root,'PALE Revisions');el('p',root,'Lab 04 · 合成历史 · 只读','pale-muted');
  const tools=el('div',root,undefined,'pale-tools'),prev=el('button',tools,'上一页'),next=el('button',tools,'下一页'),reload=el('button',tools,'刷新');
  const status=el('p',root,'读取中…','pale-muted');status.setAttribute('role','status');const list=el('div',root,undefined,'pale-list');
  const title=el('h4',root,'选择历史版本'),hint=el('p',root,'','pale-muted'),body=el('pre',root,'','pale-diff'),copyButton=el('button',root,'复制所选版本全文');copyButton.disabled=true;
  let cursor=0,nextCursor=null,pages=[],generation=0,selection=0,closed=false,selected=null;
  function clear(){selection++;selected=null;copyButton.disabled=true;title.textContent='选择历史版本';hint.textContent='';body.replaceChildren()}
  function busy(v){prev.disabled=v||!pages.length;next.disabled=v||nextCursor===null;reload.disabled=v}
  async function select(seq){const g=generation,k=++selection;selected=null;copyButton.disabled=true;title.textContent='版本 '+seq;hint.textContent='读取并校验中…';body.replaceChildren();
    try{const after=await reader.read(seq),before=seq===1?{text:''}:await reader.read(seq-1);if(closed||g!==generation||k!==selection)return;
      const {runs,coarse}=compareText(before.text,after.text);hint.textContent=(seq===1?'初始版本':'与版本 '+(seq-1)+' 比较')+(coarse?' · 大段替换简化显示':'');
      for(const r of runs)el('span',body,r.text,'pale-'+r.kind);selected=after.text;copyButton.disabled=false;
    }catch(e){if(!closed&&g===generation&&k===selection)hint.textContent='无法读取或校验此版本。请重试。'}}
  async function load(after=0,stack=[]){const g=++generation;clear();list.replaceChildren();busy(true);status.textContent='读取中…';
    try{const p=await reader.page(after,pageSize);if(closed||g!==generation)return;cursor=after;pages=stack;nextCursor=p.next;
      status.textContent=p.rows.length?'版本 '+p.rows[0].seq+'–'+p.rows.at(-1).seq+' · 按时间正序':'此页没有历史';
      for(const r of p.rows){const b=el('button',list,undefined,'pale-row');el('strong',b,'版本 '+r.seq);el('small',b,r.source==='editor-draft'?'编辑草稿':'磁盘状态');b.setAttribute('aria-label','版本 '+r.seq+' '+(r.source==='editor-draft'?'编辑草稿':'磁盘状态'));b.onclick=()=>{void select(r.seq)}}
      if(p.rows.length)void select(p.rows.at(-1).seq);
    }catch(e){if(!closed&&g===generation){nextCursor=null;status.textContent='本地历史服务不可用或历史校验失败。请刷新。'}}
    finally{if(!closed&&g===generation)busy(false)}}
  prev.onclick=()=>{if(pages.length)void load(pages.at(-1),pages.slice(0,-1))};next.onclick=()=>{if(nextCursor!==null)void load(nextCursor,[...pages,cursor])};reload.onclick=()=>{void load(cursor,pages)};
  copyButton.onclick=async()=>{const k=selection,text=selected;if(text===null)return;try{await copy(text);if(!closed&&k===selection)hint.textContent+=' · 已复制'}catch{if(!closed&&k===selection)hint.textContent+=' · 复制失败'}};
  void load();return ()=>{closed=true;generation++;selection++;selected=null;root.replaceChildren()};
}

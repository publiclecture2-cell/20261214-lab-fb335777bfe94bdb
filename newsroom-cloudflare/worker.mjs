const encoder = new TextEncoder();
const cookieName = 'wrn_admin';
const headers = {'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'};
const response = (body,status=200,extra={}) => new Response(body,{status,headers:{...headers,...extra}});
const json = data => response(JSON.stringify(data),200,{'Content-Type':'application/json; charset=utf-8'});
const same = (a,b) => {
  if(a.length!==b.length)return false;
  let difference=0;
  for(let i=0;i<a.length;i++)difference|=a.charCodeAt(i)^b.charCodeAt(i);
  return difference===0;
};
async function sign(value,secret) {
  const key=await crypto.subtle.importKey('raw',encoder.encode('WRN session '+secret),{name:'HMAC',hash:'SHA-256'},false,['sign']);
  const bytes=new Uint8Array(await crypto.subtle.sign('HMAC',key,encoder.encode(value)));
  return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
}
async function authenticated(request,secret) {
  const value=request.headers.get('Cookie')?.match(/(?:^|;\s*)wrn_admin=([^;]+)/)?.[1];
  if(!value||!secret)return false;
  const [expiry,signature]=value.split('.');
  return /^\d+$/.test(expiry)&&Number(expiry)>Date.now()&&same(signature||'',await sign(expiry,secret));
}
const cookie = value => cookieName+'='+value+'; Path=/; Secure; HttpOnly; SameSite=Strict';
function safeDeck(deck) {
  const text=(value,max)=>typeof value==='string'&&value.length<=max;
  const color=value=>typeof value==='string'&&/^#[\da-f]{6}$/i.test(value);
  const finite=(value,min,max)=>typeof value==='number'&&Number.isFinite(value)&&value>=min&&value<=max;
  return deck&&text(deck.title,300)&&text(deck.url,2048)&&(!deck.url||/^https?:\/\/[^\s]+$/.test(deck.url))&&
    Array.isArray(deck.cards)&&deck.cards.length===4&&deck.cards.every(card=>card&&color(card.background)&&
    Array.isArray(card.layers)&&card.layers.length<=20&&card.layers.every(layer=>layer&&finite(layer.x,0,1080)&&
    finite(layer.y,0,1350)&&finite(layer.w,1,1080-layer.x)&&
    (layer.type==='text' ? text(layer.text,600)&&color(layer.color)&&finite(layer.size,16,180)&&
      ['sans','serif','mono'].includes(layer.font)&&[400,700,900].includes(layer.weight) :
      layer.type==='image'&&finite(layer.h,1,1350-layer.y+.001)&&
      /^\/admin(?:-assets\/card-[1-4]\.png|\/api\/files\/[\da-f-]{36})$/.test(layer.src))));
}
function imageType(data) {
  if(data.length<12)return '';
  if([137,80,78,71,13,10,26,10].every((byte,i)=>data[i]===byte))return 'image/png';
  if(data[0]===255&&data[1]===216&&data[2]===255)return 'image/jpeg';
  if(String.fromCharCode(...data.slice(0,4))==='RIFF'&&String.fromCharCode(...data.slice(8,12))==='WEBP')return 'image/webp';
  return '';
}

export default {
  async fetch(request,env) {
    const url=new URL(request.url), path=url.pathname, method=request.method;
    const admin=path==='/admin'||path.startsWith('/admin/')||path.startsWith('/admin-assets/');
    if(!admin)return env.ASSETS.fetch(request);
    const asset=name=>env.ASSETS.fetch(new Request(new URL('/admin-assets/'+name,url)));
    if(!['GET','HEAD'].includes(method)&&request.headers.get('Origin')!==url.origin)return response('요청 출처가 맞지 않습니다.',403);
    if(path==='/admin/login'&&method==='POST'){
      if(Number(request.headers.get('Content-Length'))>4096)return response('요청이 너무 큽니다.',413);
      const form=new URLSearchParams(await request.text());
      if(!env.ADMIN_PASSWORD||!same(form.get('password')||'',env.ADMIN_PASSWORD))return response('비밀번호가 맞지 않습니다.',401);
      const expiry=String(Date.now()+8*3600000);
      return response(null,303,{Location:'/admin','Set-Cookie':cookie(expiry+'.'+await sign(expiry,env.ADMIN_PASSWORD))});
    }
    const allowed=await authenticated(request,env.ADMIN_PASSWORD);
    if((path==='/admin'||path==='/admin/')&&method==='GET'){
      const page=await asset(allowed?'editor.html':'login.html');
      return response(page.body,page.status,{'Content-Type':'text/html; charset=utf-8'});
    }
    if(path==='/admin-assets/editor.css'&&method==='GET')return asset('editor.css');
    if(!allowed)return response('관리자 로그인이 필요합니다.',401);
    if(path.startsWith('/admin-assets/')&&method==='GET')return env.ASSETS.fetch(request);
    if(path==='/admin/api/logout'&&method==='POST')return response(null,204,{'Set-Cookie':cookie('')+'; Max-Age=0'});
    if(path==='/admin/api/deck'){
      const row=await env.DB.prepare('SELECT revision, content FROM card_decks WHERE id = 1').first();
      if(method==='GET')return json({revision:row?.revision??null,deck:row?JSON.parse(row.content):null});
      if(method==='PUT'){
        if(Number(request.headers.get('Content-Length'))>1_000_000)return response('요청이 너무 큽니다.',413);
        const data=await request.json().catch(()=>null);
        if(!safeDeck(data?.deck))return response('카드 데이터나 원문 주소를 확인해 주세요.',400);
        if((row?.revision??null)!==data.revision)return response('저장본이 바뀌었습니다. 다시 불러와 주세요.',409);
        const revision=crypto.randomUUID(), content=JSON.stringify(data.deck);
        const query=row?
          env.DB.prepare('UPDATE card_decks SET revision=?, content=? WHERE id=1 AND revision=?').bind(revision,content,row.revision):
          env.DB.prepare('INSERT OR IGNORE INTO card_decks VALUES (1, ?, ?)').bind(revision,content);
        if(!(await query.run()).meta.changes)return response('저장본이 바뀌었습니다. 다시 불러와 주세요.',409);
        return json({revision});
      }
    }
    if(path==='/admin/api/files'&&method==='POST'){
      if(Number(request.headers.get('Content-Length'))>10_000_000)return response('이미지 크기는 10MB까지입니다.',413);
      const data=new Uint8Array(await request.arrayBuffer());
      if(data.length>10_000_000)return response('이미지 크기는 10MB까지입니다.',413);
      const type=imageType(data);
      if(!type)return response('PNG, JPEG, WebP 이미지를 선택해 주세요.',400);
      const id=crypto.randomUUID();
      await env.MEDIA.put(id,data,{httpMetadata:{contentType:type}});
      return json({url:'/admin/api/files/'+id});
    }
    const id=path.match(/^\/admin\/api\/files\/([a-f0-9-]{36})$/)?.[1];
    if(id&&method==='GET'){
      const file=await env.MEDIA.get(id);
      return file?response(file.body,200,{'Content-Type':file.httpMetadata.contentType}):response('파일이 없습니다.',404);
    }
    return response('페이지가 없습니다.',404);
  }
};

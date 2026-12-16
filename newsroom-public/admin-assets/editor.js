const $ = id => document.getElementById(id);
const canvas = $('canvas');
const ctx = canvas.getContext('2d');
const W = canvas.width, H = canvas.height;
const fonts = {sans:'"Noto Sans CJK KR", sans-serif',serif:'"Nanum Myeongjo", "Batang", serif',mono:'monospace'};
const images = new Map(), history = [];
let deck, page = 0, selection = 0, drag = null, revision = null, epoch = 0;
const blank = () => ({ title:'', url:'', cards:Array.from({length:4},()=>({
  background:'#10243a', layers:[{type:'text',text:'제목',x:70,y:85,w:940,size:78,color:'#ffffff',font:'sans',weight:900},
    {type:'text',text:'본문',x:70,y:265,w:940,size:43,color:'#ffffff',font:'sans',weight:700}],
})) });
const activeCard = () => deck.cards[page];
const activeLayer = () => activeCard().layers[selection];
const status = text => { $('status').textContent = text; };

async function api(path, options) {
  const response = await fetch('/admin/api/'+path, options);
  if(response.status===401) { location.assign('/admin'); throw Error('로그인이 필요합니다.'); }
  if(!response.ok) throw Error(await response.text());
  return response;
}
function remember() {
  history.push({deck:structuredClone(deck),page,selection});
  if(history.length>60)history.shift();
  $('undo').disabled=false;
}
function clamp(value,min,max) { return Math.max(min,Math.min(max,value)); }
function picture(src) {
  if(!images.has(src)){
    const img=new Image();
    img.onload=()=>draw();
    img.onerror=()=>status('이미지를 읽지 못했습니다.');
    img.src=src;
    images.set(src,img);
  }
  return images.get(src);
}
function lineBreak(text,width) {
  const result=[];
  for(const paragraph of text.split('\n')){
    let line='';
    for(const word of paragraph.match(/\S+\s*|\s+/g)||[]){
      if(line && ctx.measureText(line+word.trimEnd()).width>width){result.push(line.trimEnd());line='';}
      for(const char of word){
        if(line && ctx.measureText(line+char).width>width){result.push(line.trimEnd());line='';}
        line+=char;
      }
    }
    result.push(line.trimEnd());
  }
  return result;
}
function textLayout(layer) {
  let size=layer.size, lines, advance;
  do {
    ctx.font=(layer.weight||700)+' '+size+'px '+fonts[layer.font];
    lines=lineBreak(layer.text,layer.w);
    advance=size*1.32;
    if(lines.length*advance<=H-layer.y || size<=1) break;
    size--;
  } while(true);
  return {lines,advance,height:Math.max(24,lines.length*advance)};
}
function bounds(layer) {
  return {x:layer.x,y:layer.y,w:layer.w,h:layer.type==='image'?layer.h:textLayout(layer).height};
}
function draw(guides=true) {
  if(!deck)return;
  const current=activeCard();
  ctx.fillStyle=current.background;ctx.fillRect(0,0,W,H);
  for(const layer of current.layers){
    if(layer.type==='image'){
      const img=picture(layer.src);
      if(img.complete&&img.naturalWidth) ctx.drawImage(img,layer.x,layer.y,layer.w,layer.h);
    }else{
      const {lines,advance}=textLayout(layer);
      ctx.textBaseline='top';ctx.fillStyle=layer.color;
      lines.forEach((line,index)=>ctx.fillText(line,layer.x,layer.y+index*advance,layer.w));
    }
  }
  if(guides&&activeLayer()){
    const {x,y,w,h}=bounds(activeLayer());
    ctx.strokeStyle='#62e4ff';ctx.lineWidth=4;ctx.strokeRect(x+2,y+2,w-4,h-4);
    ctx.fillStyle='#62e4ff';ctx.fillRect(x+w-35,y+h-35,35,35);
  }
}
function sync() {
  $('cards').replaceChildren(...deck.cards.map((_,i)=>{
    const b=document.createElement('button');b.textContent='카드 '+(i+1);b.setAttribute('aria-current',String(page===i));
    b.onclick=()=>{page=i;selection=Math.max(0,activeCard().layers.length-1);sync();};return b;
  }));
  $('article-title').value=deck.title;$('article-url').value=deck.url;
  $('background').value=activeCard().background;
  $('layers').replaceChildren(...activeCard().layers.map((item,i)=>new Option(
    (i+1)+' · '+(item.type==='image'?'이미지':item.text.split('\n')[0].slice(0,28)||'글자'),i)));
  $('layers').value=selection;
  const layer=activeLayer();
  $('remove').disabled=!layer;
  $('text-fields').hidden=layer?.type!=='text';
  if(layer?.type==='text'){
    $('words').value=layer.text;$('font').value=layer.font;$('size').value=layer.size;$('color').value=layer.color;
  }
  $('earlier').disabled=page===0;$('later').disabled=page===3;$('undo').disabled=!history.length;
  draw();
}
function updateDeck(next) { epoch++; remember();deck=next;page=0;selection=Math.max(0,activeCard().layers.length-1);sync(); }
function coords(event) {const box=canvas.getBoundingClientRect();return [(event.clientX-box.left)*W/box.width,(event.clientY-box.top)*H/box.height];}

canvas.addEventListener('pointerdown',event=>{
  const [x,y]=coords(event);
  const chosen=activeLayer();
  const handle=chosen&&bounds(chosen);
  const resize=handle&&Math.abs(x-handle.x-handle.w)<=55&&Math.abs(y-handle.y-handle.h)<=55;
  if(!resize){
    const found=activeCard().layers.findLastIndex(layer=>{const r=bounds(layer);return x>=r.x&&x<=r.x+r.w&&y>=r.y&&y<=r.y+r.h;});
    if(found<0)return;
    selection=found;sync();
  }
  drag={x,y,layer:{...activeLayer()},resize,moved:false};
  canvas.setPointerCapture(event.pointerId);
});
canvas.addEventListener('pointermove',event=>{
  if(!drag)return;
  if(!drag.moved){remember();drag.moved=true;}
  const [x,y]=coords(event), dx=x-drag.x, dy=y-drag.y, layer=activeLayer(), from=drag.layer;
  if(drag.resize){
    if(layer.type==='image'){
      const factor=clamp((from.w+dx)/from.w,40/Math.min(from.w,from.h),Math.min((W-layer.x)/from.w,(H-layer.y)/from.h));
      layer.w=from.w*factor;layer.h=from.h*factor;
    }else{layer.w=clamp(from.w+dx,60,W-layer.x);}
  }else{
    layer.x=clamp(from.x+dx,0,W-layer.w);
    layer.y=clamp(from.y+dy,0,Math.max(0,H-bounds(layer).h));
  }
  draw();
});
canvas.addEventListener('lostpointercapture',()=>{drag=null;});

$('layers').onchange=()=>{selection=Number($('layers').value);sync();};
for(const [id,key] of [['article-title','title'],['article-url','url']])$(id).onchange=()=>{remember();deck[key]=$(id).value.trim();};
$('background').onchange=()=>{remember();activeCard().background=$('background').value;draw();};
for(const [id,key] of [['words','text'],['font','font'],['size','size'],['color','color']]){
  $(id).addEventListener('focus',remember);
  $(id).oninput=()=>{const layer=activeLayer(); if(layer?.type!=='text')return;layer[key]=id==='size'?clamp(Number($(id).value)||16,16,180):$(id).value;draw();};
}
$('add').onclick=()=>{if(activeCard().layers.length>=20)return status('한 카드에는 항목을 20개까지 넣을 수 있습니다.');remember();activeCard().layers.push({type:'text',text:'새 문구',x:80,y:400,w:860,size:49,color:'#ffffff',font:'sans',weight:700});selection=activeCard().layers.length-1;sync();$('words').focus();};
$('remove').onclick=()=>{remember();activeCard().layers.splice(selection,1);selection=Math.max(0,selection-1);sync();};
$('undo').onclick=()=>{const old=history.pop();if(old){epoch++;({deck,page,selection}=old);sync();status('직전 편집을 되돌렸습니다.');}};
for(const [id,shift] of [['earlier',-1],['later',1]])$(id).onclick=()=>{remember();const next=page+shift;[deck.cards[page],deck.cards[next]]=[deck.cards[next],deck.cards[page]];page=next;sync();};
$('fresh').onclick=()=>{updateDeck(blank());status('새 카드 4장을 열었습니다.');};
$('load').onclick=async()=>{try{const data=await (await api('deck')).json();if(!data.deck)return status('저장본이 없습니다.');revision=data.revision;updateDeck(data.deck);status('저장본을 불러왔습니다.');}catch(e){status(e.message);}};
$('import').onclick=async()=>{
 try{
  const response=await fetch('/admin-assets/seed.json');
  if(!response.ok)throw Error('기존 카드 원본을 읽지 못했습니다.');
  const source=await response.json();
  const next=blank();
  next.title='광화문 겨울축제 인파, 골목가게 손님 될까…서울시 도보 코스 검토';
  next.url='https://whoreadsthenews.gltr-ous.us/articles/222171932b0f3d08bb00d0d80f6da5ac2d31b65f003b80756357cd6f1f6748a8/index.html';
  const backgrounds=await Promise.all(source.map(async (_,i)=>{
    const fetched=await fetch('/admin-assets/card-'+(i+1)+'.png');
    if(!fetched.ok)throw Error('기존 배경을 불러오지 못했습니다.');
    const blob=await fetched.blob();
    return (await (await api('files',{method:'POST',headers:{'Content-Type':'image/png'},body:blob})).json()).url;
  }));
  next.cards=source.map((old,i)=>({background:'#10243a',layers:[
    {type:'image',src:backgrounds[i],x:0,y:0,w:W,h:H},
    ...old.boxes.map(box=>({type:'text',text:box.text,x:box.x,y:Math.round(box.y*H/1920),
      w:box.w,size:Math.round(box.size*.77),color:box.color,font:'sans',weight:box.weight})),
  ]}));
  updateDeck(next);status('기존 글자와 배경을 불러왔습니다.');
 }catch(e){status(e.message);}
};
$('upload').onchange=async()=>{
 const input=$('upload'), file=input.files[0]; if(!file)return;input.value='';
 const target=activeCard(), index=selection, replace=activeLayer()?.type==='image', version=epoch;
 if(!replace&&target.layers.length>=20)return status('한 카드에는 항목을 20개까지 넣을 수 있습니다.');
 try{
  const bitmap=await createImageBitmap(file), fit=Math.min(W/bitmap.width,H/bitmap.height);
  const w=bitmap.width*fit,h=bitmap.height*fit;bitmap.close();
  const {url}=await (await api('files',{method:'POST',headers:{'Content-Type':file.type},body:file})).json();
  if(version!==epoch||!deck.cards.includes(target))return status('편집 화면이 바뀌었습니다. 이미지를 다시 선택해 주세요.');
  remember();const layer={type:'image',src:url,x:(W-w)/2,y:(H-h)/2,w,h};
  if(replace&&target.layers[index]?.type==='image')target.layers[index]=layer;
  else target.layers.unshift(layer);
  if(activeCard()===target) selection=replace?index:0;
  sync();status('이미지를 불러왔습니다.');
 }catch(e){status(e.message);}
};
$('save').onclick=async()=>{
 const button=$('save');button.disabled=true;
 try{
  const result=await (await api('deck',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({deck,revision})})).json();
  revision=result.revision;status('저장했습니다.');
 }catch(e){status(e.message);}finally{button.disabled=false;}
};
$('png').onclick=async()=>{
 const button=$('png');button.disabled=true;
 try{
  const card=activeCard(), number=page+1;
  await Promise.all(card.layers.filter(x=>x.type==='image').map(x=>picture(x.src).decode()));
  if(card!==activeCard())throw Error('카드 선택이 바뀌었습니다. 다시 내려받아 주세요.');
  draw(false);const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));draw();
  if(!blob)throw Error('PNG를 만들지 못했습니다.');
  const {url}=await (await api('files',{method:'POST',headers:{'Content-Type':'image/png'},body:blob})).json();
  const link=document.createElement('a');link.href=url;link.download='카드뉴스-'+number+'.png';link.click();status('완성 PNG를 저장하고 내려받았습니다.');
 }catch(e){status(e.message);}finally{button.disabled=false;}
};
$('logout').onclick=async()=>{try{await api('logout',{method:'POST'});location.assign('/admin');}catch(e){status(e.message);}};
(async()=>{try{const data=await(await api('deck')).json();deck=data.deck||blank();revision=data.revision;sync();}catch(e){status(e.message);}})();

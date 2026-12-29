'use strict'
// Use the installed Spine reader for all structural tables and clip boundaries.
// Only the 4.2 slot and bone sections are re-keyed for different rigs.
;(()=>{
 const enc=new TextEncoder()
 const invalid=()=>{throw Error('지원하지 않는 모션 데이터입니다. 작업실은 변경되지 않았습니다.')}
 function uint(n){
  if(!Number.isSafeInteger(n)||n<0||n>0x7fffffff)invalid()
  const a=[]
  while(n>127){a.push((n&127)|128);n>>>=7}
  return new Uint8Array([...a,n])
 }
 function join(a){
  const out=new Uint8Array(a.reduce((n,b)=>n+b.length,0))
  let i=0
  for(const v of a){out.set(v,i);i+=v.length}
  return out
 }
 function equal(a,b){return a.length===b.length&&a.every((x,i)=>x===b[i])}
 const locate=(files,ext)=>Object.keys(files).find(n=>n.endsWith(ext))
 async function read(files){
  const key=locate(files,'.skel'),bytes=new Uint8Array(await files[key].arrayBuffer())
  const atlas=new spine.TextureAtlas(await files[locate(files,'.atlas')].text())
  const reader=new spine.SkeletonBinary(new spine.AtlasAttachmentLoader(atlas))
  const original=reader.readAnimation,clips=new Map()
  let strings=[],start
  reader.readAnimation=function(input,name,data){
   const pos=input.index,text=enc.encode(name)
   const nameStart=pos-text.length-uint(text.length+1).length
   if(!equal(bytes.subarray(nameStart,pos),join([uint(text.length+1),text]))||clips.has(name))invalid()
   if(!clips.size){strings=input.strings.slice();start=nameStart}
   const anim=original.call(this,input,name,data)
   clips.set(name,{name,anim,nameStart,body:bytes.subarray(pos,input.index),end:input.index})
   return anim
  }
  const data=reader.readSkeletonData(bytes)
  if(!/^4\.2\./.test(data.version)||!clips.size||!start)invalid()
  return {data,bytes,key,clips,strings,start}
 }
 function sections(clip){
  const bytes=clip.body,view=new DataView(bytes.buffer,bytes.byteOffset,bytes.length)
  let p=0
  const next=()=>{if(p>=bytes.length)invalid();return bytes[p++]}
  function number(){
   let n=0
   for(let s=0;s<=28;s+=7){let b=next();n+=(b&127)*2**s;if(b<128)return n}
   invalid()
  }
  const total=number()
  function groups(slot){
   const result=new Map()
   for(let i=number();i>0;i--){
    const index=number(),tracks=[]
    if(result.has(index))invalid()
    for(let j=number();j>0;j--){
     const start=p,type=next(),count=number(),refs=[],times=[],frames=[]
     if(!count||count>bytes.length||type>(slot?5:10))invalid()
     const special=slot?type===0:type===10
     const size=slot?[0,4,3,7,6,1][type]:[1,4,7].includes(type)?2:1
     if(!special)number() // bezier count
     const time=()=>{times.push(p-start);p+=4}
     for(let f=0;f<count;f++){
      time()
      if(slot&&type===0){const a=p-start,index=number();refs.push({a,b:p-start,index});continue}
      if(!slot&&type===10){next();continue}
      const frame={at:p-start-4,mode:-1,controls:0}
      frames.push(frame)
      p+=slot?size:4*size
      if(f){
       const mode=next()
       frame.mode=mode;frame.controls=p-start
       if(mode>2)invalid()
       if(mode===2)for(let k=0;k<size;k++){time();p+=4;time();p+=4}
      }
      if(p>view.byteLength)invalid()
     }
     tracks.push({type,refs,times,frames,bytes:bytes.subarray(start,p)})
    }
    result.set(index,tracks)
   }
   return result
  }
  const slots=groups(true),bones=groups(false)
  // The exporter can reserve more timelines than are emitted. Preserve that
  // difference for the unchanged constraints, mesh, draw order and event tail.
  if(p>=bytes.length||total<[...slots.values(),...bones.values()].reduce((n,g)=>n+g.length,0))invalid()
  return {slots,bones,total,tail:bytes.subarray(p)}
 }
 // A translate X timeline must not erase the target's Y keys. Split only
 // partially replaced tracks, including each channel's own Bezier handles.
 function channels(slot,type){
  if(slot)return [['skin'],['r','g','b','a'],['r','g','b'],['r','g','b','a','dr','dg','db'],['r','g','b','dr','dg','db'],['a']][type]
  if(type===0||type===10)return [type===0?'rotate':'inherit']
  const base=type-(type-1)%3
  return type===base?[base+1,base+2]:[type]
 }
 function keepChannels(slot,track,incoming){
  const attrs=channels(slot,track.type)
  const keep=attrs.map((a,i)=>incoming.has(a)?-1:i).filter(i=>i>=0)
  if(keep.length===attrs.length)return track
  if(!keep.length)return null
  const wanted=keep.map(i=>attrs[i])
  const type=slot?[1,2,3,4,5].find(type=>channels(true,type).join()===wanted.join()):wanted[0]
  // Spine has no dark-only RGB timeline. Decline a lossy combination.
  if(type==null)return false
  const unit=slot?1:4,pieces=[],src=track.bytes
  let bezier=0
  for(const {at,mode,controls} of track.frames){
   pieces.push(src.subarray(at,at+4))
   for(const i of keep)pieces.push(src.subarray(at+4+i*unit,at+4+(i+1)*unit))
   if(mode<0)continue
   pieces.push(uint(mode))
   if(mode===2)for(const i of keep){
    pieces.push(src.subarray(controls+16*i,controls+16*(i+1)));bezier++
   }
  }
  return {type,bytes:join([uint(type),uint(track.frames.length),uint(bezier),...pieces])}
 }
 function compatible(a,b){
  if(!a||!b||a.name!==b.name||a.parent?.name!==b.parent?.name||a.inherit!==b.inherit)return false
  // Local transforms can be shared only in the same rest basis and units.
  return ['rotation','length','scaleX','scaleY','shearX','shearY'].every(k=>Math.abs(a[k]-b[k])<.01)
 }
 function adapt(src,dst,from,to){
  const s=sections(from),d=sections(to)
  const ratio=to.anim.duration/from.anim.duration
  if(!(ratio>0&&Number.isFinite(ratio)))invalid()
  const names=new Map(dst.strings.map((v,i)=>[v,i+1]))
  const stats={bones:0,slots:0,skipped:0,retimed:Math.abs(1-ratio)>.000001,ratio,kept:[]}
  function convert(t,slot){
   const bytes=t.bytes.slice(),view=new DataView(bytes.buffer)
   if(stats.retimed)for(const i of t.times)view.setFloat32(i,view.getFloat32(i)*ratio)
   if(!t.refs.length)return bytes
   const pieces=[]
   let p=0
   for(const {a,b,index} of t.refs){
    if(!index)continue
    const ref=src.strings[index-1],id=names.get(ref)
    if(!id||!dst.data.skins.some(skin=>skin.getAttachment(slot,ref)))return null
    pieces.push(bytes.subarray(p,a),uint(id));p=b
   }
   pieces.push(bytes.subarray(p))
   return join(pieces)
  }
  for(const slot of [false,true]){
   const map=slot?d.slots:d.bones
   for(const [idx,tracks] of (slot?s.slots:s.bones)){
    const attrs=tracks.flatMap(t=>channels(slot,t.type))
    if(new Set(attrs).size!==attrs.length)throw Error('이식할 동작에 중복 채널이 있습니다. 원래 모션을 유지합니다.')
    const a=slot?src.data.slots[idx]:src.data.bones[idx]
    const b=slot?dst.data.findSlot(a.name):dst.data.findBone(a.name)
    const skip=why=>{stats.skipped++;stats.kept.push({name:a.name,why})}
    if(!b||!compatible(slot?a.boneData:a,slot?b.boneData:b)||slot&&a.blendMode!==b.blendMode){skip('구조 차이');continue}
    let rebuilt=[]
    for(const t of tracks){
     if(slot&&(t.type===3||t.type===4)&&!b.darkColor){skip('이중 색조 미지원');continue}
     const bytes=convert(t,b.index)
     if(!bytes){skip('대상 부품 없음');continue}
     rebuilt.push({type:t.type,bytes})
    }
    if(!rebuilt.length)continue
    const prior=map.get(b.index)||[]
    const retain=()=>{
     const incoming=new Set(rebuilt.flatMap(t=>channels(slot,t.type)))
     return prior.map(t=>keepChannels(slot,t,incoming))
    }
    let remaining=retain()
    if(remaining.includes(false)){
     // The old two-color timeline owns RGB and dark tint together. Preserve
     // both, while still allowing an independent attachment or alpha track.
     skip('기존 이중 색조 보존')
     rebuilt=rebuilt.filter(t=>t.type===0||t.type===5)
     if(!rebuilt.length)continue
     remaining=retain()
     if(remaining.includes(false))invalid()
    }
    const merged=[...rebuilt,...remaining.filter(Boolean)]
    d.total+=merged.length-prior.length
    map.set(b.index,merged)
    stats[slot?'slots':'bones']++
   }
  }
  if(!stats.bones&&!stats.slots)throw Error('안전하게 연결할 공통 뼈나 표시 부품이 없습니다.')
  const body=[uint(d.total)]
  for(const groups of [d.slots,d.bones]){
   body.push(uint(groups.size))
   for(const [index,tracks] of [...groups].sort((a,b)=>a[0]-b[0]))
    body.push(uint(index),uint(tracks.length),...tracks.map(t=>t.bytes))
  }
  body.push(d.tail)
  return {bytes:join(body),...stats}
 }
 // Exercise the re-parsed animation itself. Successful parsing alone doesn't
 // guarantee a slot can be evaluated or that its world transform is finite.
 function validatePose(data,anim){
  const skeleton=new spine.Skeleton(data)
  const skin=data.skins.find(s=>/^(?:JA|JP)$/i.test(s.name))
  if(skin)skeleton.setSkin(skin)
  const end=anim.duration,times=new Set([0,end/2,end])
  for(const line of anim.timelines){
   const stride=line.getFrameEntries()
   if(!(stride>0))invalid()
   const frames=line.frames
   // Frame values and Bezier samples are used between key times too.
   if(!frames.every(Number.isFinite)||line.curves&&!line.curves.every(Number.isFinite))invalid()
   for(let i=0;i<frames.length;i+=stride){
    if(!Number.isFinite(frames[i]))invalid()
    times.add(frames[i])
   }
  }
  const sorted=Array.from(times).sort((a,b)=>a-b)
  const keys=sorted.length<=96?sorted:Array.from({length:96},(_,i)=>sorted[Math.round(i*(sorted.length-1)/95)])
  let last=-1
  for(const t of new Set([0,end/2,end,...keys].sort((a,b)=>a-b))){
   skeleton.setToSetupPose()
   if(last>=0)skeleton.update(t-last)
   anim.apply(skeleton,last,t,false,[],1,spine.MixBlend.replace,spine.MixDirection.mixIn)
   skeleton.updateWorldTransform(spine.Physics.update)
   for(const b of skeleton.bones)if(b.active&&!Number.isFinite(b.a+b.b+b.c+b.d+b.worldX+b.worldY))
     throw Error('이식된 좌표를 확인할 수 없습니다 · '+anim.name+' / '+b.data.name)
   for(const slot of skeleton.slots){
    const c=slot.color,d=slot.darkColor
    if(!Number.isFinite(c.r+c.g+c.b+c.a)||d&&!Number.isFinite(d.r+d.g+d.b))invalid()
   }
   last=t
  }
  return new Set([0,end/2,end,...keys]).size
 }
 // jobs maps original (untranslated) clip names to an immutable donor file set.
 window.transferClips=async function(target,jobs){
  const dst=await read(target),donors=new Map(),changes=[],skipped=[],output=[]
  let at=0
  for(const [name,files] of jobs){
   const to=dst.clips.get(name)
   if(!to){skipped.push(name);continue}
   if(!donors.has(files)){
    const src=await read(files)
    // The binary export identifier may change even for identical structures.
    src.same=equal(src.bytes.subarray(8,src.start),dst.bytes.subarray(8,dst.start))
    donors.set(files,src)
   }
  }
  for(const [name,to] of dst.clips){
   if(!jobs.has(name))continue
   const src=donors.get(jobs.get(name)),from=src.clips.get(name)
   if(!from?.anim.timelines.length||!from.anim.duration||(!src.same&&!to.anim.duration)){skipped.push(name);continue}
   const result=src.same?{bytes:from.body,whole:true}:adapt(src,dst,from,to)
   if(equal(to.body,result.bytes)){skipped.push(name);continue}
   const {bytes,...detail}=result
   changes.push({name,...detail,before:to.anim.duration,donor:from.anim.duration})
   output.push(dst.bytes.subarray(at,to.end-to.body.length),bytes)
   at=to.end
  }
  if(!changes.length)throw Error('선택한 동작이 이미 같거나 호환되는 동작이 없습니다. 다른 출처를 선택하세요.')
  output.push(dst.bytes.subarray(at))
  const files={...target,[dst.key]:new Blob(output)}
  const verified=await read(files)
  if(verified.clips.size!==dst.clips.size||verified.start!==dst.start)invalid()
  const changed=new Set(changes.map(x=>x.name))
  for(const [name,clip] of dst.clips){
   const actual=verified.clips.get(name)
   if(!actual||!Number.isFinite(actual.anim.duration)||!changed.has(name)&&!equal(actual.body,clip.body))invalid()
  }
  for(const change of changes){
   const anim=verified.clips.get(change.name).anim
   change.after=anim.duration
   change.samples=validatePose(verified.data,anim)
  }
  return {files,changes,skipped,animationStart:dst.start}
 }
})()

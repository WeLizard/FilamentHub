/* FilamentHub: static Blender lighting + deterministic Canvas 2D materials. */
(function(global){
  'use strict';
  const images=new Map(),pixelsCache=new Map(),renderCache=new Map(),generations=new WeakMap();
  let manifest=null,base='';
  const clamp=(v,a=0,b=1)=>Math.min(b,Math.max(a,v));
  const engine=()=>global.FHMaterialEngine;
  function image(path){
    const url=/^(data:|blob:|https?:|\/)/.test(path)?path:base+path;
    if(!images.has(url)){
      images.set(url,new Promise((resolve,reject)=>{const img=new Image();img.decoding='async';img.onload=()=>resolve(img);img.onerror=()=>{images.delete(url);reject(new Error('asset_unavailable'));};img.src=url;}));
      if(images.size>28)images.delete(images.keys().next().value);
    }
    return images.get(url);
  }
  function readPixels(img,width,height,packed=false){const c=document.createElement('canvas');c.width=width;c.height=height;const ctx=c.getContext('2d',{willReadFrequently:true});if(!ctx)throw new Error('canvas_unavailable');ctx.imageSmoothingEnabled=!packed;ctx.drawImage(img,0,0,width,height);return ctx.getImageData(0,0,width,height).data;}
  function pick(options){
    if(!manifest)return {fallback:'manifest_unavailable'};
    const visual=engine().normalize(options);
    if(visual.unknownEffects.length)return {fallback:'unsupported_effects',unknownEffects:visual.unknownEffects,visual};
    if(options.kind==='rod'){
      const spec=manifest.rod,pair=spec&&spec.variants&&spec.variants[visual.finish];
      if(!pair)return {fallback:'asset_unavailable'};
      const maps=Object.assign({},spec.maps||{});if(!maps.angle&&spec.angleMap)maps.angle=spec.angleMap;
      return {kind:'rod',pair,maps,frame:visual.finish,width:spec.width,height:spec.height,visual,options};
    }
    const hasMass=options.remainingWeightG!==null&&options.remainingWeightG!==undefined&&Number.isFinite(Number(options.remainingWeightG));
    const hasPct=options.pct!==null&&options.pct!==undefined&&Number.isFinite(Number(options.pct));
    if(!hasMass&&!hasPct)return {fallback:'unknown_remaining',unknown:true};
    const capacity=Number(options.fullWeightG);
    if(hasMass&&(!Number.isFinite(capacity)||capacity<=0))return {fallback:'unknown_capacity',unknown:true};
    const fill=hasMass?clamp(Number(options.remainingWeightG)/capacity):clamp(Number(options.pct)/100);
    const spec=manifest.spool,frames=spec&&spec.frames;if(!frames||!frames.length)return {fallback:'asset_unavailable'};
    let pair=frames[0];for(const frame of frames)if(Math.abs(frame.fill-fill)<Math.abs(pair.fill-fill))pair=frame;
    return {kind:'spool',pair,maps:{},frame:pair.fill,fill,width:spec.width,height:spec.height,visual,options};
  }
  async function pixelsFor(selection){
    const scale=clamp(Number(selection.options.resolutionScale)||1,.25,1),width=Math.max(1,Math.round(selection.width*scale)),height=Math.max(1,Math.round(selection.height*scale));
    const sources={black:selection.pair.black,white:selection.pair.white,...selection.maps};
    const key=JSON.stringify([sources,width,height]);if(pixelsCache.has(key))return pixelsCache.get(key);
    const pending=(async()=>{const result={width,height};await Promise.all(Object.entries(sources).map(async([name,path])=>{result[name]=readPixels(await image(path),width,height,name.endsWith('16'));}));return result;})();
    pixelsCache.set(key,pending);if(pixelsCache.size>10)pixelsCache.delete(pixelsCache.keys().next().value);
    try{return await pending;}catch(error){pixelsCache.delete(key);throw error;}
  }
  async function composite(selection){
    const spool=selection.kind==='spool',visual=selection.visual;
    // The spool is a matte illustration: of the material it shows only the colours.
    const materialOptions=spool?{colorHex:visual.color,visualSettings:{color_type:visual.colorType,colors:visual.colors,finish:'matte'},exposure:selection.options.exposure}:selection.options;
    const key=JSON.stringify([selection.kind,selection.frame,selection.options.resolutionScale||1,engine().materialKey(materialOptions),selection.pair,selection.maps]);
    if(renderCache.has(key))return renderCache.get(key);
    const pending=(async()=>{const data=await pixelsFor(selection),result=spool?engine().composeSpool(data,materialOptions,manifest.spool.geometry,selection.frame):engine().compose(data,materialOptions),canvas=document.createElement('canvas');canvas.width=result.width;canvas.height=result.height;const ctx=canvas.getContext('2d');if(!ctx)throw new Error('canvas_unavailable');const output=ctx.createImageData(result.width,result.height);output.data.set(result.data);ctx.putImageData(output,0,0);return canvas;})();
    renderCache.set(key,pending);if(renderCache.size>42)renderCache.delete(renderCache.keys().next().value);
    try{return await pending;}catch(error){renderCache.delete(key);throw error;}
  }
  function fallback(element,reason,unknown){element.classList.remove('baked-ready');element.classList.toggle('unknown-art',!!unknown);element.dataset.renderState=reason;const canvas=element.querySelector('canvas[data-baked-canvas]');if(canvas)canvas.hidden=true;element.dispatchEvent(new CustomEvent('fh-art-state',{bubbles:true,detail:{state:'fallback',reason}}));return {state:'fallback',reason};}
  async function render(element,options){
    const generation=(generations.get(element)||0)+1;generations.set(element,generation);
    const selected=pick(options);if(selected.visual){element.dataset.effects=selected.visual.effects.join(',');element.dataset.unknownEffects=selected.visual.unknownEffects.join(',');element.dataset.additives=selected.visual.additives.map(item=>item.code).join(',');element.dataset.unknownAdditives=selected.visual.unknownAdditives.join(',');element.dataset.colorType=selected.visual.colorType;element.dataset.transparency=String(selected.visual.transparency);element.dataset.finish=selected.visual.finish;}if(options.forceFallback)return fallback(element,'forced_fallback',selected.unknown);if(selected.fallback)return fallback(element,selected.fallback,selected.unknown);
    element.dataset.renderState='loading';
    try{const result=await composite(selected);if(generations.get(element)!==generation)return {state:'superseded'};let canvas=element.querySelector('canvas[data-baked-canvas]');if(!canvas){canvas=document.createElement('canvas');canvas.dataset.bakedCanvas='';canvas.setAttribute('aria-hidden','true');element.appendChild(canvas);}canvas.width=result.width;canvas.height=result.height;const ctx=canvas.getContext('2d');if(!ctx)throw new Error('canvas_unavailable');ctx.drawImage(result,0,0);canvas.hidden=false;element.classList.add('baked-ready');element.classList.remove('unknown-art');element.dataset.renderState='ready';element.dataset.displayedFill=selected.kind==='spool'?String(selected.frame):'';element.dispatchEvent(new CustomEvent('fh-art-state',{bubbles:true,detail:{state:'ready',fill:selected.frame}}));return {state:'ready',fill:selected.frame};}
    catch(error){if(generations.get(element)!==generation)return {state:'superseded'};return fallback(element,error.message||'render_failed',false);}
  }
  function configure(data,assetBase){manifest=data;base=assetBase||'';images.clear();pixelsCache.clear();renderCache.clear();}
  global.FHBlenderAssets={configure,render,pick,normalizeVisual:options=>engine().normalize(options),normalizeColor:value=>engine().normalizeColor(value),cacheInfo:()=>({images:images.size,pixels:pixelsCache.size,renders:renderCache.size})};
})(window);

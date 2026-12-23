/* Deterministic 2D material illustration over Blender geometry and lighting.
   FilamentHub change to the v3 package: options.exposure (default 1) scales the lit
   colour term, because the neutral renders are dim and colours came out about half as bright.
   No animation loop, WebGL, DOM access or random seed drift. */
(function(global){
  'use strict';
  const EFFECTS=['carbon','carbonaceous','glass','metallic','wood','microspheres','particles','glitter','fibers','stone','luminescent','pearlescent','color_shift','fluorescent','uv_reactive','photochromic'];
  const ALIASES={carbon_fiber:'carbon',glass_fiber:'glass',glass_beads:'microspheres',hollow_spheres:'microspheres',aramid_fiber:'fibers',basalt_fiber:'fibers',natural_fiber:'fibers',bamboo:'wood',cork:'wood',metal_powder:'metallic',mineral:'stone',ceramic:'stone',carbon_nanotubes:'carbonaceous',carbon_black:'carbonaceous',graphene:'carbonaceous',ptfe:'particles'};
  const LINEAR=new Float32Array(256);
  for(let i=0;i<256;i++){const s=i/255;LINEAR[i]=s<=.04045?s/12.92:Math.pow((s+.055)/1.055,2.4);}
  /** Turns of the strand around itself per turn of the spool: neighbouring turns show the colours slightly shifted. */
  const SPOOL_TWIST=.13;
  const SPOOL_SAMPLES=[[.2,.35],[.45,.8],[.6,.2],[.85,.65]];
  /** The plastic body differs between the two frames only by the light the winding throws on it. */
  const SPOOL_BODY_BOUNCE=6;
  const clamp=(v,a=0,b=1)=>Math.min(b,Math.max(a,v));
  const lerp=(a,b,t)=>a+(b-a)*t;
  const smooth=(a,b,x)=>{const t=clamp((x-a)/(b-a));return t*t*(3-2*t);};
  const fract=x=>x-Math.floor(x);
  function encode(v){v=clamp(v);return Math.round(255*(v<=.0031308?v*12.92:1.055*Math.pow(v,1/2.4)-.055));}
  function hex(v){const s=String(v||'').trim().replace(/^#/,'');if(/^[\da-f]{6}$/i.test(s))return '#'+s.toUpperCase();if(/^[\da-f]{3}$/i.test(s))return '#'+s.split('').map(c=>c+c).join('').toUpperCase();return '#FFFFFF';}
  function rgb(s){s=hex(s);return [LINEAR[parseInt(s.slice(1,3),16)],LINEAR[parseInt(s.slice(3,5),16)],LINEAR[parseInt(s.slice(5,7),16)]];}
  function hash(x,y,seed=0){let h=Math.imul(x|0,374761393)^Math.imul(y|0,668265263)^Math.imul(seed|0,1442695041);h=Math.imul(h^(h>>>13),1274126177);return ((h^(h>>>16))>>>0)/4294967295;}
  function noise(x,y,seed){const ix=Math.floor(x),iy=Math.floor(y),fx=fract(x),fy=fract(y),sx=fx*fx*(3-2*fx),sy=fy*fy*(3-2*fy);return lerp(lerp(hash(ix,iy,seed),hash(ix+1,iy,seed),sx),lerp(hash(ix,iy+1,seed),hash(ix+1,iy+1,seed),sx),sy);}
  function dot(u,v,fu,fv,seed,elongation=1){const x=u*fu,y=v*fv,ix=Math.floor(x),iy=Math.floor(y),rnd=hash(ix,iy,seed),dx=(fract(x)-(.25+.5*rnd))*elongation,dy=fract(y)-(.25+.5*hash(ix,iy,seed+3)),r=.09+.16*hash(ix,iy,seed+9);return (1-smooth(r*.65,r,Math.hypot(dx,dy)))*(.3+.7*rnd);}
  function spectrum(t){const h=fract(t)*6,x=1-Math.abs(h%2-1);if(h<1)return [1,x,.06];if(h<2)return [x,1,.06];if(h<3)return [.06,1,x];if(h<4)return [.06,x,1];if(h<5)return [x,.06,1];return [1,.06,x];}
  function normalize(options={}){
    const settings=options.visualSettings||{},catalog=global.FHMaterialProfiles,additives=catalog?catalog.normalize(options.additives):[],unknownAdditives=additives.filter(item=>!catalog.byCode[item.code]).map(item=>item.code);
    const raw=Array.isArray(settings.effects)&&settings.effects.length?settings.effects:settings.filler?[settings.filler]:[];
    const requested=[...new Set([...raw.map(e=>ALIASES[e]||e),...(catalog?catalog.derive(additives):[])].filter(e=>e!=='none'))];
    const effects=requested.filter(e=>EFFECTS.includes(e)),unknownEffects=requested.filter(e=>!EFFECTS.includes(e));
    const colors=(Array.isArray(settings.colors)&&settings.colors.length?settings.colors:[options.colorHex]).map(hex);
    const context=options.context||{};
    return {colors,color:colors[0],finish:['matte','satin','glossy','silk'].includes(settings.finish||options.finish)?(settings.finish||options.finish):'matte',colorType:['single','two','three','four','gradient','transition','thermochromic'].includes(settings.color_type)?settings.color_type:'single',effects,unknownEffects,additives,unknownAdditives,transparency:!!settings.transparency,transparencyStrength:clamp(options.transparencyStrength===undefined?1:Number(options.transparencyStrength)),strengths:options.effectStrengths||{},exposure:clamp(Number(options.exposure)||1,.5,4),context:{heat:clamp(Number(context.heat)||0),uv:clamp(Number(context.uv)||0),dark:clamp(Number(context.dark)||0),lightAngle:clamp(Number(context.lightAngle)||0,-1,1)}};
  }
  function materialKey(options){const n=normalize(options);return JSON.stringify(n);}
  function surfaceUV(data,i){
    let u=data.axial16?(data.axial16[i]*256+data.axial16[i+1])/65535:data.position?LINEAR[data.position[i]]:0;
    let v=data.angle16?(data.angle16[i]*256+data.angle16[i+1])/65535:data.angle?LINEAR[data.angle[i]]:0;
    if(data.position&&data.surfaceIds&&Math.max(data.surfaceIds[i+1],data.surfaceIds[i+2])>data.surfaceIds[i]){u+=(LINEAR[data.position[i+1]]-.5)*.262;v=LINEAR[data.position[i+2]]*.318;}
    return [u,v];
  }
  function reliefField(data,n,add){
    const cf=n.effects.includes('carbon'),gf=n.effects.includes('glass'),basalt=add.has('basalt_fiber'),cork=add.has('cork'),ceramic=add.has('ceramic');
    if(!cf&&!gf&&!basalt&&!cork&&!ceramic)return null;
    const out=new Float32Array(data.width*data.height);
    for(let pixel=0;pixel<out.length;pixel++){const i=pixel*4;if(data.white[i+3]<1)continue;const [u,v]=surfaceUV(data,i);let height=0;
      if(cf)height+=.62*(.66*noise(u*181,v*113,470)+.34*noise(u*67,v*176,471));
      if(gf)height+=.88*(.72*noise(u*97,v*67,570)+.28*noise(u*211,v*154,571));
      if(basalt)height+=.38*noise(u*154,v*102,670);
      if(cork)height+=.44*noise(u*57,v*42,817);
      if(ceramic)height+=.21*noise(u*140,v*80,238);
      out[pixel]=height;
    }
    return out;
  }
  function boxBlur(mask,w,h,radius){
    const horizontal=new Float32Array(mask.length),out=new Float32Array(mask.length),d=radius*2+1;
    for(let y=0;y<h;y++){const row=y*w;let sum=0;for(let x=0;x<=radius&&x<w;x++)sum+=mask[row+x];for(let x=0;x<w;x++){horizontal[row+x]=sum/d;if(x-radius>=0)sum-=mask[row+x-radius];if(x+radius+1<w)sum+=mask[row+x+radius+1];}}
    for(let x=0;x<w;x++){let sum=0;for(let y=0;y<=radius&&y<h;y++)sum+=horizontal[y*w+x];for(let y=0;y<h;y++){out[y*w+x]=sum/d;if(y-radius>=0)sum-=horizontal[(y-radius)*w+x];if(y+radius+1<h)sum+=horizontal[(y+radius+1)*w+x];}}
    return out;
  }
  function applyHalo(result,shape,n,fx){
    const lum=fx.luminescent*(.13+.7*n.context.dark),fluor=fx.fluorescent*(.1*(1-n.context.dark)+.7*n.context.uv);if(lum+fluor===0)return;
    const w=result.width,h=result.height,mask=new Float32Array(w*h),out=result.data;
    for(let pixel=0;pixel<mask.length;pixel++)mask[pixel]=shape[pixel*4+3]/255;
    const radius=Math.max(2,Math.round(w*.014)),blurred=boxBlur(boxBlur(mask,w,h,radius),w,h,Math.max(1,Math.round(radius*.55)));
    const base=rgb(n.color),maxc=Math.max(...base,.05),color=[(.45*lum+base[0]/maxc*fluor)/(lum+fluor),(lum+base[1]/maxc*fluor)/(lum+fluor),(.58*lum+base[2]/maxc*fluor)/(lum+fluor)];
    let haloPixels=0;
    for(let pixel=0;pixel<mask.length;pixel++){const i=pixel*4,a=out[i+3]/255,halo=clamp(blurred[pixel]*(lum+fluor)),combined=a+halo*(1-a);if(combined<=0)continue;for(let k=0;k<3;k++)out[i+k]=encode((LINEAR[out[i+k]]*a+color[k]*halo*(1-a))/combined);out[i+3]=Math.round(combined*255);if(shape[i+3]===0&&out[i+3]>2)haloPixels++;}
    result.haloPixels=haloPixels;
  }
  function compose(data,options={}){
    const n=normalize(options),w=data.width,h=data.height,black=data.black,white=data.white,angle=data.angle,position=data.position,normal=data.normal,thickness=data.thickness,axial16=data.axial16,angle16=data.angle16,surfaceIds=data.surfaceIds;
    const out=new Uint8ClampedArray(white.length);
    const colors=n.colors.slice(0,5).map(rgb);while(colors.length<5)colors.push(colors[colors.length-1]);
    const fx=Object.fromEntries(EFFECTS.map(e=>[e,n.effects.includes(e)?clamp(n.strengths[e]===undefined?1:Number(n.strengths[e])):0]));
    const heat=n.context.heat,uv=n.context.uv,dark=n.context.dark,lightAngle=n.context.lightAngle,add=new Set(n.additives.map(item=>item.code));
    const relief=reliefField(data,n,add);
    const multi={two:2,three:3,four:4}[n.colorType]||1;
    const cold=colors[0],hot=colors[1];
    if(!n.effects.length&&!n.transparency&&n.colorType==='single'&&dark===0){
      for(let i=0;i<out.length;i+=4){out[i+3]=white[i+3];if(!white[i+3])continue;for(let channel=0;channel<3;channel++){const b=LINEAR[black[i+channel]],d=Math.max(0,LINEAR[white[i+channel]]-b);out[i+channel]=encode(b+cold[channel]*d*n.exposure);}}
      return {width:w,height:h,data:out};
    }
    for(let i=0;i<out.length;i+=4){
      const shapeAlpha=white[i+3]/255;if(shapeAlpha<=0){out[i+3]=0;continue;}
      const pixel=i/4,px=pixel%w,py=(pixel-px)/w;
      let u=axial16?(axial16[i]*256+axial16[i+1])/65535:position?LINEAR[position[i]]:px/(w-1),v=angle16?(angle16[i]*256+angle16[i+1])/65535:angle?LINEAR[angle[i]]:py/(h-1);
      let nx=normal?2*LINEAR[normal[i]]-1:0,ny=normal?2*LINEAR[normal[i+1]]-1:Math.cos(v*Math.PI*2),nz=normal?2*LINEAR[normal[i+2]]-1:.8;
      const nl=Math.hypot(nx,ny,nz)||1;nx/=nl;ny/=nl;nz/=nl;
      const thick=thickness?LINEAR[thickness[i]]:Math.sqrt(Math.max(0,1-Math.pow((py/h-.5)*2,2)));
      let c=colors[Math.min(multi-1,Math.floor(v*multi))],cr=c[0],cg=c[1],cb=c[2];
      if(n.colorType==='gradient'||n.colorType==='transition'){
        const count=n.colorType==='transition'?Math.min(2,n.colors.length):Math.min(5,n.colors.length),span=Math.max(1,count-1),scaled=clamp(1-u)*span,idx=Math.min(count-2,Math.floor(scaled));
        if(count>1){const fraction=scaled-idx;cr=lerp(colors[idx][0],colors[idx+1][0],fraction);cg=lerp(colors[idx][1],colors[idx+1][1],fraction);cb=lerp(colors[idx][2],colors[idx+1][2],fraction);}
      }else if(n.colorType==='thermochromic'){const t=smooth(.25,.75,heat);cr=lerp(cold[0],hot[0],t);cg=lerp(cold[1],hot[1],t);cb=lerp(cold[2],hot[2],t);}
      // Cylinder UV is singular on a flat cut face. Use its physical Y/Z plane
      // for filler texture, while colour sectors retain the continuous angular map.
      if(position&&surfaceIds&&Math.max(surfaceIds[i+1],surfaceIds[i+2])>surfaceIds[i]){u+=(LINEAR[position[i+1]]-.5)*.262;v=LINEAR[position[i+2]]*.318;}
      let diffuse=1,spec=1,ar=0,ag=0,ab=0;
      const rim=Math.pow(1-clamp(nz),1.25);
      if(relief){const bump=relief[pixel],left=px>0&&white[i-1]>127?relief[pixel-1]:bump,right=px<w-1&&white[i+7]>127?relief[pixel+1]:bump,up=py>0&&white[i-w*4+3]>127?relief[pixel-w]:bump,down=py<h-1&&white[i+w*4+3]>127?relief[pixel+w]:bump;const dx=(right-left)*2.8,dy=(down-up)*2.8,bx=nx-dx,by=ny+dy,bz=nz,bl=Math.hypot(bx,by,bz)||1;const original=.32+.68*clamp(nx*-.3+ny*.5+nz*.81),bumped=.32+.68*clamp((bx*-.3+by*.5+bz*.81)/bl);diffuse*=clamp(bumped/original,.38,1.7);spec*=.52+.95*Math.pow(clamp((bx*-.18+by*.25+bz*.95)/bl),10);}
      const light=Math.pow(clamp(nx*Math.sin(lightAngle*1.4)+ny*.34+nz*Math.cos(lightAngle*1.4)),8);
      if(fx.carbon){const f=fx.carbon,grain=noise(u*175,v*112,31);diffuse*=1-f*(.28+.12*grain);spec*=1-.65*f;cr*=1-.18*f;cg*=1-.18*f;cb*=1-.18*f;}
      if(fx.carbonaceous){const f=fx.carbonaceous,g=noise(u*(add.has('carbon_black')?310:add.has('graphene')?135:235),v*(add.has('carbon_black')?220:125),53);diffuse*=1-f*(add.has('graphene')?.42:add.has('carbon_black')?.66:.55)+(add.has('carbon_black')?-.035:-.12)*g*f;spec*=1-(add.has('graphene')?.3:.76)*f;}
      if(fx.glass){const f=fx.glass,g=Math.pow(noise(u*137,v*93,71),5);const shine=g*(.05+.14*light)*f;ar+=shine;ag+=shine*1.04;ab+=shine*1.11;cr=lerp(cr,.79,f*.09);cg=lerp(cg,.83,f*.09);cb=lerp(cb,.87,f*.09);diffuse*=1-.09*f;spec*=1+.35*f;}
      if(fx.metallic){const f=fx.metallic,g=noise(u*170,v*85,101);diffuse*=1-.27*f;spec*=1+1.8*f;const shine=f*(.025+.13*light)*(.4+.6*g);ar+=shine*.94;ag+=shine*.97;ab+=shine;}
      if(fx.wood){const f=fx.wood,cork=add.has('cork'),bamboo=add.has('bamboo'),grain=cork?noise(u*57,v*42,817):bamboo?noise(u*83,v*127,819):noise(u*137,v*91,81),grain2=cork?Math.pow(noise(u*123,v*91,818),2):noise(u*269,v*189,56),thread=bamboo?dot(u+.012*Math.sin(v*23),v,57,93,820,.25):0,tint=f*(cork?.18:bamboo?.12:.15);cr=lerp(cr,bamboo?.61:cork?.32:.42,tint);cg=lerp(cg,bamboo?.37:cork?.14:.19,tint);cb=lerp(cb,bamboo?.13:cork?.055:.07,tint);diffuse*=1-f*(.04+(cork?.34:.21)*grain+.14*grain2+.25*thread);spec*=1-(cork?.8:.65)*f;}
      if(fx.microspheres){const f=fx.microspheres,hollow=add.has('hollow_spheres'),bead=dot(u,v,hollow?48:72,hollow?30:38,hollow?138:131);const m=bead*f*.55;cr=lerp(cr,.9,m);cg=lerp(cg,.92,m);cb=lerp(cb,.95,m);diffuse*=1-.12*f;spec*=1-(hollow?.65:.12)*f;ar+=bead*f*(hollow?.015:.08);ag+=bead*f*.04;ab+=bead*f*.04;}
      if(fx.particles){const f=fx.particles,p=dot(u,v,add.has('ptfe')?90:45,add.has('ptfe')?53:25,151),rnd=add.has('ptfe')?1:hash(Math.floor(u*45),Math.floor(v*25),155);if(rnd>.55){cr=lerp(cr,.78,p*f*.65);cg=lerp(cg,.79,p*f*.65);cb=lerp(cb,.82,p*f*.65);}else diffuse*=1-p*f*.77;spec*=1-.13*f;}
      if(fx.glitter){const f=fx.glitter,spot=dot(u,v,38,24,191),rnd=hash(Math.floor(u*38),Math.floor(v*24),192),s=spectrum(rnd);const bright=spot*f*(.4+1.1*light);ar+=bright*(.75+.25*s[0]);ag+=bright*(.75+.25*s[1]);ab+=bright*(.75+.25*s[2]);spec*=1+.18*f;}
      if(fx.fibers){const f=fx.fibers,basalt=add.has('basalt_fiber'),aramid=add.has('aramid_fiber'),thread=dot(u+.04*Math.sin(v*18),v,basalt?61:aramid?29:23,basalt?65:aramid?67:39,basalt?219:aramid?217:213,basalt?.4:aramid?.12:.19),g=noise(u*10,v*90,214);const m=thread*f*.65;cr=lerp(cr,basalt?.16:aramid?.67:.48,m);cg=lerp(cg,basalt?.14:aramid?.49:.34,m);cb=lerp(cb,basalt?.12:aramid?.1:.15,m);diffuse*=1-f*((basalt?.17:.09)+.17*g);spec*=1-.42*f;}
      if(fx.stone){const f=fx.stone,ceramic=add.has('ceramic'),g=noise(u*(ceramic?140:42),v*(ceramic?80:22),ceramic?238:231),cloud=noise(u*(ceramic?32:7),v*(ceramic?20:4),233),chip=dot(u,v,ceramic?105:32,ceramic?68:18,234);const m=f*(.18+.25*cloud);cr=lerp(cr,.32,m);cg=lerp(cg,.34,m);cb=lerp(cb,.36,m);diffuse*=1-f*(.12+.28*g);ar+=chip*f*.09;ag+=chip*f*.09;ab+=chip*f*.1;spec*=1-.55*f;}
      if(fx.pearlescent){const f=fx.pearlescent,tint=spectrum(.57+nx*.14+ny*.08+lightAngle*.16),pearl=f*(.035+.15*rim+.08*light);ar+=pearl*(.55+.45*tint[0]);ag+=pearl*(.55+.45*tint[1]);ab+=pearl*(.55+.45*tint[2]);cr=lerp(cr,.86,f*.07);cg=lerp(cg,.88,f*.07);cb=lerp(cb,.92,f*.07);spec*=1+.35*f;}
      if(fx.color_shift){const f=fx.color_shift,tint=spectrum(.65+nx*.23+ny*.12+u*.04+lightAngle*.28),m=f*(.3+.38*rim);cr=lerp(cr,tint[0],m);cg=lerp(cg,tint[1],m);cb=lerp(cb,tint[2],m);spec*=1+.5*f;}
      if(fx.fluorescent){const f=fx.fluorescent,maxc=Math.max(cr,cg,cb,.08),boost=1+.12*f;cr=Math.min(1,cr*boost);cg=Math.min(1,cg*boost);cb=Math.min(1,cb*boost);ar+=f*(.015+.24*uv)*(.42+.58*Math.pow(clamp(nz),1.2))*cr/maxc;ag+=f*(.015+.24*uv)*(.42+.58*Math.pow(clamp(nz),1.2))*cg/maxc;ab+=f*(.015+.24*uv)*(.42+.58*Math.pow(clamp(nz),1.2))*cb/maxc;}
      if(fx.uv_reactive){const f=fx.uv_reactive,t=uv*f;cr=lerp(cr,hot[0],t*.86);cg=lerp(cg,hot[1],t*.86);cb=lerp(cb,hot[2],t*.86);ar+=hot[0]*t*.27;ag+=hot[1]*t*.27;ab+=hot[2]*t*.27;}
      if(fx.photochromic){const f=fx.photochromic,t=uv*f;cr=lerp(cr,hot[0]*.43,t);cg=lerp(cg,hot[1]*.43,t);cb=lerp(cb,hot[2]*.43,t);diffuse*=1-.1*t;}
      if(fx.luminescent){const f=fx.luminescent;cr=lerp(cr,.4,f*.1);cg=lerp(cg,.88,f*.1);cb=lerp(cb,.5,f*.1);const facing=.42+.58*Math.pow(clamp(nz),1.2),glow=f*(.015+.22*dark)*facing;ar+=glow*.45;ag+=glow;ab+=glow*.58;}
      const lightDiffuse=1-.87*dark,lightSpec=1-.62*dark;
      let sr=LINEAR[black[i]]*spec*lightSpec+ar,sg=LINEAR[black[i+1]]*spec*lightSpec+ag,sb=LINEAR[black[i+2]]*spec*lightSpec+ab;
      let dr=Math.max(0,LINEAR[white[i]]-LINEAR[black[i]])*cr*diffuse*lightDiffuse*n.exposure,dg=Math.max(0,LINEAR[white[i+1]]-LINEAR[black[i+1]])*cg*diffuse*lightDiffuse*n.exposure,db=Math.max(0,LINEAR[white[i+2]]-LINEAR[black[i+2]])*cb*diffuse*lightDiffuse*n.exposure;
      let alpha=1;
      if(n.transparency){const opacity=lerp(1,.12+.49*Math.pow(clamp(thick),.62)+.13*rim,n.transparencyStrength);alpha=clamp(Math.max(opacity,Math.max(sr,sg,sb)*.85),.05,1);dr*=opacity;dg*=opacity;db*=opacity;}
      out[i]=encode((dr+sr)/alpha);out[i+1]=encode((dg+sg)/alpha);out[i+2]=encode((db+sb)/alpha);out[i+3]=Math.round(shapeAlpha*alpha*255);
    }
    const result={width:w,height:h,data:out};applyHalo(result,data.white,n,fx);return result;
  }
  // Where each picture point sits on the winding, from the camera and the sizes of the
  // Blender model (manifest.spool.geometry): the frames carry no coordinate maps.
  function windingSampler(geometry,fill,w,h){
    const {camera,lens,sensor,core,full,width,pitch}=geometry,tube=pitch/2,half=width/2;
    const radius=Math.sqrt(core*core+fill*(full*full-core*core)),centre=radius-tube,turns=width/pitch-1;
    const distance=Math.hypot(camera[0],camera[1]),fx=-camera[0]/distance,fy=-camera[1]/distance,tan=sensor/2/lens;
    const rings=Math.max(1,Math.round((radius-core)/pitch));
    return (px,py)=>{
      const sx=(px/w*2-1)*tan,dz=(1-py/h*2)*tan,dx=fx+fy*sx,dy=fy-fx*sx;
      const face=(-half-camera[1])/dy,ex=camera[0]+dx*face,ez=dz*face,er=Math.hypot(ex,ez);
      if(er<=radius){
        if(er<core-pitch)return null;
        const depth=Math.max(0,radius-er)/pitch,ring=Math.min(rings-1,Math.floor(depth));
        return {end:true,ring,rings,turns,across:clamp((depth-ring)*2-1,-1,1),angle:Math.atan2(ez,ex)/(2*Math.PI)};
      }
      const a=dx*dx+dz*dz,b=camera[0]*dx,c=camera[0]*camera[0],root=b*b-a*(c-radius*radius);
      if(root<0)return null;
      let hit=null;
      // The turns are round: step under the outer radius until the ray meets one.
      const near=(-b-Math.sqrt(root))/a,step=tube*.3/Math.hypot(dx,dz);
      for(let i=0;i<9;i++){
        const t=near+i*step,x=camera[0]+dx*t,z=dz*t,y=camera[1]+dy*t,angle=Math.atan2(z,x)/(2*Math.PI);
        if(y<-half||y>half){if(hit)break;continue;}
        const place=(y+half-tube)/pitch-angle,turn=Math.round(place),across=clamp((place-turn)*2,-1,1);
        hit={end:false,turn,turns,across,angle};
        if(Math.hypot(x,z)<=centre+tube*Math.sqrt(1-across*across))break;
      }
      return hit;
    };
  }
  /** The spool in several colours: strands coloured in section, a gradient, or a colour change. */
  function composeSpool(data,options,geometry,fill){
    const n=normalize(options),strands={two:2,three:3,four:4}[n.colorType]||0,blended=n.colorType==='gradient'||n.colorType==='transition';
    const limit=strands||(n.colorType==='transition'?2:5),palette=(strands||blended?n.colors.slice(0,limit):[n.color]).map(rgb);
    if(palette.length<2||fill<=0||!geometry)return compose(data,{colorHex:n.color,exposure:options.exposure});
    const w=data.width,h=data.height,{black,white}=data,out=new Uint8ClampedArray(white.length),sample=windingSampler(geometry,fill,w,h);
    const mean=[0,1,2].map(k=>palette.reduce((sum,c)=>sum+c[k],0)/palette.length);
    const blend=t=>{const scaled=clamp(t)*(palette.length-1),i=Math.min(palette.length-2,Math.floor(scaled)),f=scaled-i;return [0,1,2].map(k=>lerp(palette[i][k],palette[i+1][k],f));};
    // A strand thinner than a few pixels shows its main colour: stripes finer than that would mix into a colour the filament does not have.
    const detail=smooth(96,384,w);
    const colourAt=point=>{
      if(!point)return mean;
      if(strands){
        // On the side only the last turn of each layer is seen: its twist wanders around the spool, without a seam.
        const twist=point.end?point.ring*.06+.05*Math.sin(2*Math.PI*(point.angle+point.ring*.37)):(point.turn+point.angle)*SPOOL_TWIST;
        return palette[Math.floor(fract(Math.acos(point.across*detail)/(2*Math.PI)+twist)*palette.length)];
      }
      if(n.colorType==='transition')return blend(point.end?smooth(.15,.85,(point.ring+.5)/point.rings):0);
      return blend(point.end?1-(point.ring+.5)/point.rings:1-(point.turn+point.angle)/point.turns);
    };
    for(let i=0;i<out.length;i+=4){
      out[i+3]=white[i+3];if(!white[i+3])continue;
      const px=i/4%w,py=(i/4-px)/w;let colour=mean;
      if(white[i+1]-black[i+1]>SPOOL_BODY_BOUNCE){colour=[0,0,0];for(const [ox,oy] of SPOOL_SAMPLES){const c=colourAt(sample(px+ox,py+oy));for(let k=0;k<3;k++)colour[k]+=c[k]/SPOOL_SAMPLES.length;}}
      for(let k=0;k<3;k++){const b=LINEAR[black[i+k]],d=Math.max(0,LINEAR[white[i+k]]-b);out[i+k]=encode(b+colour[k]*d*n.exposure);}
    }
    return {width:w,height:h,data:out};
  }
  global.FHMaterialEngine={EFFECTS,ALIASES,LINEAR,normalize,materialKey,compose,composeSpool,normalizeColor:hex,metadata:{effects:EFFECTS,finishes:['matte','satin','glossy','silk'],colorTypes:['single','two','three','four','gradient','transition','thermochromic'],additives:global.FHMaterialProfiles?.metadata.additiveCodes||[],decorativeEffects:global.FHMaterialProfiles?.decorative||[]}};
})(window);

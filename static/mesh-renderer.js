// Indexed GLB renderer. Both paths use the viewport's projection and world-space section plane.
(function(global) {
  'use strict';
  function camera(v) {
    const c=Math.cos(v.yaw), s=Math.sin(v.yaw), a=Math.cos(v.pitch), b=Math.sin(v.pitch);
    const cut=v.sectionPos*2.2;
    return {
      right:v.planMode?[1,0,0]:[c,-s,0],
      up:v.planMode?[0,1,0]:[-s*b,-c*b,a],
      near:v.planMode?[0,0,1]:[s*a,c*a,b],
      k:Math.min(v.width,v.height)*0.25*v.zoom,
      x:v.width/2+v.panX,y:v.height*(v.planMode?0.5:0.52)+v.panY,
      perspective:v.planMode || v.orthographic?0:0.55/6.8,
      plane:[v.sectionAxis==='x'?cut:4,v.sectionAxis==='y'?cut*0.5:4,v.sectionAxis==='z'?cut*0.55:4]
    };
  }

  function program(gl,vertex,fragment) {
    const p=gl.createProgram();
    for(const [type,source] of [[gl.VERTEX_SHADER,vertex],[gl.FRAGMENT_SHADER,fragment]]) {
      const shader=gl.createShader(type);
      gl.shaderSource(shader,'#version 300 es\nprecision highp float;\n'+source);
      gl.compileShader(shader);
      if(!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(shader));
      gl.attachShader(p,shader);
      gl.deleteShader(shader);
    }
    gl.linkProgram(p);
    if(!gl.getProgramParameter(p,gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(p));
    return p;
  }

  class GLMesh {
    constructor() {
      this.canvas=document.createElement('canvas');
      const g=this.gl=this.canvas.getContext('webgl2',{antialias:false,preserveDrawingBuffer:true});
      if(!g) throw Error('WebGL2 unavailable');
      this.solid=program(g,`
        layout(location=0) in vec3 position;
        uniform vec3 rightAxis,upAxis,nearAxis;
        uniform vec2 scale,offset;
        uniform float perspective;
        out vec3 world;
        void main(){
          world=position;
          float z=dot(nearAxis,position);
          float w=1.0-perspective*z;
          vec2 xy=vec2(dot(rightAxis,position),dot(upAxis,position));
          gl_Position=vec4(xy*scale+offset*w,-z/5.0,w);
        }`,`
        in vec3 world;
        uniform vec3 plane;
        uniform bool lines;
        out vec4 color;
        void main(){
          vec3 n=cross(dFdx(world),dFdy(world));
          if(any(greaterThan(world,plane))) discard;
          if(lines){ color=vec4(0.20,0.34,0.48,1); return; }
          n=normalize(n);
          float light=0.42+0.52*abs(dot(n,normalize(vec3(0.42,-0.62,0.74))))
                         +0.23*abs(dot(n,normalize(vec3(-0.58,0.48,0.42))));
          color=vec4(vec3(0.72,0.79,0.84)*light,1);
        }`);
      // One pixel per point, one readback per changed view. Never scan all faces per point.
      this.probe=program(g,`
        layout(location=0) in vec3 samplePoint;
        uniform highp sampler2D surface;
        uniform float perspective;
        uniform vec2 size;
        flat out float visible;
        void main(){
          float d=samplePoint.z+0.035;
          float z=0.5-0.1*d/(1.0-perspective*d);
          float nearest=texture(surface,samplePoint.xy).r;
          visible=step(z,nearest);
          float id=float(gl_VertexID);
          vec2 pixel=vec2(mod(id,size.x),floor(id/size.x));
          gl_Position=vec4((pixel+0.5)/size*2.0-1.0,0,1);
          gl_PointSize=1.0;
        }`,`
        flat in float visible;
        out vec4 color;
        void main(){color=vec4(visible,0,0,1);}`);
      this.fbo=g.createFramebuffer();
      this.depth=g.createTexture();
      this.color=g.createRenderbuffer();
      this.samples=g.createBuffer();
      this.buffers=[];
    }
    upload(mesh) {
      const g=this.gl;
      for(const part of this.buffers) for(const b of [part.pos,part.tris,part.lines]) if(b) g.deleteBuffer(b);
      this.mesh=mesh;
      this.buffers=mesh.parts.map(p=>({
        pos:this.buffer(g.ARRAY_BUFFER,p.positions),tris:this.buffer(g.ELEMENT_ARRAY_BUFFER,p.indices)
      }));
    }
    buffer(target,data) {
      const g=this.gl,b=g.createBuffer();
      g.bindBuffer(target,b);
      g.bufferData(target,data,g.STATIC_DRAW);
      return b;
    }
    resize(w,h) {
      const g=this.gl;
      this.canvas.width=w; this.canvas.height=h;
      g.bindFramebuffer(g.FRAMEBUFFER,this.fbo);
      g.bindRenderbuffer(g.RENDERBUFFER,this.color);
      g.renderbufferStorage(g.RENDERBUFFER,g.RGBA8,w,h);
      g.framebufferRenderbuffer(g.FRAMEBUFFER,g.COLOR_ATTACHMENT0,g.RENDERBUFFER,this.color);
      g.bindTexture(g.TEXTURE_2D,this.depth);
      g.texImage2D(g.TEXTURE_2D,0,g.DEPTH_COMPONENT24,w,h,0,g.DEPTH_COMPONENT,g.UNSIGNED_INT,null);
      for(const key of [g.TEXTURE_MIN_FILTER,g.TEXTURE_MAG_FILTER]) g.texParameteri(g.TEXTURE_2D,key,g.NEAREST);
      g.framebufferTexture2D(g.FRAMEBUFFER,g.DEPTH_ATTACHMENT,g.TEXTURE_2D,this.depth,0);
      if(g.checkFramebufferStatus(g.FRAMEBUFFER)!==g.FRAMEBUFFER_COMPLETE) throw Error('Frame buffer unavailable');
    }
    draw(v,cam,points) {
      const g=this.gl,w=v.canvas.width,h=v.canvas.height;
      if(g.isContextLost()) throw Error('WebGL context lost');
      if(this.mesh!==v.mesh) this.upload(v.mesh);
      if(this.canvas.width!==w || this.canvas.height!==h || !this.ready) {
        this.resize(w,h); this.ready=true;
      }
      g.bindFramebuffer(g.FRAMEBUFFER,this.fbo);
      g.viewport(0,0,w,h);
      g.enable(g.DEPTH_TEST);
      g.clear(g.COLOR_BUFFER_BIT|g.DEPTH_BUFFER_BIT);
      g.useProgram(this.solid);
      const loc=k=>g.getUniformLocation(this.solid,k);
      g.uniform3fv(loc('rightAxis'),cam.right);
      g.uniform3fv(loc('upAxis'),cam.up);
      g.uniform3fv(loc('nearAxis'),cam.near);
      g.uniform3fv(loc('plane'),cam.plane);
      g.uniform1i(loc('lines'),v.wireframe?1:0);
      g.uniform1f(loc('perspective'),cam.perspective);
      g.uniform2f(loc('scale'),2*cam.k/v.width,2*cam.k/v.height);
      g.uniform2f(loc('offset'),2*cam.x/v.width-1,1-2*cam.y/v.height);
      g.enableVertexAttribArray(0);
      v.mesh.parts.forEach((part,i)=>{
        if(!part.visible) return;
        const buf=this.buffers[i],idx=part.indices;
        g.bindBuffer(g.ARRAY_BUFFER,buf.pos);
        g.vertexAttribPointer(0,3,g.FLOAT,false,0,0);
        if(v.wireframe && !buf.lines) {
          const edges=new Uint32Array(idx.length*2);
          for(let j=0;j<idx.length;j+=3) {
            const k=2*j;
            edges[k]=edges[k+5]=idx[j]; edges[k+1]=edges[k+2]=idx[j+1]; edges[k+3]=edges[k+4]=idx[j+2];
          }
          buf.lines=this.buffer(g.ELEMENT_ARRAY_BUFFER,edges);
        }
        g.bindBuffer(g.ELEMENT_ARRAY_BUFFER,v.wireframe?buf.lines:buf.tris);
        g.drawElements(v.wireframe?g.LINES:g.TRIANGLES,idx.length*(v.wireframe?2:1),g.UNSIGNED_INT,0);
      });
      g.bindFramebuffer(g.FRAMEBUFFER,null);
      g.disable(g.DEPTH_TEST);
      let hits=null;
      if(points.length) {
        const samples=new Float32Array(points.length*3);
        points.forEach((p,i)=>{
          samples[3*i]=p.sx/v.width;
          samples[3*i+1]=1-p.sy/v.height;
          samples[3*i+2]=p.depth;
        });
        g.useProgram(this.probe);
        g.bindTexture(g.TEXTURE_2D,this.depth);
        g.uniform1f(g.getUniformLocation(this.probe,'perspective'),cam.perspective);
        g.uniform2f(g.getUniformLocation(this.probe,'size'),w,h);
        g.bindBuffer(g.ARRAY_BUFFER,this.samples);
        g.bufferData(g.ARRAY_BUFFER,samples,g.STREAM_DRAW);
        g.vertexAttribPointer(0,3,g.FLOAT,false,0,0);
        g.drawArrays(g.POINTS,0,points.length);
        const rows=Math.ceil(points.length/w);
        hits=new Uint8Array(rows*w*4);
        g.readPixels(0,0,w,rows,g.RGBA,g.UNSIGNED_BYTE,hits);
      }
      g.bindFramebuffer(g.READ_FRAMEBUFFER,this.fbo);
      g.blitFramebuffer(0,0,w,h,0,0,w,h,g.COLOR_BUFFER_BIT,g.NEAREST);
      if(g.getError()!==g.NO_ERROR) throw Error('WebGL draw failed');
      return hits;
    }
  }

  // Software depth buffer for browsers without WebGL2. Keep all triangles, cap pixel cost.
  class SoftwareMesh {
    constructor() {
      this.canvas=document.createElement('canvas');
      this.ctx=this.canvas.getContext('2d');
    }
    draw(v,cam,points) {
      const w=this.canvas.width=Math.ceil(v.width),h=this.canvas.height=Math.ceil(v.height);
      const pixels=this.ctx.createImageData(w,h), rgba=pixels.data;
      const depth=new Float32Array(w*h).fill(-Infinity);
      const [u,t,n]=[cam.right,cam.up,cam.near];
      const q=cam.perspective;
      for(const {positions:p,indices:idx,visible} of v.mesh.parts) {
        if(!visible) continue;
        const screen=new Float32Array(p.length);
        for(let i=0;i<p.length;i+=3) {
          const x=p[i],y=p[i+1],z=p[i+2],d=x*n[0]+y*n[1]+z*n[2],r=1/(1-q*d);
          screen[i]=cam.x+cam.k*r*(x*u[0]+y*u[1]+z*u[2]);
          screen[i+1]=cam.y-cam.k*r*(x*t[0]+y*t[1]+z*t[2]);
          screen[i+2]=d*r;
        }
        const axis=['x','y','z'].indexOf(v.sectionAxis);
        for(let i=0;i<idx.length;i+=3) {
          const a=idx[i]*3,b=idx[i+1]*3,c=idx[i+2]*3;
          const ax=screen[a],ay=screen[a+1],bx=screen[b],by=screen[b+1],cx=screen[c],cy=screen[c+1];
          const left=Math.max(0,Math.floor(Math.min(ax,bx,cx))),right=Math.min(w-1,Math.ceil(Math.max(ax,bx,cx)));
          const top=Math.max(0,Math.floor(Math.min(ay,by,cy))),bottom=Math.min(h-1,Math.ceil(Math.max(ay,by,cy)));
          const area=(bx-ax)*(cy-ay)-(by-ay)*(cx-ax);
          if(Math.abs(area)<1e-8 || left>right || top>bottom) continue;
          const ux=p[b]-p[a],uy=p[b+1]-p[a+1],uz=p[b+2]-p[a+2];
          const vx=p[c]-p[a],vy=p[c+1]-p[a+1],vz=p[c+2]-p[a+2];
          const nx=uy*vz-uz*vy,ny=uz*vx-ux*vz,nz=ux*vy-uy*vx;
          const shade=v.wireframe?0.45:0.45+Math.abs(nx*0.28-ny*0.38+nz*0.47)/Math.sqrt(nx*nx+ny*ny+nz*nz);
          const da=screen[a+2],db=screen[b+2],dc=screen[c+2];
          const edge=v.wireframe?0.55/Math.abs(area):0;
          for(let y=top;y<=bottom;y++) for(let x=left;x<=right;x++) {
            const dx=x+0.5-ax,dy=y+0.5-ay;
            const l=(dx*(cy-ay)-dy*(cx-ax))/area,m=(dy*(bx-ax)-dx*(by-ay))/area,k=1-l-m;
            if(k<0 || l<0 || m<0) continue;
            if(edge && k>edge*(Math.abs(bx-cx)+Math.abs(by-cy)) && l>edge*(Math.abs(ax-cx)+Math.abs(ay-cy)) &&
              m>edge*(Math.abs(ax-bx)+Math.abs(ay-by))) continue;
            const z=k*da+l*db+m*dc,j=y*w+x;
            if(z<=depth[j]) continue;
            if(axis>=0 && k*p[a+axis]*(1+q*da)+l*p[b+axis]*(1+q*db)+m*p[c+axis]*(1+q*dc)>cam.plane[axis]*(1+q*z)) continue;
            depth[j]=z;
            rgba[j*4]=184*shade; rgba[j*4+1]=201*shade; rgba[j*4+2]=215*shade; rgba[j*4+3]=255;
          }
        }
      }
      this.ctx.putImageData(pixels,0,0);
      const hits=new Uint8Array(points.length*4);
      points.forEach((p,i)=>{
        const z=p.depth+0.035;
        hits[i*4]=z/(1-q*z)>=depth[Math.floor(p.sy)*w+Math.floor(p.sx)]?255:0;
      });
      return hits;
    }
  }

  class MeshRenderer {
    draw(v,points) {
      const cam=camera(v);
      const key=JSON.stringify([cam,v.canvas.width,v.canvas.height,v.wireframe,v.mesh.parts.map(p=>p.visible),
        points.map(p=>p.id)]);
      if(key!==this.key || this.mesh!==v.mesh || this.points!==v.points || this.driver?.gl?.isContextLost()) {
        try {
          if(!this.driver) this.driver=new GLMesh();
          this.hits=this.driver.draw(v,cam,points);
        } catch(err) {
          console.warn('已切换为软件渲染',err);
          this.driver=new SoftwareMesh();
          this.hits=this.driver.draw(v,cam,points);
        }
        this.key=key; this.mesh=v.mesh; this.points=v.points;
        v.canvas.dataset.renderer=this.driver.gl?'webgl2':'software';
      }
      v.ctx.save();
      v.ctx.globalAlpha=v.xray?0.32:1;
      v.ctx.drawImage(this.driver.canvas,0,0,v.width,v.height);
      v.ctx.restore();
      return this.hits;
    }
  }
  global.MeshRenderer=MeshRenderer;
})(window);

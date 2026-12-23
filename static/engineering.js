// Nominal frame to GLB frame. Inputs use millimetres and right-handed degrees.
(function(global) {
  'use strict';
  const axes={X:[1,0,0],Y:[0,1,0],Z:[0,0,1]};
  const format=values=>values.map(v=>Number(v.toFixed(5))).join(', ');
  const normal=p=>p.normal_explicit?[p.vec_i,p.vec_j,p.vec_k]:axes[String(p.axis).toUpperCase()];
  const label=p=>p.normal_explicit?format(normal(p)):normal(p)?p.axis+' 轴':'未指定';
  function rotate(values,degrees) {
    const result=values.slice();
    degrees.forEach((deg,i)=>{
      const a=(i+1)%3,b=(i+2)%3,angle=deg*Math.PI/180;
      const c=Math.cos(angle),s=Math.sin(angle);
      [result[a],result[b]]=[c*result[a]-s*result[b],s*result[a]+c*result[b]];
    });
    return result;
  }

  function fields(id,keys,values=[],title='',required=false) {
    return `<div class="eng-fields">${Array.from(keys,(key,i)=>`
      <div class="form-group"><label for="${id}${key}">${title} ${key}</label>
        <input id="${id}${key}" type="number" step="any" ${required?'required':''} value="${values[i]??''}"/>
      </div>`).join('')}</div>`;
  }
  function create({byId,api,esc,toast,refresh}) {
    const inputs=(id,keys)=>Array.from(keys,key=>byId(id+key));
    function read(id,keys,optional=false) {
      const els=inputs(id,keys);
      if(els.some(el=>el.validity.badInput)) throw Error('请输入有效数字');
      if(optional && els.every(el=>el.value==='')) return null;
      const values=els.map(el=>el.valueAsNumber);
      if(!values.every(Number.isFinite)) throw Error(`请完整填写 ${keys} 三个分量`);
      return values;
    }
    function normalPayload() {
      const v=read('eng','IJK',true);
      if(v && !Math.hypot(v[0],v[1],v[2])) throw Error('法向 IJK 不能为零向量');
      return {vec_i:v?.[0]??null,vec_j:v?.[1]??null,vec_k:v?.[2]??null};
    }
    function editor(title,body,resetLabel,reset,preview,save) {
      byId('modalTitle').textContent=title;
      byId('modalBody').innerHTML=`<form id="engineeringForm">${body}
        <output id="engPreview" aria-live="polite"></output>
        <div class="eng-actions"><button class="btn" type="button" id="engReset">${resetLabel}</button>
        <button class="btn btn-primary" id="engSave">保存</button></div></form>`;
      const form=byId('engineeringForm'),out=byId('engPreview'),button=byId('engSave');
      let busy=false;
      function update() {
        if(busy || !form.isConnected) return;
        try {
          out.textContent=preview();
          out.classList.remove('invalid');
          button.disabled=false;
        } catch(e) {
          out.textContent=e.message;
          out.classList.add('invalid');
          button.disabled=true;
        }
      }
      form.oninput=update;
      byId('engReset').onclick=()=>{reset();update();};
      form.onsubmit=async event=>{
        event.preventDefault();
        if(button.disabled) return;
        busy=true;
        button.disabled=true;
        try {
          const message=await save();
          if(form.isConnected) byId('modalDrawer').classList.remove('open');
          toast(message,'ok');
          await refresh();
        } catch(e) {
          out.textContent=e.message;
          out.classList.add('invalid');
          button.disabled=false;
        } finally { busy=false; }
      };
      update();
      byId('modalBody').scrollTop=0;
      byId('modalDrawer').classList.add('open');
    }
    function editNormal(p) {
      const fallback=axes[String(p.axis).toUpperCase()];
      editor('法向 IJK · '+p.point_code,`<p>按测量坐标系填写法向，系统自动归一化。正偏差沿法向，负偏差反向。</p>
        ${fields('eng','IJK',p.normal_explicit?normal(p):[])}
        <p>三项全空时，${fallback?'沿 '+esc(p.axis)+' 轴显示':'该轴向没有默认方向，不显示箭头'}。</p>`,
        '清空法向',()=>inputs('eng','IJK').forEach(el=>el.value=''),()=>{
          normalPayload();
          const v=read('eng','IJK',true);
          if(!v) return fallback?'轴向回退  '+format(fallback):'未指定法向';
          const max=Math.max.apply(null,v.map(Math.abs)),scaled=v.map(n=>n/max);
          const length=Math.hypot(scaled[0],scaled[1],scaled[2]);
          return '单位法向  '+format(scaled.map(n=>n/length));
        },async()=>{
          const res=await api('/api/v1/points/'+encodeURIComponent(p.id),{method:'PUT',body:normalPayload()});
          return res.normalized?'法向已归一化并保存':'法向设置已保存';
        });
    }
    function editAlignment(object,model,points) {
      const params=model.alignment;
      const options=points.map((p,i)=>`<option value="${i}">${esc(p.point_code)}</option>`).join('');
      function readTransform() {
        const translation_mm=read('move','XYZ'),rotation_deg=read('turn','XYZ');
        if(rotation_deg.some(v=>Math.abs(v)>360)) throw Error('旋转角范围为 ±360°');
        if(translation_mm.some(v=>Math.abs(v)>1e7)) throw Error('平移范围为 ±10 000 000 mm');
        return {translation_mm,rotation_deg};
      }
      editor('坐标转换 · '+model.version,`<p>测量坐标系 → GLB 数模坐标系<br>绕原点按固定轴 X → Y → Z 依次右手旋转，再平移。法向只旋转。</p>
        ${fields('turn','XYZ',params.rotation_deg,'旋转 (°)',true)}
        ${fields('move','XYZ',params.translation_mm,'平移 (mm)',true)}
        ${points.length?`<div class="form-group"><label for="engPoint">核对测点</label><select id="engPoint">${options}</select></div>`:''}
        <p>仅作用于本版本的三维显示。原始测量值、公差和 SPC 均保持不变。</p>`,
        '恢复零变换',()=>['move','turn'].forEach(id=>inputs(id,'XYZ').forEach(el=>el.value='0')),()=>{
          const t=readTransform();
          if(!points.length) return '当前没有测点，仍可保存本版本设置';
          const p=points[Number(byId('engPoint').value)],xyz=[p.nom_x,p.nom_y,p.nom_z];
          const dest=rotate(xyz,t.rotation_deg).map((v,i)=>v+t.translation_mm[i]);
          const dir=normal(p);
          return '测量 XYZ (mm)  '+format(xyz)+'\n数模 XYZ (mm)  '+format(dest)+
            '\n数模 IJK       '+(dir?format(rotate(dir,t.rotation_deg)):'未指定');
        },async()=>{
          await api(`/api/v1/objects/${encodeURIComponent(object.id)}/models/${encodeURIComponent(model.id)}/alignment`,
            {method:'PUT',body:readTransform()});
          return model.is_active?'坐标转换已保存，返回三维视图即可查看':'已保存，切换该数模版本后生效';
        });
    }
    return {editNormal,editAlignment,normalPayload,read};
  }
  global.Engineering={create,fields,label,rotate};
})(globalThis);

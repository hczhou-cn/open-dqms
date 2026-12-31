/* Viewport-only carpet cells. The data model keeps every row for CSV and transpose. */
(function (global) {
  'use strict';
  class CarpetGrid {
    constructor(host, events) {
      this.host = host;
      this.events = events;
      this.collapsed = new Set();
      this.queue = () => {
        if (this.frame) return;
        this.frame = requestAnimationFrame(() => { this.frame = 0; this.paint(); });
      };
      host.addEventListener('scroll', this.queue, {passive:true});
      this.observer = new ResizeObserver(this.queue);
      this.observer.observe(host);
      host.addEventListener('click', e => {
        const cell = e.target.closest('[data-action]');
        if (!cell || !this.data) return;
        const row = this.visible[cell.dataset.point];
        if (cell.dataset.action==='area') {
          if(this.collapsed.has(row.area)) this.collapsed.delete(row.area);
          else this.collapsed.add(row.area);
          this.regroup();
          return;
        }
        const vin = this.data.vins[cell.dataset.vin]?.vin;
        this.events[cell.dataset.action](this.objectId, row, vin);
      });
    }

    reset(message) {
      this.data = null;
      this.host.textContent = message;
      this.host.scrollTo(0,0);
    }

    show(objectId, data, transpose, showValues) {
      if (this.data !== data || transpose !== this.transpose) this.host.scrollTo(0,0);
      if(this.objectId!==objectId) this.collapsed.clear();
      this.data = data;
      this.transpose = transpose;
      this.showValues = showValues;
      this.objectId = objectId;
      this.regroup();
    }

    collapseAll(fold) {
      if(!this.data) return;
      this.collapsed=new Set(fold?this.data.areas:[]);
      this.host.scrollTo(0,0);
      this.regroup();
    }

    regroup() {
      const groups=new Map();
      for(const row of this.data.rows) {
        if(!groups.has(row.area)) groups.set(row.area,[]);
        groups.get(row.area).push(row);
      }
      this.visible=[];
      for(const [area,rows] of groups) {
        const folded=this.collapsed.has(area);
        const runs=rows.filter(r=>r.runs?.length).length;
        this.visible.push({group:true,area,folded,count:rows.length,runs});
        if(!folded) for(const row of rows) this.visible.push(row);
      }
      this.last='';
      this.paint();
    }

    paint() {
      if (!this.data || !this.host.clientWidth) return;
      const rows=this.visible;
      const {vins, palette, vin_pass_rates: rates} = this.data;
      const flip = this.transpose;
      const rowCount = flip ? vins.length : rows.length;
      const colCount = flip ? rows.length : vins.length;
      const height = 27, width = flip ? 152 : 72, frozen = flip ? 220 : 260;
      const r0 = Math.max(0, Math.floor(this.host.scrollTop / height) - 6);
      const r1 = Math.min(rowCount,r0 + Math.ceil(this.host.clientHeight / height) + 12);
      const c0 = Math.max(0, Math.floor((this.host.scrollLeft - frozen - 132) / width) - 2);
      const c1 = Math.min(colCount, Math.ceil((this.host.scrollLeft + this.host.clientWidth) / width) + 3);
      const key = [r0,r1,c0,c1].join('/');
      if (this.last === key) return;
      this.last = key;
      const table = document.createElement('table');
      table.className = 'carpet-table windowed';
      table.style.width = (frozen + (flip ? 0 : 132) + width * colCount) + 'px';
      table.setAttribute('aria-rowcount',rowCount+1);
      table.setAttribute('aria-colcount',colCount+(flip ? 1 : 3));
      const widths = [frozen];
      if (!flip) widths.push(66,66);
      if (c0) widths.push(c0 * width);
      for (let i=c0;i<c1;i++) widths.push(width);
      if (colCount>c1) widths.push((colCount-c1)*width);
      const group = table.appendChild(document.createElement('colgroup'));
      for (const w of widths) group.appendChild(document.createElement('col')).style.width = w+'px';
      function cell(tr,label,action,point,vin) {
        const el = tr.appendChild(document.createElement(tr.parentNode.tagName === 'THEAD' ? 'th':'td'));
        el.textContent = label;
        if (action) {
          el.dataset.action = action;
          if (point != null) el.dataset.point = point;
          if (vin != null) el.dataset.vin = vin;
        }
        return el;
      }
      function columns(tr, add) {
        if (c0) cell(tr,'');
        for (let col=c0;col<c1;col++) add(col);
        if (c1<colCount) cell(tr,'');
      }
      function areaButton(tr,row,i) {
        const el=cell(tr,'');
        el.className='carpet-group'+(flip?'':' sticky-col');
        const button=el.appendChild(document.createElement('button'));
        button.type='button';
        button.dataset.action='area';
        button.dataset.point=i;
        button.setAttribute('aria-expanded',String(!row.folded));
        button.textContent=(row.folded?'▸ ':'▾ ')+row.area+' ('+row.count+')'+(row.runs?'  ·  连超 '+row.runs:'');
        button.title=button.textContent;
      }
      function pointLabel(tr,row,i) {
        const el=cell(tr,row.code+' · '+row.kpc_level,'point',i);
        el.title=row.code+' · '+row.area+' · '+row.kpc_level+' · 3D 定位';
        if(!flip) el.className='sticky-col';
        if(row.runs?.length) {
          el.classList.add('has-run');
          el.title+=' ｜ 连续超差（阈值 '+row.run_length+' 台） '+row.runs.map(([a,b])=>vins[a].vin+' 至 '+vins[b].vin+' ('+(b-a+1)+' 台)').join('、');
        }
      }
      const head = table.createTHead().insertRow();
      cell(head,flip ? 'VIN 序列':'测点 / 功能尺寸').className='sticky-col';
      if (!flip) { cell(head,'Cpk'); cell(head,'合格率'); }
      columns(head,j=>{
        if (flip) {
          if(rows[j].group) areaButton(head,rows[j],j);
          else pointLabel(head,rows[j],j);
        }
        else {
          const v=vins[j];
          const evs=(this.data.process_events||[]).filter(e=>e.sample_index===j || e.vin===v.vin);
          const th=cell(head,v.vin.slice(-5)+' '+v.shift,'vin',null,j);
          if (evs.length) {
            const tag=document.createElement('span');
            tag.className='carpet-evt-tag';
            tag.textContent=evs[0].short_label||'EVT';
            th.appendChild(tag);
            th.title=v.vin+' · '+v.mtime+' ｜ 工艺事件: '+evs.map(e=>`[${e.short_label}] ${e.title} (${e.event_time})`).join('；');
          } else {
            th.title=v.vin+' · '+v.mtime+' · 3D 回放';
          }
        }
      });
      const body = table.createTBody();
      function spacer(count) {
        if (!count) return;
        const gap = cell(body.insertRow(),'');
        gap.colSpan=widths.length;
        gap.className='grid-gap';
        gap.style.height=(height*count)+'px';
      }
      spacer(r0);
      for(let i=r0;i<r1;i++) {
        const tr=body.insertRow();
        tr.setAttribute('aria-rowindex',i+2);
        if (flip) cell(tr,vins[i].vin+' '+vins[i].shift,'vin',null,i).className='sticky-col';
        else {
          const p=rows[i];
          if(p.group) {
            areaButton(tr,p,i);
            const fill=cell(tr,'');
            fill.className='carpet-group';
            fill.colSpan=widths.length-1;
            continue;
          }
          const style=global.VDQS_CHARTS.cpkCellColor(p.cpk);
          pointLabel(tr,p,i);
          const cp=cell(tr,p.cpk == null ? 'N/A':p.cpk.toFixed(2));
          cp.style.backgroundColor=style.bg;
          cp.style.color=style.fg;
          cell(tr,p.pass_rate == null ? '—':p.pass_rate.toFixed(0)+'%');
        }
        columns(tr,j=>{
          const [pi,vi]=flip?[j,i]:[i,j];
          const row=rows[pi];
          if(row.group) { cell(tr,'').className='carpet-group'; return; }
          const value=row.cells[vi];
          if (!value) { cell(tr,'—').title='未测'; return; }
          const [val,paint,outlier]=value;
          const [bg,fg,label]=palette[paint];
          const el=cell(tr,this.showValues ? (val>=0?'+':'')+val.toFixed(2):'', 'six',pi,vi);
          el.className=outlier?'carpet-cell outlier':'carpet-cell';
          el.style.backgroundColor=bg;
          el.style.color=fg;
          el.title=row.code+' · '+vins[vi].vin+' · '+val+' mm · '+(outlier?'飞点':label);
          const source=this.data.sources?.[value[3]];
          if(source) el.title+=' ｜ '+source[0]+' · '+(source[1]===1?'首测':'复测版本 '+source[1]);
          if(outlier && value[4]) el.title+=' ｜ '+value[4];
          const run=row.runs?.find(([start,end])=>vi>=start && vi<=end);
          if(run) {
            const [a,b]=run;
            el.classList.add('run-cell',flip?'run-vertical':'run-horizontal');
            if(vi===a) el.classList.add('run-start');
            if(vi===b) el.classList.add('run-end');
            el.title+=' ｜ 连续超差（阈值 '+row.run_length+' 台） '+(b-a+1)+' 台 ｜ '+vins[a].vin+' 至 '+vins[b].vin;
          }
        });
      }
      spacer(rowCount-r1);
      if (!flip) {
        const foot=table.createTFoot().insertRow();
        cell(foot,'单车合格率').className='sticky-col';
        cell(foot,'汇总').colSpan=2;
        columns(foot,j=>{
          const pct=rates[vins[j].vin];
          const el=cell(foot,pct==null?'未测':pct.toFixed(0)+'%');
          el.style.backgroundColor=pct==null?'#f1f5f9':pct<85?'#fecaca':pct<95?'#fef08a':'#dcfce7';
        });
      }
      this.host.replaceChildren(table);
    }
  }
  global.VDQSCarpet = CarpetGrid;
})(window);

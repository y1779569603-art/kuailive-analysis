import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { Workbook, SpreadsheetFile } from '@oai/artifact-tool';

const root=process.argv[2] || path.dirname(fileURLToPath(import.meta.url));
const out=path.join(root,'outputs');
const data=JSON.parse(await fs.readFile(path.join(out,'analysis_data.json'),'utf8'));
const wb=Workbook.create();
const labels={...data.labels,user_id:'用户ID',age:'年龄段',device_price:'设备价格区间',watch_seconds:'累计观看秒数',gifts:'送礼事件数',interactions:'点赞评论事件数',clicks:'进房点击数'};
const layouts=[
 ['01_全局与垂类漏斗','全局与主播垂类漏斗',[
  ['global','事件级全局指标'],['funnel','同日共现四步去重漏斗'],['funnel_coverage','漏斗覆盖检查'],['vertical','主播垂类表现']]],
 ['02_分时段趋势','北京时间分时段表现',[
  ['hourly','05-06至05-24分小时表现'],['weekpart','工作日与周末'],['hour_weekpart','星期类型与小时']]],
 ['03_用户分层与留存','观众价值分层与留存',[
  ['segments','全窗口用户分层'],['retention','首次出现后的精确N日留存'],['profiles','年龄与设备价格画像'],['cohort_retention','首次出现日期留存明细']]],
 ['04_日趋势与异动归因','每日趋势与异动贡献',[
  ['daily','21天大盘日趋势'],['anomalies','完整内区间全部环比排序'],['attribution','最大下跌日的精确贡献拆分'],['new_old_daily','观察期新老客日趋势']]],
 ['05_用户明细','观众行为与画像明细',[
  ['user_detail','按用户汇总，可创建数据透视表']]]
];
const explanations=[
 ['北京时间2025-05-05至05-25；曝光=click+negative；事件行不去重。',
  '互动率=(like+comment)/click；送礼率=gift/click，均为事件强度。',
  '去重漏斗按用户×直播间×日期逐级取交集，非严格会话时序。'],
 ['按事件自身发生小时归属；仅比较05-06至05-24完整内区间。',
  '工作日=周一至周五，不处理节假日调休。',
  '人均累计观看秒=观看秒数之和/去重点击用户数。'],
 ['全部23,772人有送礼；另两层0人，画像与留存不适用。',
  'N日留存按首次正向行为日+N当天回访；目标日须≤05-24。',
  '无关注事件；分层为全窗口回溯描述，不代表平台普通用户。'],
 ['首尾边界日保留；最大下跌检测只用05-06至05-24的连续两日。',
  '贡献单位为百分点；同一维度可加总，不同维度不可重复相加。',
  '分组贡献=组行为数/当日总点击−前日组行为数/前日总点击。',
  '结构效应与组内效应为描述性拆分；新老客指观察期首次行为。',
  '礼物价值为分值，不折算人民币。'],
 ['按2025-05-05至05-25正向事件汇总；时间统一为北京时间。',
  '累计观看为事件时长相加，可能重叠；用户ID按文本保存。']
];
let tableId=0;
const checks=[];
function col(n){let s='';for(n++;n;n=Math.floor((n-1)/26))s=String.fromCharCode(65+(n-1)%26)+s;return s;}
for(let si=0;si<layouts.length;si++){
 const [name,title,sections]=layouts[si];
 const sh=wb.worksheets.add(name); sh.showGridLines=false;
 let row=5; let last=2; let firstHeader=0; const expected=[];
 sh.getRange('B2').values=[[title]]; sh.getRange('B3').values=[[name]];
 for(const text of explanations[si]){sh.getRange(`B${row++}`).values=[[text]];}
 row+=1;
 for(const [key,caption] of sections){
   const rows=data.tables[key]; const keys=Object.keys(rows[0]);
   const start=row+2, first=start+1, end=start+Math.max(1,rows.length), endCol=col(keys.length);
   if(!firstHeader)firstHeader=start;
   last=Math.max(last,keys.length);
   sh.getRange(`A${row}`).values=[['x']];
   sh.getRange(`B${row}`).values=[[caption]];
   sh.getRange(`B${row}:${endCol}${row}`).format.fill='#E8EFF3';
   sh.getRange(`B${row}:${endCol}${row}`).format.font={bold:true,color:'#233B50'};
   const matrix=[keys.map(k=>labels[k]||k),...rows.map(rec=>keys.map(k=>{
     const v=rec[k]; if(v===null)return /rate|share|seconds/.test(k)?'n.a.':null;
     if(k==='user_id')return String(v);
     if(k==='dt'||k==='first_dt'||k==='previous_dt')return new Date(v);
     if(typeof v==='boolean')return v?'是':'否';
     return v;
   }))];
   sh.getRange(`B${start}:${endCol}${end}`).values=matrix;
   const table=sh.tables.add(`B${start}:${endCol}${end}`,true,`ReportTable${++tableId}`);
   table.showFilterButton=true;
   sh.getRange(`B${start}:${endCol}${start}`).format={fill:'#F2F2F2',font:{bold:true,color:'#233B50'},horizontalAlignment:'center',verticalAlignment:'center',wrapText:true,rowHeight:30};
   sh.getRange(`B${first}:${endCol}${end}`).format.rowHeight=14;
   for(let j=0;j<keys.length;j++){
     const k=keys[j],letter=col(j+1),r=sh.getRange(`${letter}${first}:${letter}${end}`);
     const values=rows.map(x=>x[k]);
     const isDate=['dt','first_dt','previous_dt'].includes(k);
     const isNumber=values.some(v=>typeof v==='number');
     if(isDate){r.setNumberFormat('yyyy-mm-dd');}
     else if(isNumber){
       r.format.horizontalAlignment='right';
       if(/rate|share|relative_change/.test(k))r.setNumberFormat('0.00%');
       else if(/_pp$/.test(k))r.setNumberFormat('0.000000');
       else if(/seconds|avg|watch_seconds/.test(k))r.setNumberFormat('#,##0.00');
       else r.setNumberFormat('#,##0');
     }else{r.format.horizontalAlignment='left';}
     // Keep ratio cells live while the count inputs remain exact SQL outputs.
     const ratio={entry_rate:['clicks','exposures'],interaction_rate:['interactions','clicks'],gift_rate:['gifts','clicks'],
       avg_watch_seconds:['watch_seconds','clicks'],watch_per_viewer_seconds:['watch_seconds','viewers'],
       gift_score_avg:['gift_score_sum','gifts'],retention_rate:['retained_users','eligible_users']}[k];
     if(ratio&&ratio.every(x=>keys.includes(x))){
       const a=col(keys.indexOf(ratio[0])+1),b=col(keys.indexOf(ratio[1])+1);
       r.formulas=rows.map((_,i)=>[`=IFERROR(${a}${first+i}/${b}${first+i},"n.a.")`]);
     }else if(k==='user_share'){
       const a=col(keys.indexOf('users')+1);
       r.formulas=rows.map((_,i)=>[`=IFERROR(${a}${first+i}/SUM(${a}$${first}:${a}$${end}),"n.a.")`]);
     }else if(k==='step_rate'){
       const a=col(keys.indexOf('units')+1);
       sh.getRange(`${letter}${first}`).values=[['n.a.']];
       if(rows.length>1)sh.getRange(`${letter}${first+1}:${letter}${end}`).formulas=rows.slice(1).map((_,i)=>[`=IFERROR(${a}${first+1+i}/${a}${first+i},"n.a.")`]);
     }
     if(isNumber&&keys[j]!=='user_id')expected.push({key,column:letter,start:first,end,values});
   }
   if(si===0&&key==='global')checks.push({sheet:name,cell:`${col(keys.indexOf('exposures')+1)}${first}`,expected:rows[0].exposures});
   if(si===0&&key==='global')checks.push({sheet:name,cell:`${col(keys.indexOf('entry_rate')+1)}${first}`,expected:rows[0].entry_rate});
   row=end+3;
 }
 const active=sh.getRange(`B2:${col(last)}${row}`);
 active.format.font={name:'Helvetica Neue',size:10}; active.format.verticalAlignment='center';
 sh.getRange('B2').format.font={name:'Helvetica Neue',size:14,bold:true,color:'#233B50'};
 sh.getRange(`B2:${col(last)}2`).format.borders={bottom:{style:'thin',color:'#D2DEE5'}};
 sh.getRange(`A1:A${row}`).format={columnWidth:2.83203125,font:{name:'Helvetica Neue',size:10,color:'#D2DEE5'}};
 // Widths use the actual Chinese headers and rendered numeric/date lengths.
 for(let j=1;j<=last;j++){
   const letter=col(j);
   let maxChars=12;
   for(const [key] of sections){const rs=data.tables[key],ks=Object.keys(rs[0]); if(j>ks.length)continue;
     const k=ks[j-1]; const head=labels[k]||k;
     maxChars=Math.max(maxChars,[...head].reduce((a,c)=>a+(c.charCodeAt(0)>255?2:1),0));
     if(/tag|tier|group_name|dimension|stage|profile|metric|scope/.test(k)){
       for(const r of rs)maxChars=Math.max(maxChars,String(r[k]??'').length*1.5);
     }
   }
   sh.getRange(`${letter}1:${letter}${row}`).format.columnWidth=Math.min(31,Math.max(16,maxChars+2));
 }
 sh.freezePanes.freezeRows(firstHeader); sh.freezePanes.freezeColumns(2);
 for(let textRow=5;textRow<5+explanations[si].length;textRow++)sh.getRange(`B${textRow}`).format.font.italic=true;
 await fs.writeFile(path.join(out,`excel_ranges_${si+1}.json`),JSON.stringify({sheet:name,expected}));
 console.log('Built',name,row);
}
wb.recalculate();
console.log((await wb.inspect({kind:'region',sheetId:layouts[0][0],range:'B10:P13',maxChars:1800,tableMaxRows:4,tableMaxCols:15})).ndjson);
console.log((await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!',options:{useRegex:true,maxResults:10},maxChars:1000})).ndjson);
await (await SpreadsheetFile.exportXlsx(wb)).save(path.join(out,'kuailive_business_report.xlsx'));
await fs.writeFile(path.join(out,'excel_checks.json'),JSON.stringify(checks));
// Apply the bundled export defaults, including Excel calculation settings.
const skillRoot=path.join(process.env.USERPROFILE,'.codex/plugins/cache/openai-primary-runtime/spreadsheets');
let formatter;
for(const version of (await fs.readdir(skillRoot)).sort().reverse()){
 const candidate=path.join(skillRoot,version,'skills/spreadsheets/container_tools/set_default_font.py');
 try{await fs.access(candidate); formatter=candidate; break;}catch{}
}
if(!formatter)throw new Error('Bundled spreadsheet formatter unavailable');
const python=path.resolve(path.dirname(process.execPath),'../../python/python.exe');
const formatArgs=[path.join(root,'format_report.py'),formatter,path.join(out,'kuailive_business_report.xlsx'),'--middle'];
for(const [name] of layouts)formatArgs.push(name.startsWith('05_')?'--print-input':'--print-output',name);
const formatted=spawnSync(python,formatArgs,{encoding:'utf8'});
if(formatted.status!==0)throw new Error(formatted.stderr||formatted.stdout);
console.log(formatted.stdout);
for(let si=0;si<layouts.length;si++){
 const preview=await wb.render({sheetName:layouts[si][0],range:si===0?'B2:H20':si===3?'B2:H19':'B2:H20',scale:1.5,format:'png'});
 await fs.writeFile(path.join(out,`excel_preview_${si+1}.png`),new Uint8Array(await preview.arrayBuffer()));
}
console.log('Exported',path.join(out,'kuailive_business_report.xlsx'));

(function(){
// Mobile chart label sizes. The mobile pages already draw chart labels at their true size on screen (glSv),
// so this only sets how big each kind of label is, so the labels in a chart sit in balance with each other.
var w=window,d=document;
function cls(t){return ' '+(t.getAttribute('class')||'')+' '}
function size(t,o,ti){
  var c=cls(t),bl=c.indexOf(' bl ')>=0||c.indexOf(' an ')>=0,wt=+getComputedStyle(t).fontWeight||400;
  if(/^Share Price/.test(ti))return bl?15:14;                       // prices; dates and volumes the same size
  if(/^YTD Share Price/.test(ti))return bl?14.5:13;               // high and low labels; axes
  if(/^PAST DUE BY FACILITY/i.test(ti)){
    if(bl)return 15;                                                 // amounts over the bars
    return o>=15?13.5:o>=13.5?12.5:13;                               // facility names; second line; axis
  }
  if(/^Net Production/.test(ti)){
    if(bl)return o<14?13.5:14.5;                                     // 100% Production values; bar totals
    return o<12?12.5:13.5;                                           // Plan label; dates
  }
  if(/^(Exchange Rate|Brent)/.test(ti))return bl?14.5:13;          // high and low labels; axes
  if(/Wells/.test(ti)){
    if(bl&&o>=17)return 16;                                          // well names
    return bl?14.5:13;                                               // volumes; work type
  }
  if(/^Inflows/.test(ti)){
    if(o<10)return o;                                                // label already fitted inside a small bar
    if(o>=15&&wt<700)return 13;                                    // y axis
    return Math.min(o+.5,14.5);
  }
  return 0;                                                          // other charts: leave as drawn
}
function fix(g){
  var cd=g.closest('.cd'),h=cd&&(cd.querySelector('h2')||cd.firstElementChild),ti=h&&h!==g&&!h.contains(g)?h.textContent.replace(/^\s*\d+\s*·\s*/,'').trim():'';
  if(!ti)return;
  [].forEach.call(g.querySelectorAll('text'),function(t){
    var o=t.getAttribute('data-mf0');
    if(o===null){o=parseFloat(getComputedStyle(t).fontSize)||13;t.setAttribute('data-mf0',o)}
    var px=size(t,+o,ti);
    if(!px||t.getAttribute('data-mfs')===String(px))return;
    t.style.setProperty('font-size',px+'px','important');t.setAttribute('data-mfs',px);
  });
}
function run(){var r=d.querySelectorAll('.gm.gmm'),m=r[r.length-1];if(!m)return;var s=m.querySelectorAll('svg[viewBox]');for(var i=0;i<s.length;i++)fix(s[i])}
w.__gmMfRun=run;
if(!w.__gmMfL){w.__gmMfL=1;var q=0,go=function(){if(q)return;q=1;requestAnimationFrame(function(){q=0;run()})};
  new MutationObserver(function(ms){for(var i=0;i<ms.length;i++){if(ms[i].type==='childList'&&!(ms[i].target.closest&&ms[i].target.closest('svg')))return go()}}).observe(d.documentElement,{childList:true,subtree:true})}
run()})();

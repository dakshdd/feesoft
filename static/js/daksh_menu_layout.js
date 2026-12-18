(() => {
  "use strict";
  const sidebar = document.querySelector(".sidebar");
  const controls = document.getElementById("daksh-layout-controls");
  const menu = sidebar && Array.from(sidebar.children).find(el => el.tagName === "UL");
  if (!sidebar || !controls || !menu) return;
  const buttons = Array.from(controls.querySelectorAll("button[data-layout]"));
  const frame = document.querySelector('iframe[name="contentFrame"]');
  const key = "daksh.erp.menu.v1:" + (controls.dataset.account || "default");
  let mode = "side", opened = null;
  const groups = new Map();
  Array.from(menu.children).forEach(li => {
    const toggle = Array.from(li.children).find(e => e.matches('a[data-bs-toggle="collapse"]'));
    const panel = Array.from(li.children).find(e => e.matches(".collapse[id]"));
    if (li.querySelector(":scope > img")) li.classList.add("daksh-layout-banner");
    if (!toggle || !panel || toggle.getAttribute("href") !== "#" + panel.id) return;
    groups.set(toggle, panel);
    if (!panel.querySelector("a[href]")) li.classList.add("daksh-empty-group");
    toggle.setAttribute("aria-controls", panel.id);
  });
  function updateHeight() {
    document.body.style.setProperty("--daksh-nav-height", Math.ceil(sidebar.getBoundingClientRect().height) + "px");
  }
  function place() {
    if (!opened) return;
    const {toggle,panel}=opened;
    const r=toggle.getBoundingClientRect(), gap=6, edge=8;
    const height=window.innerHeight, width=document.documentElement.clientWidth;
    // Keep the viewport-fixed popup clear of the desktop edge and horizontal scrolling.
    if (r.right<0 || r.left>width) { close(); return; }
    const pw=Math.min(300,width-2*edge);
    panel.style.left=Math.max(edge,Math.min(r.left,width-pw-edge))+"px";
    const below=height-r.bottom-gap-edge;
    const above=r.top-gap-edge;
    const useAbove=below<100 && above>below;
    panel.style.maxHeight=Math.max(44,useAbove?above:below)+"px";
    panel.style.top=useAbove?Math.max(edge,r.top-gap-panel.getBoundingClientRect().height)+"px":Math.max(edge,r.bottom+gap)+"px";
  }
  function close(focus=false) {
    if(!opened)return;
    const {toggle,panel}=opened;opened=null;
    panel.classList.remove("daksh-top-dropdown");
    toggle.classList.remove("daksh-open-toggle");
    toggle.setAttribute("aria-expanded","false");
    ["left","top","max-height"].forEach(p=>panel.style.removeProperty(p));
    if(focus)toggle.focus();
  }
  function show(toggle,panel) {
    if(opened && opened.toggle===toggle){close();return;}
    close();
    opened={toggle,panel};
    panel.classList.add("daksh-top-dropdown");
    toggle.classList.add("daksh-open-toggle");
    toggle.setAttribute("aria-expanded","true");
    place();
  }
  function setMode(next, save=true){
    if(next!=="side" && next!=="top")next="side";
    close();mode=next;
    document.body.classList.toggle("daksh-menu-top",mode==="top");
    buttons.forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.layout===mode)));
    groups.forEach((panel,toggle)=>toggle.setAttribute("aria-expanded",String(mode==="side" && panel.classList.contains("show"))));
    if(save){try{localStorage.setItem(key,mode);}catch(_){}}
    updateHeight();
  }
  buttons.forEach(b=>b.addEventListener("click",()=>setMode(b.dataset.layout)));
  // Top mode intercepts group triggers before Bootstrap's document delegate.
  // The original Bootstrap collapse state is left intact for sidebar mode.
  sidebar.addEventListener("click",e=>{
    if(mode!=="top")return;
    const a=e.target.closest("a");
    if(!a)return;
    if(groups.has(a)){
      e.preventDefault();e.stopPropagation();show(a,groups.get(a));return;
    }
    if(opened)close();
  },true);
  document.addEventListener("pointerdown",e=>{
    if(mode==="top" && opened && !opened.panel.contains(e.target) && !opened.toggle.contains(e.target))close();
  });
  sidebar.addEventListener("keydown",e=>{
    if(mode!=="top")return;
    const a=e.target.closest("a");
    if(groups.has(a) && (e.key===" " || e.key==="ArrowDown")){
      e.preventDefault();
      if(!opened || opened.toggle!==a)show(a,groups.get(a));
      if(e.key==="ArrowDown" && opened)opened.panel.querySelector("a[href]")?.focus();
    }
  });
  document.addEventListener("keydown",e=>{
    if(mode==="top" && opened && e.key==="Escape"){e.preventDefault();close(true);}
  });
  // Moving focus to another group or switching into the iframe also closes the popup.
  document.addEventListener("focusin",e=>{
    if(mode==="top" && opened && !opened.panel.contains(e.target) && opened.toggle!==e.target)close();
  });
  frame?.addEventListener("load",()=>{if(mode==="top")close();});
  menu.addEventListener("scroll",()=>{if(mode==="top")place();},{passive:true});
  window.addEventListener("resize",()=>{if(mode==="top"){updateHeight();place();}});
  window.addEventListener("scroll",()=>{if(mode==="top")place();},{passive:true});
  if("ResizeObserver" in window)new ResizeObserver(()=>{if(mode==="top"){updateHeight();place();}}).observe(sidebar);
  let stored="side";try{stored=localStorage.getItem(key)||"side";}catch(_){}
  controls.hidden=false;setMode(stored,false);
})();

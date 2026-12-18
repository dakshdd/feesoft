(() => {
  "use strict";
  const sidebar=document.querySelector(".sidebar");
  const layout=document.getElementById("daksh-layout-controls");
  const pin=document.getElementById("daksh-pin-controls");
  const edge=document.getElementById("daksh-menu-edge");
  const show=document.getElementById("daksh-menu-show");
  if(!sidebar||!layout||!pin||!edge||!show||layout.hidden)return;
  const pinBtn=pin.querySelector('[data-menu-pin="pin"]');
  const autoBtn=pin.querySelector('[data-menu-pin="auto"]');
  const hideBtn=pin.querySelector('[data-menu-pin="hide"]');
  if(!pinBtn||!autoBtn||!hideBtn)return;
  const body=document.body;
  const key="daksh.erp.menu.autohide.v1:"+(layout.dataset.account||"default");
  let mode=body.classList.contains("daksh-menu-top")?"top":"side";
  let prefs={side:"pin",top:"pin"};
  try{
    const p=JSON.parse(localStorage.getItem(key)||"{}");
    if(p&&typeof p==="object")for(const m of ["side","top"])if(p[m]==="auto")prefs[m]="auto";
  }catch(_){}
  let auto=false,visible=true,timer=null,keyboard=false;
  function cancel(){if(timer!==null){clearTimeout(timer);timer=null;}}
  function measure(){
    const r=sidebar.getBoundingClientRect();
    body.style.setProperty("--daksh-auto-height",Math.ceil(r.height)+"px");
    body.style.setProperty("--daksh-auto-width",Math.ceil(r.width)+"px");
  }
  function closeTopDropdown(){
    // Click the existing controller to let the original menu code clean up its popup.
    if(mode==="top")sidebar.querySelector(".daksh-open-toggle")?.click();
  }
  function render(){
    body.classList.toggle("daksh-auto-hide",auto);
    body.classList.toggle("daksh-auto-visible",auto&&visible);
    sidebar.inert=auto&&!visible;
    edge.hidden=!auto||visible;
    show.hidden=!auto||visible;
    show.setAttribute("aria-expanded",String(auto&&visible));
    pinBtn.setAttribute("aria-pressed",String(!auto));
    autoBtn.setAttribute("aria-pressed",String(auto));
    hideBtn.disabled=!auto;
    measure();
  }
  function reveal(focus=false){
    if(!auto)return;
    cancel();visible=true;render();
    if(focus)pinBtn.focus({preventScroll:true});
  }
  function hide(focus=false){
    cancel();
    if(!auto||!visible)return;
    closeTopDropdown();
    visible=false;render();
    if(focus)show.focus({preventScroll:true});
  }
  function later(ms=450){
    cancel();
    if(!auto||!visible)return;
    timer=setTimeout(()=>{
      timer=null;
      if(keyboard&&sidebar.contains(document.activeElement))return;
      hide();
    },ms);
  }
  function choose(selection,save=true,showNow=true){
    cancel();
    auto=selection==="auto";
    visible=!auto||showNow;
    if(save){
      prefs[mode]=auto?"auto":"pin";
      try{localStorage.setItem(key,JSON.stringify(prefs));}catch(_){}
    }
    if(!visible)closeTopDropdown();
    render();
  }
  pinBtn.addEventListener("click",()=>choose("pin"));
  autoBtn.addEventListener("click",()=>choose("auto"));
  hideBtn.addEventListener("click",()=>hide(true));
  show.addEventListener("click",e=>reveal(e.detail===0));
  function mouseReveal(e){if(e.pointerType==="mouse"||e.pointerType==="pen")reveal();}
  edge.addEventListener("pointerenter",mouseReveal);
  show.addEventListener("pointerenter",mouseReveal);
  sidebar.addEventListener("pointerenter",()=>cancel());
  sidebar.addEventListener("pointerleave",e=>{
    if(e.pointerType==="mouse"||e.pointerType==="pen")later();
  });
  // A focus inside the menu holds it open for keyboard users.
  document.addEventListener("keydown",e=>{
    if(e.key==="Tab"||e.key==="ArrowDown"||e.key==="ArrowUp")keyboard=true;
    if(e.key==="Escape"&&auto&&visible&&!sidebar.querySelector(".daksh-open-toggle"))hide(true);
  });
  document.addEventListener("pointerdown",e=>{
    keyboard=false;
    if(auto&&visible&&!sidebar.contains(e.target)&&!edge.contains(e.target)&&!show.contains(e.target))hide();
  });
  sidebar.addEventListener("focusin",()=>cancel());
  sidebar.addEventListener("focusout",e=>{
    if(!sidebar.contains(e.relatedTarget)&&keyboard)later();
  });
  sidebar.addEventListener("click",e=>{
    const a=e.target.closest('a[href]');
    if(auto&&a&&a.getAttribute("target")==="contentFrame"&&!a.hasAttribute("data-bs-toggle")){
      // Do not intercept navigation, and avoid reflowing the selected iframe.
      setTimeout(()=>hide(),80);
    }
  });
  // Pointer movement across the reveal strip can skip a native pointerleave
  // while the panel is animating. This catches that case without polling.
  document.addEventListener("pointermove",e=>{
    if(!auto||!visible||(e.pointerType!=="mouse"&&e.pointerType!=="pen"))return;
    if(sidebar.contains(e.target)){cancel();return;}
    if(timer===null)later();
  },{passive:true});
  layout.querySelectorAll("button[data-layout]").forEach(b=>b.addEventListener("click",()=>{
    // The earlier layout script has already switched the original sidebar.
    mode=body.classList.contains("daksh-menu-top")?"top":"side";
    choose(prefs[mode],false,true);
  }));
  window.addEventListener("resize",measure);
  if("ResizeObserver" in window)new ResizeObserver(measure).observe(sidebar);
  pin.hidden=false;
  choose(prefs[mode],false,false);
})();

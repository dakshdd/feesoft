"use strict";
(() => {
 const root=document.getElementById("askDaksh");if(!root)return;
 const panel=document.getElementById("dakshPanel"),open=document.getElementById("dakshOpen"),log=document.getElementById("dakshMessages"),input=document.getElementById("dakshQuery"),send=document.getElementById("dakshSend"),clear=document.getElementById("dakshClear");
 const mic=document.getElementById("dakshMic"),lang=document.getElementById("dakshListenLang"),autoRead=document.getElementById("dakshAutoRead"),stopVoice=document.getElementById("dakshStopVoice"),voiceStatus=document.getElementById("dakshVoiceStatus");
 const suggestions=[...root.querySelectorAll("[data-question]")];
 const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
 const synth=window.speechSynthesis;
 const canRecognize=Boolean(Recognition&&window.isSecureContext);
 const canSpeak=Boolean(synth&&window.SpeechSynthesisUtterance);
 let busy=false,recognition=null,listenTimer=null,voiceConsent=false,speech=null;
 function make(tag,cls,text){const el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el;}
 function scroll(){log.scrollTop=log.scrollHeight;}
 function status(text){voiceStatus.textContent=text||"";voiceStatus.hidden=!text;}
 function resetMic(){
   clearTimeout(listenTimer);listenTimer=null;recognition=null;
   mic.setAttribute("aria-pressed","false");mic.setAttribute("aria-label","Speak your question");mic.title="Speak your question";
   mic.disabled=busy||!canRecognize;lang.disabled=!canRecognize;send.disabled=busy;
 }
 function cancelListen(){
   const r=recognition;resetMic();
   if(r){r.onresult=null;r.onerror=null;r.onend=null;r.onstart=null;try{r.abort();}catch(e){}}
 }
 function stopAudio(){
   speech=null;if(canSpeak)synth.cancel();stopVoice.hidden=true;
 }
 function show(v){
   panel.hidden=!v;open.setAttribute("aria-expanded",String(v));
   if(v){input.focus();if(!canRecognize)status("Voice input unavailable in this browser. You can still type.");}
   else{cancelListen();stopAudio();status("");}
 }
 open.addEventListener("click",()=>show(panel.hidden));
 document.getElementById("dakshClose").addEventListener("click",()=>show(false));
 document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!panel.hidden){show(false);open.focus();}});
 window.addEventListener("pagehide",()=>{cancelListen();stopAudio();});
 document.addEventListener("visibilitychange",()=>{if(document.hidden){cancelListen();stopAudio();status("");}});
 function setBusy(v){busy=v;send.disabled=v||Boolean(recognition);clear.disabled=v;mic.disabled=v||!canRecognize;suggestions.forEach(b=>b.disabled=v);}
 clear.addEventListener("click",()=>{cancelListen();stopAudio();status("");log.replaceChildren(make("div","daksh-answer","Ask a question about your school."));input.focus();});
 function startListen(){
   if(busy||!canRecognize)return;
   if(recognition){cancelListen();status("Microphone stopped.");return;}
   if(!voiceConsent){
     if(!window.confirm("Voice input may be processed by your browser's speech service. Do not say student names, passwords or confidential details. Continue?"))return;
     voiceConsent=true;
   }
   stopAudio();
   let r;
   try{r=new Recognition();}catch(e){status("Voice input is unavailable. Please type your question.");return;}
   recognition=r;r.lang=lang.value;r.continuous=false;r.interimResults=false;r.maxAlternatives=1;
   let completed=false;
   mic.setAttribute("aria-pressed","true");mic.setAttribute("aria-label","Stop microphone");mic.title="Stop microphone";lang.disabled=true;send.disabled=true;
   status("Starting microphone…");
   r.onstart=()=>{if(recognition===r)status("Listening… Say one question. Tap the microphone again to cancel.");};
   r.onresult=e=>{
     if(recognition!==r)return;
     const pieces=[];
     for(let i=e.resultIndex||0;i<e.results.length;i++){if(e.results[i].isFinal)pieces.push(e.results[i][0].transcript);}
     const q=pieces.join(" ").trim();
     if(q){completed=true;input.value=q.slice(0,300);status("Check the detected question, then press Send.");}
   };
   r.onerror=e=>{
     if(recognition!==r)return;completed=true;
     const messages={"not-allowed":"Microphone permission denied. Allow it in browser settings, or type.","service-not-allowed":"Speech service unavailable. Type your question.","no-speech":"No speech detected. Try again.","audio-capture":"No microphone detected. Connect a microphone or type.","network":"Speech service connection failed. Type or retry.","language-not-supported":"Selected speech language is unavailable. Try English or type.","aborted":"Microphone stopped."};
     status(messages[e.error]||"Voice input failed. Type or try again.");
     resetMic();
   };
   r.onend=()=>{
     if(recognition!==r)return;
     resetMic();if(!completed)status("No question detected. Tap the microphone to try again.");else input.focus();
   };
   try{
     r.start();
     listenTimer=setTimeout(()=>{if(recognition===r){cancelListen();status("Microphone timed out. Try again.");}},25000);
   }catch(e){resetMic();status("Could not start microphone. Try again or type.");}
 }
 mic.disabled=!canRecognize;lang.disabled=!canRecognize;autoRead.disabled=!canSpeak;
 if(!canRecognize){mic.title="Voice input unavailable; type your question.";}
 mic.addEventListener("click",startListen);
 stopVoice.addEventListener("click",()=>{stopAudio();status("Audio stopped.");});
 autoRead.addEventListener("change",()=>{if(!autoRead.checked){stopAudio();status("");}});
 if(canSpeak)synth.getVoices();
 function speak(text){
   if(!canSpeak){status("Speech output is not available in this browser.");return;}
   // School report amounts must never be passed to a known remote voice.
   const localVoices=synth.getVoices().filter(v=>v.localService===true&&/^en(?:-|$)/i.test(v.lang||""));
   const voice=localVoices.find(v=>v.lang.toLowerCase()==="en-in")||localVoices.find(v=>v.default)||localVoices[0];
   if(!voice){status("No local English voice available. On Windows, add an English speech voice; text replies still work.");return;}
   cancelListen();stopAudio();
   const utterance=new window.SpeechSynthesisUtterance(text.replace(/₹/g,"rupees ").replace(/⚠/g,"Warning "));
   speech=utterance;utterance.voice=voice;utterance.lang=voice.lang;utterance.rate=0.95;
   stopVoice.hidden=false;status("");
   utterance.onend=()=>{if(speech===utterance){speech=null;stopVoice.hidden=true;}};
   utterance.onerror=e=>{if(speech===utterance){speech=null;stopVoice.hidden=true;status(e.error==="not-allowed"?"Press Read aloud to hear the answer.":"Audio could not play. Text reply remains available.");}};
   try{synth.speak(utterance);}catch(e){speech=null;stopVoice.hidden=true;status("Audio could not play. Text reply remains available.");}
 }
 function readButton(box,text){
   if(!canSpeak)return;
   const button=make("button","daksh-read","🔊 Read aloud");button.type="button";
   button.addEventListener("click",()=>speak(text));box.append(button);
 }
 async function ask(q){
   q=q.trim();if(!q||busy)return;
   cancelListen();stopAudio();status("");setBusy(true);
   log.append(make("div","daksh-question",q));
   const box=make("div","daksh-answer","Checking school data…");log.append(box);scroll();
   const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),30000);
   try{
     const response=await fetch(root.dataset.url,{method:"POST",credentials:"same-origin",cache:"no-store",signal:controller.signal,headers:{"Content-Type":"application/json","X-Ask-Daksh-CSRF":root.dataset.csrf},body:JSON.stringify({question:q,mode:"data"})});
     const data=await response.json();
     box.replaceChildren();
     if(data.ok&&data.report){
       const r=data.report;
       box.append(make("strong","",r.title),make("div","daksh-context",r.context));
       const lines=make("div","daksh-lines");for(const line of r.lines||[])lines.append(make("span",line.startsWith("⚠")?"warning":"",line));
       box.append(lines,make("div","daksh-source",r.source));
       const spoken=[r.title,r.context,...(r.lines||[]),r.source].filter(Boolean).join(". ");
       readButton(box,spoken);
       if(autoRead.checked&&!panel.hidden&&!document.hidden)speak(spoken);
     }else{box.textContent=data.answer||"Could not retrieve data. Please try again.";}
   }catch(e){box.textContent=e.name==="AbortError"?"Report took too long. Try a narrower question.":"Unable to connect. Reload the dashboard or sign in again.";}
   finally{clearTimeout(timer);setBusy(false);scroll();}
 }
 document.getElementById("dakshForm").addEventListener("submit",e=>{e.preventDefault();if(busy||recognition)return;const q=input.value;input.value="";ask(q);});
 suggestions.forEach(b=>b.addEventListener("click",()=>ask(b.dataset.question)));
})();

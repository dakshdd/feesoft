"use strict";
const root = document.querySelector("main");
const msg = document.getElementById("message");
const password = document.getElementById("password");
const buttons = Array.from(root.querySelectorAll("button")).filter(b=>!["capture","cancelCapture"].includes(b.id));
const base = location.pathname.replace(/\/(login|settings)\/?$/, "");
const decode = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(s.length / 4) * 4, "=")), c => c.charCodeAt(0));
const encode = b => b == null ? null : btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
function options(raw) {
  raw.challenge = decode(raw.challenge);
  if (raw.user) raw.user.id = decode(raw.user.id);
  for (const field of ["allowCredentials", "excludeCredentials"]) {
    if (raw[field]) raw[field] = raw[field].map(x => ({...x, id: decode(x.id)}));
  }
  return raw;
}
function serialize(c) {
  const r = c.response;
  const response = {clientDataJSON: encode(r.clientDataJSON)};
  for (const field of ["attestationObject", "authenticatorData", "signature", "userHandle"]) {
    if (field in r) response[field] = encode(r[field]);
  }
  if (r.getTransports) response.transports = r.getTransports();
  return {id:c.id, rawId:encode(c.rawId), type:c.type, response,
          authenticatorAttachment:c.authenticatorAttachment,
          clientExtensionResults:c.getClientExtensionResults()};
}
async function post(path, data) {
  const response = await fetch(base + "/" + path, {method:"POST", credentials:"same-origin",
    headers:{"Content-Type":"application/json", "X-Passkey-CSRF":root.dataset.csrf},
    body:JSON.stringify(data)});
  const body = await response.json().catch(() => ({}));
  if (!response.ok || !body.ok) throw new Error(body.message || "Request failed. Reload the page and retry.");
  return body;
}

async function cameraFrames(directions) {
  if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia)
    throw new Error("Camera requires a supported HTTPS browser.");
  const panel=document.getElementById("cameraPanel");
  const video=document.getElementById("camera");
  const instruction=document.getElementById("cameraInstruction");
  const capture=document.getElementById("capture");
  const cancel=document.getElementById("cancelCapture");
  let stream;
  try {
    stream=await navigator.mediaDevices.getUserMedia({audio:false,video:{facingMode:"user",width:{ideal:640},height:{ideal:480}}});
    panel.hidden=false;
    video.srcObject=stream;
    await video.play();
    const frames=[];
    for (const direction of directions) {
      instruction.textContent = (frames.length+1)+"/3: Move your face to the "+direction+" of the preview, keep the whole face visible, and click Capture frame.";
      await new Promise((resolve,reject)=>{
        const timeout=setTimeout(()=>{cleanup();reject(new Error("Camera task timed out."));},45000);
        function cleanup(){clearTimeout(timeout);capture.onclick=null;cancel.onclick=null;}
        capture.onclick=()=>{cleanup();resolve();};
        cancel.onclick=()=>{cleanup();reject(new Error("Camera cancelled."));};
      });
      const canvas=document.createElement("canvas");
      const ratio=Math.min(640/video.videoWidth,480/video.videoHeight,1);
      canvas.width=Math.round(video.videoWidth*ratio); canvas.height=Math.round(video.videoHeight*ratio);
      canvas.getContext("2d").drawImage(video,0,0,canvas.width,canvas.height);
      frames.push(canvas.toDataURL("image/jpeg",0.72).split(",")[1]);
    }
    return frames;
  } finally {
    if(stream)stream.getTracks().forEach(t=>t.stop());
    video.srcObject=null;panel.hidden=true;capture.onclick=null;cancel.onclick=null;
  }
}

async function perform(action) {
  buttons.forEach(b => b.disabled = true);
  msg.textContent = "Waiting for verification…";
  try {
    if (!["revoke","face-remove","face-enroll"].includes(action) && (!window.isSecureContext || !window.PublicKeyCredential || !navigator.credentials))
      throw new Error("This browser or device does not support passkeys. Use password login.");
    if(action==="face-remove"){
      if(!confirm("Delete your enrolled biometric template?"))return;
      await post("face-remove",{password:password.value});location.reload();return;
    }
    if(action==="face-enroll"){
      if(!document.getElementById("faceConsent").checked)throw new Error("Please confirm biometric storage consent.");
      const start=await post("face-enroll/start",{password:password.value,consent:true});
      password.value="";
      const frames=await cameraFrames(start.directions);
      await post("face-enroll/finish",{frames});location.reload();return;
    }
    if (action === "revoke") {
      if (!confirm("Remove this passkey and sign out of existing sessions?")) return;
      const result = await post("revoke", {password:password.value});
      location.assign(result.redirect); return;
    }
    const start = await post(action + "/start", action === "register" ? {password:password.value} : {});
    if (password) password.value = "";
    const opts = {publicKey:options(start.options)};
    const cred = action === "register" ? await navigator.credentials.create(opts) : await navigator.credentials.get(opts);
    if (!cred) throw new Error("Verification was cancelled.");
    const result = await post(action + "/finish", serialize(cred));
    if(action==="face-login"){
      const frames=await cameraFrames(result.directions);
      const verified=await post("face-verify/finish",{frames});
      location.assign(verified.redirect);
    }
    else if (action === "login") location.assign(result.redirect);
    else location.reload();
  } catch (err) {
    msg.textContent = err.name === "NotAllowedError" ? "Verification cancelled, timed out, or no matching passkey. Please retry or use password login." : err.message;
  } finally {
    if (password) password.value = "";
    buttons.forEach(b => b.disabled = false);
    if (msg.textContent === "Waiting for verification…") msg.textContent = "";
  }
}
for (const b of buttons) b.addEventListener("click", () => perform(b.id));

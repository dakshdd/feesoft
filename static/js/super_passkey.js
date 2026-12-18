"use strict";
const root = document.querySelector("main");
const msg = document.getElementById("message");
const password = document.getElementById("password");
const buttons = Array.from(root.querySelectorAll("button"));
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
async function perform(action) {
  buttons.forEach(b => b.disabled = true);
  msg.textContent = "Waiting for verification…";
  try {
    if (action !== "revoke" && (!window.isSecureContext || !window.PublicKeyCredential || !navigator.credentials))
      throw new Error("This browser or device does not support passkeys. Use password login.");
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
    if (action === "login") location.assign(result.redirect);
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

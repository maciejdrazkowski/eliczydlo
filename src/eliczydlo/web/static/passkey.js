// Passkey (WebAuthn) dla stron logowania. Bez skryptów inline (CSP default-src 'self').
// Przycisk: <button data-passkey="logowanie|rejestracja" data-opcje="URL" data-weryfikuj="URL" data-komunikat="ID">.
// Token CSRF: <meta name="csrf-token">, wysyłany w nagłówku X-CSRF-Token.
"use strict";
(function () {
  function bajty(b64u) {
    let s = b64u.replace(/-/g, "+").replace(/_/g, "/");
    while (s.length % 4) s += "=";
    const bin = atob(s);
    const wynik = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) wynik[i] = bin.charCodeAt(i);
    return wynik.buffer;
  }

  function b64u(bufor) {
    const b = new Uint8Array(bufor);
    let s = "";
    for (let i = 0; i < b.length; i++) s += String.fromCharCode(b[i]);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function csrf() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  async function wyslij(adres, dane) {
    const odp = await fetch(adres, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
      body: JSON.stringify(dane || {}),
    });
    const json = await odp.json().catch(function () { return {}; });
    if (!odp.ok) throw new Error(json.blad || json.detail || "HTTP " + odp.status);
    return json;
  }

  async function rejestracja(el) {
    const o = await wyslij(el.dataset.opcje);
    o.challenge = bajty(o.challenge);
    o.user.id = bajty(o.user.id);
    (o.excludeCredentials || []).forEach(function (c) { c.id = bajty(c.id); });
    const c = await navigator.credentials.create({ publicKey: o });
    const r = c.response;
    return wyslij(el.dataset.weryfikuj, {
      id: c.id,
      rawId: b64u(c.rawId),
      type: c.type,
      response: {
        clientDataJSON: b64u(r.clientDataJSON),
        attestationObject: b64u(r.attestationObject),
        transports: r.getTransports ? r.getTransports() : [],
      },
      clientExtensionResults: c.getClientExtensionResults(),
    });
  }

  async function logowanie(el) {
    const o = await wyslij(el.dataset.opcje);
    o.challenge = bajty(o.challenge);
    (o.allowCredentials || []).forEach(function (c) { c.id = bajty(c.id); });
    const c = await navigator.credentials.get({ publicKey: o });
    const r = c.response;
    return wyslij(el.dataset.weryfikuj, {
      id: c.id,
      rawId: b64u(c.rawId),
      type: c.type,
      response: {
        clientDataJSON: b64u(r.clientDataJSON),
        authenticatorData: b64u(r.authenticatorData),
        signature: b64u(r.signature),
        userHandle: r.userHandle ? b64u(r.userHandle) : null,
      },
      clientExtensionResults: c.getClientExtensionResults(),
    });
  }

  function komunikat(el, tekst) {
    const k = document.getElementById(el.dataset.komunikat || "");
    if (k) k.textContent = tekst;
  }

  document.addEventListener("click", async function (zdarzenie) {
    const el = zdarzenie.target.closest("[data-passkey]");
    if (!el) return;
    zdarzenie.preventDefault();
    if (!window.PublicKeyCredential) {
      komunikat(el, "Ta przeglądarka nie obsługuje kluczy dostępu (passkey).");
      return;
    }
    el.disabled = true;
    komunikat(el, "Czekam na klucz dostępu…");
    try {
      const w = el.dataset.passkey === "rejestracja" ? await rejestracja(el) : await logowanie(el);
      const cel = typeof w.przekieruj === "string" && w.przekieruj.charAt(0) === "/" ? w.przekieruj : "/";
      window.location.assign(cel);
    } catch (blad) {
      komunikat(el, "Nie udało się: " + blad.message);
      el.disabled = false;
    }
  });
})();

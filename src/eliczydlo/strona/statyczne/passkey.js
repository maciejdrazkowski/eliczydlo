// Passkey (WebAuthn) na stronach logowania. Bez skryptów w HTML: CSP dopuszcza tylko pliki z tej strony.
// Przycisk: data-passkey="logowanie|rejestracja", data-opcje, data-weryfikuj, data-csrf, data-komunikat.
// Token CSRF i odpowiedź przechodzą jako pola zwykłego POST, bo straż czyta formularz, nie treść JSON.
"use strict";
(function () {
  // Przycisk pokazuje się tylko w przeglądarce, która zna klucze dostępu; reszta dostaje kod z aplikacji.
  function pokazPrzyciski() {
    if (!window.PublicKeyCredential) return;
    document.querySelectorAll("[data-passkey]").forEach(function (el) { el.hidden = false; });
  }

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

  async function wyslij(adres, el, odpowiedz) {
    const dane = new URLSearchParams();
    dane.set("csrf", el.dataset.csrf || "");
    if (odpowiedz !== undefined) dane.set("odpowiedz", JSON.stringify(odpowiedz));
    const odp = await fetch(adres, {
      method: "POST",
      credentials: "same-origin",
      redirect: "manual",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: dane,
    });
    // Przekierowanie na logowanie to wygasła sesja, a strona HTML zamiast JSON to błąd, nie pusty wynik
    if (odp.type === "opaqueredirect") throw new Error("sesja wygasła, zaloguj się ponownie");
    const json = await odp.json().catch(function () { return null; });
    if (!odp.ok || json === null) throw new Error((json && json.blad) || "HTTP " + odp.status);
    return json;
  }

  async function rejestracja(el) {
    const o = await wyslij(el.dataset.opcje, el);
    o.challenge = bajty(o.challenge);
    o.user.id = bajty(o.user.id);
    (o.excludeCredentials || []).forEach(function (c) { c.id = bajty(c.id); });
    const c = await navigator.credentials.create({ publicKey: o });
    const r = c.response;
    return wyslij(el.dataset.weryfikuj, el, {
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
    const o = await wyslij(el.dataset.opcje, el);
    o.challenge = bajty(o.challenge);
    (o.allowCredentials || []).forEach(function (c) { c.id = bajty(c.id); });
    const c = await navigator.credentials.get({ publicKey: o });
    const r = c.response;
    return wyslij(el.dataset.weryfikuj, el, {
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
    el.disabled = true;
    komunikat(el, "Czekam na klucz dostępu…");
    try {
      const w = el.dataset.passkey === "rejestracja" ? await rejestracja(el) : await logowanie(el);
      // Serwer zawsze podaje adres dalej po udanej ceremonii, więc brak adresu to błąd, a nie sukces
      if (typeof w.przekieruj !== "string" || w.przekieruj.charAt(0) !== "/") {
        throw new Error("odpowiedź bez adresu dalej");
      }
      window.location.assign(w.przekieruj);
    } catch (blad) {
      komunikat(el, "Nie udało się: " + blad.message);
      el.disabled = false;
    }
  });

  pokazPrzyciski();
})();

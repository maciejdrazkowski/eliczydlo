// Okno firm i Więcej: odsyłacz z data-okno pobiera zwykłą stronę i wkłada jej #tresc > * do jednego okna.
// Bez skryptu odsyłacz prowadzi do tej samej strony, więc okno jest wygodą, a nie jedyną drogą.
(function () {
  "use strict";

  // Okno jest jedno na stronie. Treść ma własny kontener, więc id #tresc nie powtarza się w dialogu
  var OKNO = "okno";
  var TRESC = "okno-tresc";
  // Odsyłacz, który otworzył okno, żeby po zamknięciu fokus wrócił tam, skąd przyszedł
  var otwierajacy = null;

  function okno() {
    return document.getElementById(OKNO);
  }

  // Elementy, do których da się dojść Tabem; te bez układu (ukryte) odpadają
  function doFokusu(d) {
    var kandydaci = d.querySelectorAll(
      "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary"
    );
    return Array.prototype.filter.call(kandydaci, function (el) {
      return el.getClientRects().length > 0;
    });
  }

  // Tab i Shift+Tab nie wychodzą z okna: na końcu wracają na początek i odwrotnie
  function pulapka(e, d) {
    var elementy = doFokusu(d);
    if (elementy.length === 0) {
      e.preventDefault();
      return;
    }
    var pierwszy = elementy[0];
    var ostatni = elementy[elementy.length - 1];
    var aktywny = document.activeElement;
    if (e.shiftKey && (aktywny === pierwszy || !d.contains(aktywny))) {
      e.preventDefault();
      ostatni.focus();
    } else if (!e.shiftKey && (aktywny === ostatni || !d.contains(aktywny))) {
      e.preventDefault();
      pierwszy.focus();
    }
  }

  function zamknijOkno(d) {
    if (d.open) d.close();
  }

  // Strona z treścią: jej #tresc > * przechodzi do okna, a nagłówek dostaje fokus
  function pokaz(d, strona) {
    var tresc = strona.getElementById("tresc");
    var cel = document.getElementById(TRESC);
    // Poprzednia treść znika dopiero przy nowym otwarciu, bo formularz w oknie może jeszcze wysyłać żądanie
    cel.replaceChildren();
    Array.prototype.slice.call(tresc.children).forEach(function (el) {
      var kopia = document.adoptNode(el);
      cel.appendChild(kopia);
      if (window.htmx) window.htmx.process(kopia);
    });
    var naglowek = cel.querySelector("h1");
    d.setAttribute("aria-label", naglowek ? naglowek.textContent : "Okno");
    d.showModal();
    if (naglowek) {
      naglowek.setAttribute("tabindex", "-1");
      naglowek.focus();
    }
  }

  function otworz(d, adres, wyzwalacz) {
    otwierajacy = wyzwalacz;
    fetch(adres, { credentials: "same-origin" })
      .then(function (odpowiedz) {
        // Przekierowanie, na przykład do logowania, pokazujemy jako zwykłe przejście, nie jako treść okna
        if (!odpowiedz.ok || odpowiedz.redirected) throw new Error("okno niedostępne");
        return odpowiedz.text();
      })
      .then(function (html) {
        var strona = new DOMParser().parseFromString(html, "text/html");
        if (!strona.getElementById("tresc")) throw new Error("strona bez treści");
        pokaz(d, strona);
      })
      .catch(function () {
        otwierajacy = null;
        window.location.assign(adres);
      });
  }

  // Kliknięcie poza ramką okna zamyka je; kliknięcie w jego papier już nie
  function naTle(d, e) {
    var r = d.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  }

  var d = okno();
  if (!d) return;

  d.addEventListener("close", function () {
    var wracam = otwierajacy;
    otwierajacy = null;
    if (wracam && wracam.isConnected) wracam.focus();
  });

  // Esc zamyka okno i oddaje fokus odsyłaczowi; Tab zostaje w oknie
  d.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      e.preventDefault();
      zamknijOkno(d);
    } else if (e.key === "Tab") {
      pulapka(e, d);
    }
  });

  // Gdy przeglądarka sama zgłasza zamknięcie przez Esc, obsługujemy je tak samo
  d.addEventListener("cancel", function (e) {
    e.preventDefault();
    zamknijOkno(d);
  });

  // Formularz w oknie wysyła się jak ze strony: okno zamyka się przed odpowiedzią, która podmienia #ekran
  d.addEventListener("htmx:beforeRequest", function () {
    zamknijOkno(d);
  });

  // Formularz z data-pelna-strona (wybór motywu) wysyła się całym dokumentem, a nie treścią okna: okno zamyka się przed wysyłką,
  // bo po zapisie cała strona musi się przeładować, żeby `data-motyw` na <html> był nowy
  d.addEventListener("submit", function (e) {
    if (e.target instanceof Element && e.target.hasAttribute("data-pelna-strona")) zamknijOkno(d);
  });

  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    if (!(e.target instanceof Element)) return;
    if (e.target === d && d.open && naTle(d, e)) {
      zamknijOkno(d);
      return;
    }
    if (e.target.closest("[data-okno-zamknij]")) {
      e.preventDefault();
      zamknijOkno(d);
      return;
    }
    var odsylacz = e.target.closest("a[data-okno]");
    if (!odsylacz) return;
    e.preventDefault();
    otworz(d, odsylacz.getAttribute("href"), odsylacz);
  });
})();

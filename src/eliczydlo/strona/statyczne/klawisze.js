// Klawiatura: Ctrl+K do pola „Co się stało?”, / do szukania listy, strzałki po wynikach i wierszach,
// Enter przechodzi do panelu, Spacja zmienia zgodę wiersza, Esc czyści szukanie.
// Bez tego skryptu wszystko działa myszą i Tabem, bo odsyłacze i formularze mają zwykłe adresy.
(function () {
  "use strict";

  // Id zgodne z baza.html; pole stoi w ramie, więc działa na każdym ekranie
  var POLE_ZNAJDZ = "rama-szukaj";
  // Odsyłacz wyniku wyszukiwania ma data-wynik. Wiersz listy to wiersz tabeli, a jego odsyłacz stoi w pierwszej komórce
  var WYNIK = "#tresc a[data-wynik]";
  var WIERSZ = "#tresc tbody tr";
  // Enter na odsyłaczu wiersza przenosi fokus do panelu dopiero, gdy panel zostanie podmieniony
  var fokusDoPanelu = false;

  function poleZnajdz() {
    return document.getElementById(POLE_ZNAJDZ);
  }

  // Szukanie listy ma pierwszeństwo przed polem z ramy, bo dotyczy otwartego ekranu
  function poleSzukania() {
    return document.querySelector("#tresc input[name='szukaj']") || poleZnajdz();
  }

  function fokusNa(element) {
    if (element) element.focus();
  }

  function wTekscie(cel) {
    return cel.isContentEditable || cel.matches("input, textarea, select");
  }

  // Serwer wyłącza skróty jednoznakowe w Ustawieniach (WCAG 2.1.4) i zaznacza to atrybutem na body
  function skrotyWlaczone() {
    return document.body.hasAttribute("data-skroty");
  }

  function odsylaczWiersza(wiersz) {
    return wiersz.cells[0] ? wiersz.cells[0].querySelector("a[href]") : null;
  }

  // Wiersze bez odsyłacza w pierwszej komórce, na przykład nagłówki grup, nie są przystankami strzałek
  function wierszeTabeli(wiersz) {
    var tabela = wiersz.closest("table");
    return Array.prototype.filter.call(tabela.querySelectorAll("tbody tr"), odsylaczWiersza);
  }

  function obsluzPoleZnajdz(e) {
    if (e.key === "ArrowDown") {
      var wyniki = document.querySelectorAll(WYNIK);
      if (wyniki.length === 0) return;
      e.preventDefault();
      wyniki[0].focus();
    } else if (e.key === "Escape") {
      // Esc czyści pole i nie zostawia wpisanego tekstu, a Enter bez wyboru wysyła formularz przeglądarki
      e.preventDefault();
      e.target.value = "";
    }
  }

  function obsluzWynik(e) {
    var wyniki = Array.prototype.slice.call(document.querySelectorAll(WYNIK));
    var i = wyniki.indexOf(e.target);
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (i + 1 < wyniki.length) wyniki[i + 1].focus();
    } else if (e.key === "ArrowUp") {
      // Strzałka w górę od pierwszego wyniku wraca do pola, bez wybranego wyniku
      e.preventDefault();
      if (i > 0) wyniki[i - 1].focus();
      else fokusNa(poleZnajdz());
    } else if (e.key === "Escape") {
      e.preventDefault();
      fokusNa(poleZnajdz());
    }
  }

  function obsluzWiersz(e, wiersz) {
    // Enter ustawia fokus na panelu tylko po jego podmianie, a strzałka zostawia fokus na wierszu
    fokusDoPanelu = e.key === "Enter";
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      var wiersze = wierszeTabeli(wiersz);
      var j = wiersze.indexOf(wiersz) + (e.key === "ArrowDown" ? 1 : -1);
      if (j < 0 || j >= wiersze.length) return;
      var nowy = odsylaczWiersza(wiersze[j]);
      nowy.focus();
      // Klik bez hx-get otworzyłby adres albo rozpoczął pobranie, więc strzałka klika tylko odsyłacz z panelem
      if (nowy.hasAttribute("hx-get")) nowy.click();
    } else if (e.key === " ") {
      // Spacja na samym polu zgody należy do przeglądarki, tu obsługujemy tylko odsyłacz wiersza
      var zgoda = wiersz.querySelector("input[type='checkbox']");
      if (!zgoda) return;
      e.preventDefault();
      zgoda.checked = !zgoda.checked;
      zgoda.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }

  document.addEventListener("keydown", function (e) {
    var cel = e.target;
    if (!(cel instanceof Element) || e.isComposing) return;
    // Gdy okno firm albo Więcej jest otwarte, klawisze należą do niego, a nie do listy pod spodem
    var okno = document.getElementById("okno");
    if (okno && okno.open) return;

    // Ctrl+K działa także w polu, więc sprawdzamy go przed resztą skrótów
    if (e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && e.key.toLowerCase() === "k") {
      var znajdz = poleZnajdz();
      if (znajdz) {
        e.preventDefault();
        znajdz.focus();
      }
      return;
    }
    // Ctrl+Enter nie wysyła formularza przez Enter w polu, więc na potwierdzeniu nic się nie dzieje.
    // Wyjątek to Notatka w panelu, która wysyła swój formularz, a nie pasek.
    if (e.ctrlKey && !e.altKey && !e.metaKey && e.key === "Enter") {
      e.preventDefault();
      if (cel.matches("#panel textarea") && cel.form) cel.form.requestSubmit();
      return;
    }
    if (e.ctrlKey || e.altKey || e.metaKey) return;

    if (cel === poleZnajdz()) {
      obsluzPoleZnajdz(e);
      return;
    }
    if (cel.matches(WYNIK)) {
      obsluzWynik(e);
      return;
    }

    var wiersz = cel.closest(WIERSZ);
    if (wiersz && cel === odsylaczWiersza(wiersz)) obsluzWiersz(e, wiersz);

    // Skrót / otwiera szukanie listy, a w polu tekstowym zostaje zwykłym znakiem
    if (e.key === "/" && skrotyWlaczone() && !wTekscie(cel)) {
      var szukaj = poleSzukania();
      if (szukaj) {
        e.preventDefault();
        szukaj.focus();
      }
    }
  });

  document.body.addEventListener("htmx:afterSettle", function (e) {
    if (!fokusDoPanelu || !e.detail.target || e.detail.target.id !== "panel") return;
    fokusDoPanelu = false;
    var naglowek = document.querySelector("#panel h2");
    if (naglowek) {
      naglowek.setAttribute("tabindex", "-1");
      naglowek.focus();
    }
  });
})();

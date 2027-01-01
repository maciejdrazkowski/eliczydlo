// Wybór daty w polu DATA: kalendarz w <dialog>, obsługiwany klawiaturą. Bez tego skryptu pole przyjmuje datę wpisaną ręcznie.
(function () {
  "use strict";

  var MIESIACE = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
    "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień"];
  var DNI_TYGODNIA = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"];

  var dialog = null;
  var siatka = null;
  var naglowek = null;
  var wejscie = null;
  // Zaznaczony dzień: rok, miesiąc od zera (0 to styczeń) i dzień od jedynki
  var stan = null;

  function dwie(liczba) {
    return liczba < 10 ? "0" + liczba : String(liczba);
  }

  function formatuj(d) {
    return dwie(d.dzien) + "." + dwie(d.miesiac + 1) + "." + d.rok;
  }

  function dniWMiesiacu(rok, miesiac) {
    return new Date(rok, miesiac + 1, 0).getDate();
  }

  // Przyjmuje 16.11.2026 i 2026-11-16, a datę, której nie ma w kalendarzu, odrzuca
  function czytaj(tekst) {
    var t = tekst.trim();
    var dopasowanie = /^(\d{1,2})\.(\d{1,2})\.(\d{4})$/.exec(t);
    var rok, miesiac, dzien;
    if (dopasowanie) {
      dzien = Number(dopasowanie[1]);
      miesiac = Number(dopasowanie[2]) - 1;
      rok = Number(dopasowanie[3]);
    } else {
      dopasowanie = /^(\d{4})-(\d{2})-(\d{2})$/.exec(t);
      if (!dopasowanie) return null;
      rok = Number(dopasowanie[1]);
      miesiac = Number(dopasowanie[2]) - 1;
      dzien = Number(dopasowanie[3]);
    }
    var d = new Date(rok, miesiac, dzien);
    if (d.getFullYear() !== rok || d.getMonth() !== miesiac || d.getDate() !== dzien) return null;
    return { rok: rok, miesiac: miesiac, dzien: dzien };
  }

  // Miesiąc z adresu okresu podaje baza.html w meta; pusty albo zły wpis znaczy bieżący miesiąc
  function miesiacZMeta() {
    var meta = document.querySelector('meta[name="kalendarz-miesiac"]');
    var dopasowanie = /^(\d{4})-(\d{2})$/.exec(meta ? meta.getAttribute("content") : "");
    if (!dopasowanie) return null;
    var miesiac = Number(dopasowanie[2]) - 1;
    if (miesiac < 0 || miesiac > 11) return null;
    return { rok: Number(dopasowanie[1]), miesiac: miesiac, dzien: 1 };
  }

  function dzisiaj() {
    var t = new Date();
    return { rok: t.getFullYear(), miesiac: t.getMonth(), dzien: t.getDate() };
  }

  function ustaw(rok, miesiac, dzien) {
    var ostatni = dniWMiesiacu(rok, miesiac);
    stan = { rok: rok, miesiac: miesiac, dzien: Math.min(dzien, ostatni) };
  }

  function przesunDni(ile) {
    var d = new Date(stan.rok, stan.miesiac, stan.dzien + ile);
    stan = { rok: d.getFullYear(), miesiac: d.getMonth(), dzien: d.getDate() };
  }

  function przesunMiesiac(ile) {
    var d = new Date(stan.rok, stan.miesiac + ile, 1);
    ustaw(d.getFullYear(), d.getMonth(), stan.dzien);
  }

  // Fokus wraca do pola zaraz po zamknięciu, w tym samym zadaniu, w którym dialog się zamyka
  function zamknij() {
    dialog.close();
    if (wejscie) wejscie.focus();
  }

  function wybierz(d) {
    wejscie.value = formatuj(d);
    // Zmiana dochodzi do pól z przelicz, tak jak przy ręcznym wpisaniu
    wejscie.dispatchEvent(new Event("change", { bubbles: true }));
    zamknij();
  }

  function zbuduj() {
    dialog = document.createElement("dialog");
    dialog.className = "kalendarz";

    var gora = document.createElement("div");
    gora.className = "kalendarz-gora";
    var wstecz = document.createElement("button");
    wstecz.type = "button";
    wstecz.textContent = "‹";
    wstecz.setAttribute("aria-label", "Poprzedni miesiąc");
    wstecz.addEventListener("click", function () { przesunMiesiac(-1); rysuj(true); });
    naglowek = document.createElement("h2");
    var dalej = document.createElement("button");
    dalej.type = "button";
    dalej.textContent = "›";
    dalej.setAttribute("aria-label", "Następny miesiąc");
    dalej.addEventListener("click", function () { przesunMiesiac(1); rysuj(true); });
    gora.appendChild(wstecz);
    gora.appendChild(naglowek);
    gora.appendChild(dalej);

    siatka = document.createElement("div");
    siatka.className = "kalendarz-siatka";
    siatka.setAttribute("role", "grid");

    dialog.appendChild(gora);
    dialog.appendChild(siatka);

    dialog.addEventListener("keydown", function (e) {
      var klawisze = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      if (klawisze.hasOwnProperty(e.key)) {
        e.preventDefault();
        przesunDni(klawisze[e.key]);
        rysuj(true);
      } else if (e.key === "PageUp" || e.key === "PageDown") {
        e.preventDefault();
        przesunMiesiac(e.key === "PageUp" ? -1 : 1);
        rysuj(true);
      }
    });

    // Esc zamyka dialog bez zmiany wartości. Zamykamy go sami: przeglądarka oddaje fokus przyciskowi
    // otwierającemu, a zdarzenie close przychodzi później, więc odczyt tuż po Esc zastałby ten przycisk.
    dialog.addEventListener("cancel", function (e) {
      e.preventDefault();
      zamknij();
    });

    document.body.appendChild(dialog);
  }

  function rysuj(zFokusem) {
    naglowek.textContent = MIESIACE[stan.miesiac] + " " + stan.rok;
    siatka.textContent = "";

    DNI_TYGODNIA.forEach(function (nazwa) {
      var naglowekDnia = document.createElement("div");
      naglowekDnia.className = "kalendarz-dzien-tygodnia";
      naglowekDnia.textContent = nazwa;
      siatka.appendChild(naglowekDnia);
    });

    // Tydzień zaczyna się w poniedziałek, a getDay liczy od niedzieli
    var pierwszy = new Date(stan.rok, stan.miesiac, 1).getDay();
    var puste = (pierwszy + 6) % 7;
    for (var i = 0; i < puste; i++) {
      var luka = document.createElement("span");
      luka.setAttribute("aria-hidden", "true");
      siatka.appendChild(luka);
    }

    var ile = dniWMiesiacu(stan.rok, stan.miesiac);
    var fokus = null;
    for (var dzien = 1; dzien <= ile; dzien++) {
      var przycisk = document.createElement("button");
      przycisk.type = "button";
      przycisk.className = "kalendarz-dzien";
      przycisk.textContent = String(dzien);
      przycisk.setAttribute("aria-label", dwie(dzien) + "." + dwie(stan.miesiac + 1) + "." + stan.rok);
      var wybrany = dzien === stan.dzien;
      // Jeden dzień jest w tabulacji, reszta dostaje fokus strzałkami
      przycisk.tabIndex = wybrany ? 0 : -1;
      if (wybrany) fokus = przycisk;
      przycisk.addEventListener("click", (function (numer) {
        return function () { wybierz({ rok: stan.rok, miesiac: stan.miesiac, dzien: numer }); };
      })(dzien));
      siatka.appendChild(przycisk);
    }

    if (zFokusem && fokus) fokus.focus();
  }

  function otworz(pole) {
    wejscie = pole;
    if (!dialog) zbuduj();

    var wartosc = czytaj(pole.value);
    if (wartosc) {
      stan = wartosc;
    } else {
      stan = miesiacZMeta() || dzisiaj();
    }
    rysuj(false);
    dialog.showModal();
    siatka.querySelector('[tabindex="0"]').focus();
  }

  document.addEventListener("click", function (e) {
    var cel = e.target;
    if (!(cel instanceof Element)) return;
    var przycisk = cel.closest("[data-kalendarz-otworz]");
    if (!przycisk) return;
    var pole = document.getElementById(przycisk.getAttribute("data-kalendarz-otworz"));
    if (pole) otworz(pole);
  });
})();

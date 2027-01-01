// Odpowiedzi HTMX: stan ładowania, fokus po podmianie, brak połączenia, drukowanie i kopiowanie.
// Bez tego skryptu formularze i odsyłacze nadal działają, bo mają zwykłe adresy.
(function () {
  "use strict";

  // Skrypt działa, więc style mogą schować przyciski, które są tylko dla drogi bez skryptu
  document.documentElement.classList.add("js");

  // Szybka odpowiedź nie pokazuje tekstu ładowania, żeby ekran nie mrugał
  var OPOZNIENIE_LADOWANIA_MS = 300;
  var zegary = new WeakMap();

  // Przyciski, które wysyłają ten formularz, łącznie z tymi stojącymi poza nim przez atrybut form
  function przyciskiFormularza(element) {
    var formularz = element.closest("form");
    if (!formularz) return [];
    return Array.prototype.filter.call(document.querySelectorAll("button"), function (przycisk) {
      return formularz.contains(przycisk) ||
        (formularz.id !== "" && przycisk.getAttribute("form") === formularz.id);
    });
  }

  function pokazBrakPolaczenia() {
    var komunikat = document.getElementById("komunikat");
    var szablon = document.getElementById("brak-polaczenia");
    if (!komunikat || !szablon) return;
    komunikat.replaceWith(szablon.content.cloneNode(true));
    var nowy = document.getElementById("komunikat");
    if (nowy) nowy.focus();
  }

  document.body.addEventListener("htmx:beforeRequest", function (e) {
    var cel = e.detail.target;
    cel.setAttribute("aria-busy", "true");
    zegary.set(cel, setTimeout(function () {
      var tekst = cel.querySelector("[data-laduje]");
      if (tekst && cel.getAttribute("aria-busy") === "true") tekst.hidden = false;
    }, OPOZNIENIE_LADOWANIA_MS));
    // Wyłączony przycisk pokazuje, że wysyłka trwa, a powtórkę i tak zatrzymuje id_polecenia
    var wylaczone = przyciskiFormularza(e.detail.elt).filter(function (przycisk) {
      return !przycisk.disabled;
    });
    wylaczone.forEach(function (przycisk) { przycisk.disabled = true; });
    // Pole z odswieza podmienia swój element, więc htmx:afterRequest nie dociera do body.
    // Zdarzenie końca żądania idzie z obiektu XHR, a przyciski przywraca na stronie, którą zostawiła podmiana.
    e.detail.xhr.addEventListener("loadend", function () {
      wylaczone.forEach(function (przycisk) { przycisk.disabled = false; });
    });
  });

  document.body.addEventListener("htmx:afterRequest", function (e) {
    var cel = e.detail.target;
    clearTimeout(zegary.get(cel));
    cel.removeAttribute("aria-busy");
    cel.querySelectorAll("[data-laduje]").forEach(function (tekst) { tekst.hidden = true; });
  });

  // Brak połączenia z programem: wpisane pola zostają, bo podmieniany jest tylko komunikat
  document.body.addEventListener("htmx:sendError", pokazBrakPolaczenia);

  // Odpowiedź pośrednika bez komunikatu programu zastępuje komunikat tekstem z szablonu
  document.body.addEventListener("htmx:beforeSwap", function (e) {
    var cel = e.detail.target;
    if (!e.detail.isError || !cel || cel.id !== "komunikat") return;
    if (e.detail.serverResponse.indexOf('id="komunikat"') !== -1) return;
    var szablon = document.getElementById("brak-polaczenia");
    if (szablon) e.detail.serverResponse = szablon.innerHTML;
  });

  // Po odmowie fokus idzie na komunikat, po zapisie na wynik
  document.body.addEventListener("htmx:afterSettle", function (e) {
    var status = e.detail.xhr ? e.detail.xhr.status : 0;
    if (status >= 400) {
      var komunikat = document.getElementById("komunikat");
      if (komunikat) komunikat.focus();
      return;
    }
    var cel = e.detail.target;
    if (e.detail.elt && e.detail.elt.tagName === "FORM" && cel && cel.id === "ekran") {
      var tresc = document.getElementById("tresc");
      if (tresc) tresc.focus();
    }
  });

  // Wynik kopiowania stoi obok przycisku, bo bez niego nie widać, czy w schowku jest to, co pokazuje ekran.
  // Brak schowka to porażka, a nie cisza: inaczej użytkownik wklei starą zawartość schowka.
  var stany = new WeakMap();

  function pokazStanKopiowania(przycisk, tekst, udane) {
    var stan = stany.get(przycisk);
    if (!stan) {
      stan = document.createElement("span");
      stan.setAttribute("role", "status");
      przycisk.insertAdjacentElement("afterend", stan);
      stany.set(przycisk, stan);
    }
    stan.className = udane ? "drugorzedna" : "ton-blad";
    stan.textContent = tekst;
  }

  function kopiujDo(przycisk) {
    var tekst = przycisk.getAttribute("data-kopiuj");
    var zapis = navigator.clipboard
      ? navigator.clipboard.writeText(tekst)
      : Promise.reject(new Error("brak schowka"));
    zapis.then(function () {
      pokazStanKopiowania(przycisk, "Skopiowano.", true);
    }, function () {
      pokazStanKopiowania(przycisk, "Nie udało się skopiować. Zaznacz wartość i skopiuj ją ręcznie.", false);
    });
  }

  document.addEventListener("click", function (e) {
    var cel = e.target;
    if (!(cel instanceof Element)) return;
    if (cel.closest("[data-drukuj]")) {
      window.print();
      return;
    }
    var kopiuj = cel.closest("[data-kopiuj]");
    if (kopiuj) kopiujDo(kopiuj);
  });
})();

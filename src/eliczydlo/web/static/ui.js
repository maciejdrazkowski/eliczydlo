// Drobne usprawnienia układu strony (CSP default-src 'self': żadnego JS inline).
// Bez tego pliku menu na telefonie otwiera się przez #menu (:target), zamyka linkiem "#", a formularz wydruku
// z data-nowy-token zostaje z tym samym tokenem operacji (klucz niesie rok i kwartał, więc inny kwartał działa).
// Tu tylko: bez skoku adresu, Escape, fokus, blokada przewijania tła,
// i automatyczne wysyłanie formularzy GET z atrybutem data-auto po zmianie listy, przełącznika
// albo pola wyboru (pola tekstowe i daty wysyła Enter), nowy token po wysłaniu formularza z data-nowy-token.
(function () {
  "use strict";
  var html = document.documentElement;
  html.classList.add("js");

  function menu() { return document.getElementById("menu"); }

  function otworz(zrodlo) {
    var m = menu();
    if (!m) return;
    html.classList.add("menu-otwarte");
    m.setAttribute("data-otwarte", "");
    var zamknij = m.querySelector("[data-menu-zamknij]");
    if (zamknij) zamknij.focus();
    m._zrodlo = zrodlo || null;
  }

  function zamknij() {
    var m = menu();
    if (!m || !html.classList.contains("menu-otwarte")) return;
    html.classList.remove("menu-otwarte");
    m.removeAttribute("data-otwarte");
    if (m._zrodlo && m._zrodlo.focus) m._zrodlo.focus();
  }

  document.addEventListener("click", function (e) {
    var cel = e.target.closest ? e.target.closest("[data-menu-otworz],[data-menu-zamknij]") : null;
    if (!cel) return;
    // Na szerokim ekranie menu jest stałe: link #menu nie ma czego otwierać.
    if (cel.hasAttribute("data-menu-otworz") && window.matchMedia("(min-width: 768px)").matches) return;
    e.preventDefault();
    if (cel.hasAttribute("data-menu-otworz")) otworz(cel); else zamknij();
  });

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") zamknij();
  });

  // Tylko wybór z listy, przełącznik i pole wyboru wysyłają od razu. Pola
  // tekstowe i daty wysyła Enter (zwykłe zachowanie formularza): zmiana w
  // trakcie pisania nie może przeładować strony pod rękami.
  function wysylaPrzyZmianie(pole) {
    var tag = pole.tagName;
    if (tag === "SELECT") return true;
    return tag === "INPUT" && (pole.type === "radio" || pole.type === "checkbox");
  }

  document.addEventListener("change", function (e) {
    var pole = e.target;
    var formularz = pole && pole.form;
    if (formularz && formularz.hasAttribute("data-auto") && (formularz.method || "get").toLowerCase() === "get"
        && wysylaPrzyZmianie(pole)) {
      formularz.requestSubmit ? formularz.requestSubmit() : formularz.submit();
    }
  });

  // Podpowiedź z <datalist>: po wybraniu wartości (np. NIP) uzupełnia puste pole
  // wskazane w data-wypelnij tekstem z data-nazwa wybranej opcji. Bez skryptu
  // lista nadal podpowiada wartość; pole docelowe użytkownik wpisuje sam.
  document.addEventListener("change", function (e) {
    var pole = e.target;
    var cel = pole && pole.getAttribute ? pole.getAttribute("data-wypelnij") : null;
    if (!cel || !pole.list) return;
    var opcje = pole.list.options;
    for (var i = 0; i < opcje.length; i++) {
      if (opcje[i].value === pole.value) {
        var docelowe = document.getElementById(cel);
        if (docelowe && !docelowe.value && opcje[i].getAttribute("data-nazwa")) {
          docelowe.value = opcje[i].getAttribute("data-nazwa");
        }
        break;
      }
    }
  });

  // KUP w kartotece płacowej: każda opcja z `data-dla` niesie zestaw „rodzaj/odpłatność”, w którym
  // usługa dopuszcza tę stopę. Skrypt tylko włącza i wyłącza opcje według tego zestawu; odmowę przy zapisie daje usługa.
  function odswiezKupPlacowe(pole) {
    var formularz = pole.closest("form");
    if (!formularz) return;
    var rodzaj = formularz.querySelector('select[name="rodzaj"]');
    var odplatnosc = formularz.querySelector('select[name="odplatnosc"]');
    var kup = formularz.querySelector('select[name="kup"]');
    if (!rodzaj || !odplatnosc || !kup) return;
    var klucz = rodzaj.value && odplatnosc.value ? rodzaj.value + "/" + odplatnosc.value : "";
    for (var i = 0; i < kup.options.length; i++) {
      var opcja = kup.options[i];
      if (!opcja.hasAttribute("data-dla")) continue;
      var dopuszczona = klucz !== "" && (" " + opcja.getAttribute("data-dla") + " ").indexOf(" " + klucz + " ") !== -1;
      opcja.hidden = !dopuszczona;
      opcja.disabled = !dopuszczona;
    }
    if (kup.selectedIndex > 0 && kup.options[kup.selectedIndex].disabled) kup.value = "";
  }
  document.addEventListener("change", function (e) {
    if (e.target.matches('select[name="rodzaj"], select[name="odplatnosc"]')) odswiezKupPlacowe(e.target);
  });

  // Pole z data-przy-statusie="<wartość>" jest aktywne tylko przy tym statusie VAT w tym samym formularzu.
  // Nieaktywne pole nie idzie w żadaniu, więc usługa dostaje brak odpowiedzi. Bez skryptu pole zostaje aktywne.
  function odswiezPrzyStatusie(formularz) {
    var wybrany = formularz.querySelector('input[name="status_vat"]:checked');
    var status = wybrany ? wybrany.value : "";
    var pola = formularz.querySelectorAll("[data-przy-statusie]");
    for (var i = 0; i < pola.length; i++) {
      pola[i].disabled = pola[i].getAttribute("data-przy-statusie") !== status;
    }
  }
  document.addEventListener("change", function (e) {
    if (e.target.name === "status_vat" && e.target.form) odswiezPrzyStatusie(e.target.form);
  });
  var formularze = document.querySelectorAll("form");
  for (var f = 0; f < formularze.length; f++) {
    if (formularze[f].querySelector("[data-przy-statusie]")) odswiezPrzyStatusie(formularze[f]);
  }

  // Formularz z data-nowy-token (wydruk, który oddaje plik i nie odświeża strony) dostaje po wysłaniu nowy token
  // operacji, żeby następne pobranie nie trafiło w zapisany wynik poprzedniego. Zmiana idzie w setTimeout, bo
  // przeglądarka zbiera pola formularza synchronicznie po zdarzeniu submit: bieżące żądanie niesie stary token.
  // Nie wolno tego dawać formularzom z nieidempotentnym zapisem: nowy token znosi ochronę przed podwójnym skutkiem.
  function nowyToken() {
    var bajty = new Uint8Array(24);
    crypto.getRandomValues(bajty);
    return btoa(String.fromCharCode.apply(null, bajty)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  document.addEventListener("submit", function (e) {
    var formularz = e.target;
    if (e.defaultPrevented || !formularz.hasAttribute || !formularz.hasAttribute("data-nowy-token")) return;
    setTimeout(function () {
      var pole = formularz.querySelector('input[name="token_operacji"]');
      if (pole) pole.value = nowyToken();
    }, 0);
  });

  // htmx domyślnie nie podmienia odpowiedzi 4xx. Cel z atrybutem data-pokaz-odmowe (np. wynik
  // wysyłki testowej na stronie pliku XML PIT-36L) dostaje też odmowę 400/404/409 z tekstem powodu.
  document.addEventListener("htmx:beforeSwap", function (e) {
    var szczegoly = e.detail;
    if (szczegoly.target && szczegoly.target.hasAttribute("data-pokaz-odmowe")
        && [400, 404, 409].indexOf(szczegoly.xhr.status) >= 0) {
      szczegoly.shouldSwap = true;
      szczegoly.isError = false;
    }
  });

  // Wejście z adresem #menu (np. po odświeżeniu) — ten sam stan co kliknięcie.
  if (location.hash === "#menu" && !window.matchMedia("(min-width: 768px)").matches) {
    history.replaceState(null, "", location.pathname + location.search);
    otworz(null);
  }
})();

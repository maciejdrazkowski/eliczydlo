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

  // Podpowiedź z <datalist>: po wybraniu wartości (np. NIP) uzupełnia pole
  // wskazane w data-wypelnij tekstem z data-nazwa wybranej opcji. Bez skryptu
  // lista nadal podpowiada wartość; pole docelowe użytkownik wpisuje sam.
  document.addEventListener("change", function (e) {
    var pole = e.target;
    var cel = pole && pole.getAttribute ? pole.getAttribute("data-wypelnij") : null;
    if (!cel || !pole.list) return;
    var docelowe = document.getElementById(cel);
    if (!docelowe) return;
    // Nazwę wpisuje skrypt i zapamiętuje ją w data-wpisana-przez-skrypt. Nazwy, którą człowiek zmienił ręcznie,
    // nie rusza. Po zmianie identyfikatora nazwa idzie za nowym wyborem, a gdy nowy identyfikator nie ma nazwy,
    // stara zostaje wyczyszczona, zamiast zostać przy niewłaściwym kontrahencie.
    var wpisana = docelowe.getAttribute("data-wpisana-przez-skrypt");
    if (docelowe.value !== "" && docelowe.value !== wpisana) return;
    var nazwa = "";
    var opcje = pole.list.options;
    for (var i = 0; i < opcje.length; i++) {
      if (opcje[i].value === pole.value) {
        nazwa = opcje[i].getAttribute("data-nazwa") || "";
        break;
      }
    }
    docelowe.value = nazwa;
    docelowe.setAttribute("data-wpisana-przez-skrypt", nazwa);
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

  // Pole z data-przy-rodzaju="<wartość>" jest widoczne tylko przy tym rodzaju w tym samym formularzu, a ukryte pole
  // nie idzie w żądaniu. Bez skryptu pole zostaje widoczne i aktywne, więc usługa odmówi, gdy rodzaj nie pasuje.
  function odswiezPrzyRodzaju(formularz) {
    var rodzaj = formularz.querySelector('select[name="rodzaj"]');
    var wybrany = rodzaj ? rodzaj.value : "";
    var pola = formularz.querySelectorAll("[data-przy-rodzaju]");
    for (var i = 0; i < pola.length; i++) {
      var pasuje = pola[i].getAttribute("data-przy-rodzaju") === wybrany;
      pola[i].hidden = !pasuje;
      var kontrolka = pola[i].querySelector("input, select");
      if (kontrolka) kontrolka.disabled = !pasuje;
    }
  }
  document.addEventListener("change", function (e) {
    if (e.target.name === "rodzaj" && e.target.form) odswiezPrzyRodzaju(e.target.form);
  });

  var formularze = document.querySelectorAll("form");
  for (var f = 0; f < formularze.length; f++) {
    if (formularze[f].querySelector("[data-przy-statusie]")) odswiezPrzyStatusie(formularze[f]);
    if (formularze[f].querySelector("[data-przy-rodzaju]")) odswiezPrzyRodzaju(formularze[f]);
  }

  // Nazwa wstawiona przez serwer nie ma data-wpisana-przez-skrypt. Gdy stoi dokładnie przy kontrahencie z listy,
  // zapamiętuje ją jako wpisaną przez skrypt, więc zmiana identyfikatora na innego kontrahenta ją wymieni.
  // Nazwa różna od tej z listy zostaje ręczna.
  var wypelniane = document.querySelectorAll("[data-wypelnij]");
  for (var w = 0; w < wypelniane.length; w++) {
    var zrodlo = wypelniane[w];
    var celWypelnienia = document.getElementById(zrodlo.getAttribute("data-wypelnij"));
    if (!celWypelnienia || !zrodlo.list) continue;
    var opcjeListy = zrodlo.list.options;
    for (var o = 0; o < opcjeListy.length; o++) {
      if (opcjeListy[o].value !== zrodlo.value) continue;
      var nazwaZListy = opcjeListy[o].getAttribute("data-nazwa") || "";
      if (celWypelnienia.value === nazwaZListy) celWypelnienia.setAttribute("data-wpisana-przez-skrypt", nazwaZListy);
      break;
    }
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
  // Formularz htmx z data-nowy-token (sprawdzenie NIP, GUS, VIES, rachunku) dostaje nowy token po każdej odpowiedzi, także
  // błędnej. htmx sam zatrzymuje zdarzenie submit, więc powyższy słuchacz go nie widzi. Kolejka odmawia tego samego tokenu
  // przy innych danych (409), więc drugie sprawdzenie na ekranie musi mieć nowy token. Zmiana po odpowiedzi nie zmienia wysłanego żądania.
  // Formularz wysyłki do celów z data-nowy-token-po-konflikcie (identyfikator zbiorczy, kopia, pliki) dostaje nowy token tylko
  // po odpowiedzi 409: token użyty przy innych danych, a odmowa nic nie zleciła. Po przyjętej albo nieudanej wysyłce token
  // zostaje, żeby ponowne kliknięcie nie wysłało tego samego drugi raz; stan sprawdza się przez odświeżenie strony.
  document.addEventListener("htmx:afterRequest", function (e) {
    var formularz = e.detail && e.detail.elt;
    if (!formularz || !formularz.hasAttribute) return;
    var konflikt = !!e.detail.xhr && e.detail.xhr.status === 409;
    var odnow = formularz.hasAttribute("data-nowy-token") ||
      (formularz.hasAttribute("data-nowy-token-po-konflikcie") && konflikt);
    if (!odnow) return;
    var pole = formularz.querySelector('input[name="token_operacji"]');
    if (pole) pole.value = nowyToken();
  });

  // Przycisk pobrania kursu NBP (data-nowy-token-kurs) dostaje nowy token_kurs_nbp po każdej odpowiedzi. Kolejka
  // odmawia tego samego tokenu przy innych danych (409), więc drugie pobranie (inny dzień albo waluta) musi mieć
  // nowy token. Pobranie kursu nic nie zapisuje, więc nowy token nie otwiera ponownego skutku.
  document.addEventListener("htmx:afterRequest", function (e) {
    var przycisk = e.detail && e.detail.elt;
    if (!przycisk || !przycisk.hasAttribute || !przycisk.hasAttribute("data-nowy-token-kurs")) return;
    var formularz = przycisk.closest("form");
    var pole = formularz && formularz.querySelector('input[name="token_kurs_nbp"]');
    if (pole) pole.value = nowyToken();
  });

  // htmx domyślnie nie podmienia odpowiedzi 4xx i 5xx, więc odmowa zostałaby bez śladu na ekranie, a człowiek
  // mógłby uznać, że operacja się udała. Fragment HTML z powodem trafia do celu jak zwykły wynik, a powód
  // z JSON (`detail`) albo ogólne zdanie wstawiamy jako tekst: do celu z aria-live albo pod formularz.
  // Odmowa stoi pod źródłem żądania, więc kolejna odpowiedź (odmowa albo sukces) zdejmuje poprzednią. Inaczej
  // akapit „Serwer zgłosił błąd” zostaje obok wyniku, który już się udał.
  function usunOdmoweZaZrodlem(zrodlo) {
    var nastepny = zrodlo.nextElementSibling;
    if (nastepny && nastepny.classList.contains("odmowa-serwera")) nastepny.remove();
  }
  function zdejmijStaraOdmowe(szczegoly) {
    var zrodlo = szczegoly.requestConfig && szczegoly.requestConfig.elt;
    if (zrodlo && zrodlo.parentNode) usunOdmoweZaZrodlem(zrodlo);
  }
  function pokazOdmowe(szczegoly, tekst) {
    var akapit = document.createElement("p");
    akapit.className = "komunikat komunikat-blad odmowa-serwera";
    akapit.setAttribute("role", "alert");
    akapit.textContent = tekst;
    var cel = szczegoly.target;
    if (cel && cel.hasAttribute && cel.hasAttribute("aria-live")) {
      cel.replaceChildren(akapit);
      return;
    }
    var zrodlo = szczegoly.requestConfig && szczegoly.requestConfig.elt;
    if (!zrodlo || !zrodlo.parentNode) return;
    usunOdmoweZaZrodlem(zrodlo);
    zrodlo.insertAdjacentElement("afterend", akapit);
  }
  function powodOdmowy(xhr) {
    if (xhr.status >= 500) {
      return "Serwer zgłosił błąd (" + xhr.status + "). Odśwież stronę i sprawdź, czy operacja została zapisana, "
        + "zanim ją powtórzysz.";
    }
    try {
      var powod = JSON.parse(xhr.responseText).detail;
      if (typeof powod === "string" && powod) return powod;
    } catch (_blad) { /* odpowiedź nie jest JSON-em: zostaje zdanie ogólne */ }
    return "Serwer odrzucił formularz (" + xhr.status + "). Sprawdź pola albo odśwież stronę.";
  }
  document.addEventListener("htmx:beforeSwap", function (e) {
    var szczegoly = e.detail;
    var kod = szczegoly.xhr.status;
    if (kod < 400) {
      zdejmijStaraOdmowe(szczegoly);
      return;
    }
    var html = (szczegoly.xhr.getResponseHeader("Content-Type") || "").indexOf("text/html") === 0;
    if (html && kod < 500 && szczegoly.target && !/<html[\s>]/i.test(szczegoly.xhr.responseText)) {
      zdejmijStaraOdmowe(szczegoly);
      szczegoly.shouldSwap = true;
      szczegoly.isError = false;
      return;
    }
    if (!szczegoly.shouldSwap) pokazOdmowe(szczegoly, powodOdmowy(szczegoly.xhr));
  });
  document.addEventListener("htmx:sendError", function (e) {
    pokazOdmowe(e.detail, "Brak połączenia z serwerem. Odśwież stronę i sprawdź, czy operacja została zapisana, "
      + "zanim ją powtórzysz.");
  });

  // Pisanie podtrzymuje sesję: zdarzenie input w formularzu z polem csrf zgłasza aktywność najwyżej co 5 minut.
  // Na stronach logowania nic się nie zgłasza: sesji tam jeszcze nie ma. Otwarcie strony niczego nie wysyła,
  // pierwsze zgłoszenie przychodzi po 5 minutach pisania. Nagłówek HX-Request sprawia, że wygasła sesja daje 401
  // z powodem, a nie przekierowanie na logowanie. Pól formularza nie ruszamy, więc wpisany tekst zostaje.
  // Pod formularzem pokazujemy odmowę tylko przy 401 i 403. Przy 5xx nie pokazujemy nic, a po błędzie sieci
  // nie ponawiamy wcześniej niż po 30 sekundach, żeby zerwane połączenie nie wysyłało żądania przy każdym znaku.
  var ODSTEP_ZGLOSZENIA_SESJI = 5 * 60 * 1000;
  var PONOWIENIE_PO_BLEDZIE_SIECI = 30 * 1000;
  var dopuszczalneZgloszenieSesji = Date.now() + ODSTEP_ZGLOSZENIA_SESJI;
  function naStronieLogowania() {
    return location.pathname.indexOf("/logowanie") === 0;
  }
  document.addEventListener("input", function (e) {
    if (naStronieLogowania()) return;
    var formularz = e.target && e.target.form;
    if (!formularz || !formularz.querySelector) return;
    var csrf = formularz.querySelector('input[name="csrf"]');
    if (!csrf) return;
    var teraz = Date.now();
    if (teraz < dopuszczalneZgloszenieSesji) return;
    dopuszczalneZgloszenieSesji = teraz + ODSTEP_ZGLOSZENIA_SESJI;
    fetch("/sesja/aktywna", {
      method: "POST",
      credentials: "same-origin",
      headers: { "HX-Request": "true", "Content-Type": "application/x-www-form-urlencoded" },
      body: "csrf=" + encodeURIComponent(csrf.value)
    }).then(function (odpowiedz) {
      if (odpowiedz.status !== 401 && odpowiedz.status !== 403) return;
      return odpowiedz.json().catch(function () { return {}; }).then(function (dane) {
        var powod = dane && typeof dane.detail === "string" && dane.detail
          ? dane.detail : "Serwer odrzucił formularz (" + odpowiedz.status + "). Odśwież stronę.";
        pokazOdmowe({ requestConfig: { elt: formularz } }, powod);
      });
    }).catch(function () {
      dopuszczalneZgloszenieSesji = Date.now() + PONOWIENIE_PO_BLEDZIE_SIECI;
    });
  });

  // Wejście z adresem #menu (np. po odświeżeniu) — ten sam stan co kliknięcie.
  if (location.hash === "#menu" && !window.matchMedia("(min-width: 768px)").matches) {
    history.replaceState(null, "", location.pathname + location.search);
    otworz(null);
  }
})();

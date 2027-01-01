// Pobranie pliku z okna idzie przez most pywebview. Strona oddaje plik, a okno pyta o miejsce zapisu
// i o otwarcie, bo tylko program zna koniec pobrania i ścieżkę pliku. Bez mostu, w przeglądarce,
// odnośnik i formularz działają jak zwykle.
(function () {
  "use strict";

  function naBase64(blob) {
    return new Promise(function (ok, bad) {
      var czytnik = new FileReader();
      czytnik.onload = function () {
        // Wynik to adres danych `data:...;base64,DANE`, a mostowi potrzeba samych DANYCH.
        var dane = String(czytnik.result).split(",", 2)[1];
        // Pusta treść to błąd odpowiedzi, a nie pusty plik do zapisania
        if (!dane) bad(new Error("serwer odpowiedział pustą treścią"));
        else ok(dane);
      };
      czytnik.onerror = function () {
        bad(czytnik.error);
      };
      czytnik.readAsDataURL(blob);
    });
  }

  // Most pywebview nie wystawia funkcji przez `window.pywebview.api`, bo pywebview tworzy je przez `new Function`,
  // a CSP strony tego zabrania. Wołamy więc to samo wejście, którego używa pywebview: `_jsApiCallback` z odpowiedzią
  // przez `_returnValuesCallbacks`. Bez generowanej funkcji.
  function zapiszPobranie(nazwa, dane) {
    var most = window.pywebview;
    var funkcja = "zapisz_pobranie";
    var id = (Math.random() + "").substring(2);
    if (!most._returnValuesCallbacks[funkcja]) most._returnValuesCallbacks[funkcja] = {};
    // Odpowiedź może nie wrócić: WebKitGTK przy CSP bez `unsafe-eval` odrzuca zwrot z programu. Zapis i pytanie
    // odbywają się po stronie programu, więc strona nie czeka. Wpis zwrotu zdejmujemy, gdy przyjdzie.
    most._returnValuesCallbacks[funkcja][id] = function () {
      delete most._returnValuesCallbacks[funkcja][id];
    };
    most._jsApiCallback(funkcja, [nazwa, dane], id);
    return Promise.resolve();
  }

  // Nazwa z datą idzie od serwera w Content-Disposition. Odnośnik z atrybutem download podaje nazwę ręcznie.
  function nazwaZNaglowka(odpowiedz) {
    var naglowek = odpowiedz.headers.get("Content-Disposition") || "";
    var zakodowana = /filename\*=UTF-8''([^;]+)/i.exec(naglowek);
    if (zakodowana) return decodeURIComponent(zakodowana[1]);
    var zwykla = /filename="([^"]+)"/i.exec(naglowek);
    return zwykla ? zwykla[1] : "";
  }

  function mostGotowy() {
    return !!window.pywebview && typeof window.pywebview._jsApiCallback === "function";
  }

  // Przekierowanie na logowanie przychodzi jako nieprzezroczysta odpowiedź bez treści, a strona HTML to nie plik.
  // Zapis takiej odpowiedzi dałby archiwum z logowaniem albo kody zapasowe w postaci strony.
  function jestPlikiem(odpowiedz) {
    var typ = (odpowiedz.headers.get("Content-Type") || "").toLowerCase();
    return odpowiedz.ok && typ.indexOf("text/html") !== 0;
  }

  // Awaria zostaje na ekranie i w konsoli. Nie wracamy do zwykłego pobierania, bo przy formularzu to drugi POST.
  function pokazAwarie(wezel, blad) {
    console.error(blad);
    var poprzednia = wezel.nextElementSibling;
    if (poprzednia && poprzednia.hasAttribute("data-awaria-pobrania")) poprzednia.remove();
    var komunikat = document.createElement("span");
    komunikat.className = "ton-blad";
    komunikat.setAttribute("role", "alert");
    komunikat.setAttribute("data-awaria-pobrania", "");
    komunikat.textContent = "Nie udało się zapisać pliku: " + (blad && blad.message ? blad.message : "nieznany błąd") + ".";
    wezel.insertAdjacentElement("afterend", komunikat);
  }

  // Odpowiedź, która nie jest plikiem, idzie do `naZwrot` (zwykła nawigacja albo wysyłka formularza).
  // Każda inna awaria (sieć, most, pusta treść, brak nazwy) zostaje na ekranie i nie uruchamia drugiej drogi.
  function pobierzPrzezMost(adres, opcje, nazwaReczna, wezel, naZwrot) {
    opcje.redirect = "manual";
    fetch(adres, opcje)
      .then(function (odpowiedz) {
        if (!jestPlikiem(odpowiedz)) {
          naZwrot();
          return null;
        }
        return odpowiedz
          .blob()
          .then(naBase64)
          .then(function (dane) {
            var nazwa = nazwaReczna || nazwaZNaglowka(odpowiedz);
            if (!nazwa) throw new Error("serwer nie podał nazwy pliku");
            return zapiszPobranie(nazwa, dane);
          });
      })
      .catch(function (blad) {
        pokazAwarie(wezel, blad);
      });
  }

  document.body.addEventListener("click", function (e) {
    var link = e.target.closest ? e.target.closest("a[data-pobranie]") : null;
    if (!link || !mostGotowy()) return;
    e.preventDefault();
    pobierzPrzezMost(link.href, { credentials: "same-origin" }, link.getAttribute("download"), link, function () {
      window.location.assign(link.href);
    });
  });

  // Formularz POST z polami (np. kody zapasowe) idzie tą samą drogą, z wysyłką i polami w treści.
  document.body.addEventListener("submit", function (e) {
    var formularz = e.target;
    if (!formularz.matches || !formularz.matches("form[data-pobranie]") || !mostGotowy()) return;
    e.preventDefault();
    pobierzPrzezMost(
      formularz.action,
      { method: "POST", body: new FormData(formularz), credentials: "same-origin" },
      "",
      formularz,
      function () {
        // Bez mostu formularz idzie zwykłym wysłaniem. Atrybut znika, więc drugi obieg nie wraca tutaj.
        formularz.removeAttribute("data-pobranie");
        formularz.submit();
      }
    );
  });
})();

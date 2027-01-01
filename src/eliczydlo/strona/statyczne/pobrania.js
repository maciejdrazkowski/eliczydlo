// Pobranie pliku z okna idzie przez most pywebview. Strona oddaje plik, a okno pyta o miejsce zapisu
// i o otwarcie, bo tylko program zna koniec pobrania i ścieżkę pliku. Bez mostu, w przeglądarce,
// link działa jak zwykle.
(function () {
  "use strict";

  function naBase64(blob) {
    return new Promise(function (ok, bad) {
      var czytnik = new FileReader();
      czytnik.onload = function () {
        // Wynik to adres danych `data:...;base64,DANE`, a mostowi potrzeba samych DANYCH.
        ok(String(czytnik.result).split(",", 2)[1] || "");
      };
      czytnik.onerror = function () {
        bad(czytnik.error);
      };
      czytnik.readAsDataURL(blob);
    });
  }

  // Nazwa z datą idzie od serwera w Content-Disposition. Odnośnik z atrybutem download podaje nazwę ręcznie.
  function nazwaZNaglowka(odpowiedz) {
    var naglowek = odpowiedz.headers.get("Content-Disposition") || "";
    var zakodowana = /filename\*=UTF-8''([^;]+)/i.exec(naglowek);
    if (zakodowana) return decodeURIComponent(zakodowana[1]);
    var zwykla = /filename="([^"]+)"/i.exec(naglowek);
    return zwykla ? zwykla[1] : "";
  }

  document.body.addEventListener("click", function (e) {
    var link = e.target.closest ? e.target.closest("a[data-pobranie]") : null;
    if (!link || !window.pywebview || !window.pywebview.api) return;
    e.preventDefault();
    // Pobranie idzie z ciasteczkiem sesji tej strony, więc zwykły fetch zna sesję, a most już nie.
    fetch(link.href, { credentials: "same-origin" })
      .then(function (odpowiedz) {
        if (!odpowiedz.ok) {
          // Odmowa ma własną stronę, więc zwykła nawigacja pokaże ją tak jak wszędzie.
          window.location.assign(link.href);
          return null;
        }
        return odpowiedz
          .blob()
          .then(naBase64)
          .then(function (dane) {
            var nazwa = link.getAttribute("download") || nazwaZNaglowka(odpowiedz) || "plik";
            return window.pywebview.api.zapisz_pobranie(nazwa, dane);
          });
      })
      .catch(function () {
        window.location.assign(link.href);
      });
  });
})();

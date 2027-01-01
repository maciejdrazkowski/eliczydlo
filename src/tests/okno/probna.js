// Skrypt strony próbnej. Ładuje się z pliku, bo CSP nie puszcza skryptów wpisanych w HTML.
// Każdy krok zapisuje swój wynik w obiekcie `wyniki`, a na końcu wysyła go do serwera.

htmx.config.includeIndicatorStyles = false;
htmx.config.allowEval = false;
htmx.config.allowScriptTags = false;

const wyniki = {
  wczytano: true,
  agent: navigator.userAgent,
  inline_uruchomiony: document.body.dataset.inline === "1",
};

function czekajNa(zdarzenie, ms) {
  return new Promise((ok) => {
    const minal = setTimeout(() => ok(false), ms);
    document.body.addEventListener(
      zdarzenie,
      () => {
        clearTimeout(minal);
        ok(true);
      },
      { once: true },
    );
  });
}

// Zapisuje na serwerze, na którym kroku stoi próba. Gdy okno się zawiesi, raport pokaże ten krok.
function krok(nazwa) {
  wyniki.krok = nazwa;
  return fetch("/postep", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(wyniki),
  }).catch(() => {});
}

// Tekst, który próba zapisuje przez most. Dane są fikcyjne.
const TEKST_PROBNY = "tekst probny bez danych\n";

// Wywołuje most tak, jak robi to pobrania.js (`_jsApiCallback` i `_returnValuesCallbacks`), z danymi w base64.
// Zwraca wartość odpowiedzi mostu, a gdy jej brak, tekst z powodem: `brak mostu`, `brak odpowiedzi` albo `blad`.
function wywolajMost(nazwa, dane, limitMs) {
  return new Promise((ok) => {
    const most = window.pywebview;
    if (!most || typeof most._jsApiCallback !== "function") return ok("brak mostu");
    const funkcja = "zapisz_pobranie";
    const id = (Math.random() + "").substring(2);
    const limitMostu = setTimeout(() => ok("brak odpowiedzi"), limitMs);
    most._returnValuesCallbacks[funkcja] = most._returnValuesCallbacks[funkcja] || {};
    most._returnValuesCallbacks[funkcja][id] = function (zwrot) {
      clearTimeout(limitMostu);
      delete most._returnValuesCallbacks[funkcja][id];
      ok(zwrot.isError ? "blad" : JSON.parse(zwrot.value));
    };
    most._jsApiCallback(funkcja, [nazwa, dane], id);
  });
}

// Nieprawidłowe base64: most odpowiada `false` i nie pyta o miejsce zapisu.
function mostBezOkna() {
  return wywolajMost("probka.txt", "!!!", 5000);
}

// Prawidłowe base64: most zapisuje plik w miejscu, które podaje okno zapisu, i odpowiada `true`.
function zapiszMostem() {
  return wywolajMost("probka.txt", btoa(TEKST_PROBNY), 20000);
}

async function scenariusz() {
  // Zaznaczanie tekstu: CSP nie może go wyłączyć.
  const tekst = document.getElementById("tekst");
  const zakres = document.createRange();
  zakres.selectNodeContents(tekst);
  const zaznaczenie = window.getSelection();
  zaznaczenie.removeAllRanges();
  zaznaczenie.addRange(zakres);
  wyniki.zaznaczono =
    zaznaczenie.toString() === "Zaznaczalny tekst" &&
    getComputedStyle(tekst).userSelect !== "none";
  zaznaczenie.removeAllRanges();

  // htmx podmienia fragment po kliknięciu.
  const podmiana = czekajNa("htmx:afterSettle", 10000);
  document.getElementById("hx").click();
  await podmiana;
  wyniki.podmieniono = document.querySelector("#wynik #podmieniono") !== null;

  // Wgrywanie pliku: plik z `abc` wkładamy do pola i wysyłamy formularz.
  const przelewanie = new DataTransfer();
  przelewanie.items.add(new File(["abc"], "abc.txt", { type: "text/plain" }));
  document.getElementById("plik").files = przelewanie.files;
  const odpowiedz = await fetch("/wyslij", {
    method: "POST",
    body: new FormData(document.getElementById("wyslij")),
  });
  wyniki.wyslano_status = odpowiedz.status;

  // Droga pobrań programu idzie przez most okna, a nie przez natywne `<a download>`. Okno zapisu otwiera się
  // modalnie (WebView2 i GTK), a na CI nikt go nie zamknie. Próba wywołuje więc most z nieprawidłowym base64:
  // most musi odpowiedzieć `false` bez pytania o miejsce zapisu. To sprawdza całą drogę: stronę, most i odpowiedź.
  await krok("most");
  wyniki.most_odpowiedz = await mostBezOkna();
  await krok("zapis");
  wyniki.zapisano_mostem = await zapiszMostem();
  await krok("strona");
  wyniki.strona_zostaje =
    location.pathname === "/" && document.getElementById("tekst") !== null;

  // Powiększanie (FG krok 1): skróty Ctrl+plus, Ctrl+minus, Ctrl+0 i kółko z Ctrl nie mogą być
  // odwołane przez skrypt strony. Zdarzenia syntetyczne niczego nie powiększają, więc to sprawdza
  // tylko blokady w stronie; samo powiększenie okna przyjmuje ręcznie próba w prawdziwym oknie.
  const powiekszanie = [
    new KeyboardEvent("keydown", { key: "+", ctrlKey: true, bubbles: true, cancelable: true }),
    new KeyboardEvent("keydown", { key: "-", ctrlKey: true, bubbles: true, cancelable: true }),
    new KeyboardEvent("keydown", { key: "0", ctrlKey: true, bubbles: true, cancelable: true }),
    new WheelEvent("wheel", { deltaY: -100, ctrlKey: true, bubbles: true, cancelable: true }),
  ];
  powiekszanie.forEach((zdarzenie) => document.body.dispatchEvent(zdarzenie));
  wyniki.powiekszanie_nieblokowane = powiekszanie.every((zdarzenie) => !zdarzenie.defaultPrevented);
}

// Wynik idzie do serwera dokładnie raz: po końcu scenariusza, po wyjątku albo po limicie czasu.
let wyslano = false;
function koniec() {
  if (wyslano) return;
  wyslano = true;
  return fetch("/koniec", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(wyniki),
  }).catch(() => {});
}

// Bez wyniku po 60 s strona zapisuje się z tym, co zdążyła sprawdzić, i raport podaje ostatni krok.
const limit = setTimeout(() => {
  wyniki.limit_czasu = true;
  koniec();
}, 60000);

// htmx wiąże `hx-post` dopiero po DOMContentLoaded. Ten skrypt ładuje się wcześniej (defer),
// więc bez czekania na `load` klik trafiłby w przycisk bez obsługi i podmiana nigdy by nie przyszła.
const start = () =>
  scenariusz()
    .catch((blad) => {
      wyniki.blad = String((blad && blad.message) || blad);
    })
    .finally(() => {
      clearTimeout(limit);
      koniec();
    });
if (document.readyState === "complete") start();
else window.addEventListener("load", start, { once: true });

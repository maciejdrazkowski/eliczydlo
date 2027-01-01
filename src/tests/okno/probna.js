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

function czekaj(ms) {
  return new Promise((ok) => setTimeout(ok, ms));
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

  // Pobieranie każdego typu pliku. Strona po każdym pobraniu ma zostać na ekranie.
  for (const ext of ["pdf", "xml", "txt", "png"]) {
    const a = document.createElement("a");
    a.href = `/pobranie/probka.${ext}`;
    a.download = `probka.${ext}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    await czekaj(1500);
  }
  wyniki.strona_zostaje =
    location.pathname === "/" && document.getElementById("tekst") !== null;

  await fetch("/koniec", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(wyniki),
  });
}

// Bez wyniku po 60 s strona się zapisuje z tym, co zdążyła sprawdzić.
const limit = setTimeout(() => {
  fetch("/koniec", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...wyniki, limit_czasu: true }),
  });
}, 60000);

scenariusz().finally(() => clearTimeout(limit));

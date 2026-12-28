# Pliki statyczne strony

## htmx.min.js — htmx 2.0.11 (kopia lokalna, bez CDN)

- Źródło: rejestr npm, tarball `https://registry.npmjs.org/htmx.org/-/htmx.org-2.0.11.tgz`, plik `package/dist/htmx.min.js`.
- Tarball sprawdzony wobec `dist.integrity` z `https://registry.npmjs.org/htmx.org/2.0.11`:
  `sha512-Thx/WtpeOQqSrqBCw/A1cwGJGg4UrVa3+sW0GmrM3p4gJgO89ecH4qtbnyzDDWFvBTqjnIMCgELTNt636dtamA==` (zgodne).
- Plik: 52182 bajty, SHA-256 `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717`
  Zgodność pilnuje `src/tests/web/test_statyki.py`.
- Konfiguracja w `<meta name="htmx-config">` (szablon `baza.html`): `includeIndicatorStyles:false` (bez wstrzykiwanego
  `<style>`), `allowEval:false`, `allowScriptTags:false` — CSP `default-src 'self'` bez `unsafe-inline`/`unsafe-eval`.
- Aktualizacja: nowy tarball, sprawdzenie `dist.integrity`, podmiana pliku i obu skrótów tutaj i w teście.

## passkey.js, styl.css

Własne pliki strony. `passkey.js` obsługuje WebAuthn (`navigator.credentials.create/get`) dla przycisków z atrybutem
`data-passkey`; skrypty inline są zakazane przez CSP, więc cała logika przeglądarki leży w plikach.

## ikony.svg, ui.js ( wyglądu)

- `ikony.svg` — arkusz `<symbol>` 24 × 24 (obrys), kształty według Lucide (licencja ISC, części z Feather — MIT);
  pełna nota licencyjna w nagłówku pliku. Użycie: `<svg class="ikona"><use href="/static/ikony.svg#nazwa"/></svg>`.
  Mapa ekran → ikona: `web/uklad.py`; komplet pilnuje `test_statyki.py`.
- `ui.js` — menu wysuwane na telefonie (bez skoku adresu, Escape, fokus) i automatyczne wysłanie formularzy GET
  z atrybutem `data-auto`, a po wysłaniu formularza z `data-nowy-token` nowy token operacji (wydruk bez odświeżania strony). Formularz wysyłki do celów z `data-nowy-token-po-konflikcie` dostaje nowy token dopiero po odpowiedzi 409 (token użyty przy innych danych). Bez skryptu menu działa przez `#menu` (`:target`), rok przez linki `?rok=`. Pisanie w formularzu (poza stronami logowania) zgłasza aktywność sesji co 5 minut (`POST /sesja/aktywna`). Odmowę pokazuje pod formularzem tylko przy 401 i 403; po błędzie sieci ponawia najwcześniej po 30 sekundach.

## (faktury, pulpit)

- `styl.css`: przełącznik radio `.wybor-segmenty` / `.segmenty-radio` (zamiast `<select>` o ≤ 6 opcjach; makro `wybor_segmentow`
  w `wspolne/makra.html`), zakładki z licznikami (`.zakladki .licznik`, makro `zakladki`), pozycje kreatora faktury.
- `ikony.svg`: `plus`, `w-lewo`, `usun`. `ui.js`: uzupełnianie nazwy nabywcy z `<datalist>` (`data-wypelnij`).
- `web/komponenty.py`: plakietki statusu w komórkach tabel i zakładki miesięcy liczone w Pythonie (reguła 16).

"""Sesja przy pisaniu: wygasła sesja nie kasuje formularza, a pisanie ją podtrzymuje.

Żądanie htmx (`HX-Request: true`) bez ważnej sesji dostaje 401 z powodem, który `ui.js` pokazuje pod formularzem;
bez nagłówka to przekierowanie na logowanie jak dotąd. Pisanie w formularzu zgłasza aktywność najwyżej co 5 minut
(`POST /sesja/aktywna`), a limit 12 h od logowania zostaje bez zmian. Skrypt `ui.js` sprawdzamy w Node, bo tylko
on pokazuje odmowę pod formularzem; bez Node test się pomija.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import eliczydlo.web
from tests.web.pomocnicze import zaloguj

NAGLOWEK_HTMX = {"HX-Request": "true"}
SESJA_WYGASLA = "Sesja wygasła. Nic nie zapisano. Zaloguj się w nowej karcie i wyślij formularz jeszcze raz."
STARY_FORMULARZ = "Formularz jest z poprzedniej sesji. Nic nie zapisano. Skopiuj wpisane dane i odśwież stronę."
UI_JS = Path(eliczydlo.web.__file__).parent / "static" / "ui.js"


def test_htmx_bez_sesji_dostaje_401_z_powodem_i_nic_nie_zapisuje(klient, baza_ksiegowa):
    przed = baza_ksiegowa.execute("SELECT count(*) FROM kolejka_zadan").fetchone()[0]
    odp = klient.post(
        "/zadania/biala-lista",
        data={"token_operacji": "t" * 24, "nip": "1234563218"},
        headers=NAGLOWEK_HTMX,
    )
    assert odp.status_code == 401
    assert odp.json() == {"detail": SESJA_WYGASLA}
    assert "location" not in odp.headers
    assert baza_ksiegowa.execute("SELECT count(*) FROM kolejka_zadan").fetchone()[0] == przed


def test_zwykle_zadanie_bez_sesji_idzie_na_logowanie(klient, baza_ksiegowa):
    odp = klient.post(
        "/zadania/biala-lista",
        data={"token_operacji": "t" * 24, "nip": "1234563218"},
    )
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"


def test_pisanie_podtrzymuje_sesje_a_karta_bez_ruchu_wygasa(klient, konto, zegar):
    # Logowanie 10:00. Zapisy w formularzu o 10:25 i 10:50 odnawiają bezczynność, więc o 11:15 strona działa.
    csrf = zaloguj(klient, zegar)
    for _ in range(2):
        zegar.przesun(minutes=25)
        assert klient.post("/sesja/aktywna", data={"csrf": csrf}).status_code == 204
    zegar.przesun(minutes=25)
    assert klient.get("/").status_code == 200


def test_podtrzymanie_nie_przedluza_sesji_ponad_12_godzin(klient, konto, zegar):
    csrf = zaloguj(klient, zegar)
    # Zapisy co 25 minut od 10:25 do 21:40 trzymają sesję, ale limit 12 h od logowania (22:00) zostaje.
    for _ in range(28):
        zegar.przesun(minutes=25)
        assert klient.post("/sesja/aktywna", data={"csrf": csrf}).status_code == 204
    zegar.przesun(minutes=21)  # 22:01
    odp = klient.post("/sesja/aktywna", data={"csrf": csrf})
    assert odp.status_code == 303 and odp.headers["location"] == "/logowanie"
    assert klient.get("/").status_code == 303


def test_aktywnosc_bez_csrf_to_403(klient, konto, zegar):
    zaloguj(klient, zegar)
    assert klient.post("/sesja/aktywna").status_code == 403


def test_stary_formularz_po_ponownym_logowaniu_dostaje_jasna_odmowe(klient, konto, zegar):
    stary = zaloguj(klient, zegar)
    # Druga karta loguje się już w nowym oknie TOTP (kod z tej samej chwili jest zużyty), a nowa sesja ma inny token.
    klient.cookies.clear()
    zegar.przesun(seconds=30)
    zaloguj(klient, zegar)
    odp = klient.post("/sesja/aktywna", data={"csrf": stary})
    assert odp.status_code == 403
    assert odp.json() == {"detail": STARY_FORMULARZ}


_SKRYPT_UI = r"""
const fs = require("fs"), vm = require("vm");
const zdarzenia = {};
let teraz = 0;
let odpowiedz = null;
const wyslane = [];

function element() {
  return {
    attrs: {}, className: "", textContent: "", value: "", parentNode: {}, nextElementSibling: null,
    pola: {}, po: null,
    classList: { contains() { return false; }, add() {}, remove() {}, toggle() {} },
    setAttribute(k, v) { this.attrs[k] = v; },
    hasAttribute(k) { return k in this.attrs; },
    replaceChildren(x) { this.dziecko = x; },
    insertAdjacentElement(pozycja, x) { this.po = x; },
    querySelector(sel) { return this.pola[sel] || null; },
  };
}
const doc = {
  addEventListener(nazwa, f) { (zdarzenia[nazwa] = zdarzenia[nazwa] || []).push(f); },
  createElement: element,
  querySelectorAll: () => [],
  querySelector: () => null,
  getElementById: () => null,
  documentElement: element(),
  body: element(),
};
const fetch = (url, opcje) => { wyslane.push({ url, opcje }); return Promise.resolve(odpowiedz); };
const FakeDate = { now: () => teraz };
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
  document: doc,
  window: { matchMedia: () => ({ matches: true }), addEventListener() {} },
  location: { hash: "" },
  history: {},
  Date: FakeDate,
  fetch,
  setTimeout,
  console,
});

const csrf = element();
csrf.value = "TOKEN-SESJI";
const formularz = element();
formularz.pola['input[name="csrf"]'] = csrf;
const pole = element();
pole.form = formularz;
pole.value = "wpisane dane";
function pisz() { (zdarzenia.input || []).forEach((f) => f({ target: pole })); }
async function czekaj() { await new Promise((r) => setTimeout(r, 0)); }

const wynik = {};
(async () => {
  // Otwarcie strony (czas 0) niczego nie wysyła.
  wynik.przedProgiem = (teraz = 4 * 60000, pisz(), await czekaj(), wyslane.length);
  odpowiedz = { ok: false, status: 401, json: () => Promise.resolve({ detail: process.argv[3] }) };
  wynik.naProgu = (teraz = 5 * 60000, pisz(), await czekaj(), wyslane.length);
  wynik.zadanie = wyslane[0];
  wynik.pokazany = formularz.po ? formularz.po.textContent : null;
  wynik.polePoOdmowie = pole.value;
  wynik.zaCzescia = (teraz = 6 * 60000, pisz(), await czekaj(), wyslane.length);
  wynik.nastepnyProg = (teraz = 10 * 60000, pisz(), await czekaj(), wyslane.length);
  console.log(JSON.stringify(wynik));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="test wymaga Node.js")
def test_ui_js_zglasza_aktywnosc_co_5_minut_i_pokazuje_odmowe_pod_formularzem(tmp_path: Path):
    skrypt = tmp_path / "ui_sesja.js"
    skrypt.write_text(_SKRYPT_UI, encoding="utf-8")
    bieg = subprocess.run(
        ["node", str(skrypt), str(UI_JS), SESJA_WYGASLA],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    wynik = json.loads(bieg.stdout)
    # Otwarcie strony i pisanie przed 5 minutami nie wysyła nic.
    assert wynik["przedProgiem"] == 0
    # Po 5 minutach jedno zgłoszenie: POST z nagłówkiem htmx (inaczej wygasła sesja dałaby przekierowanie)
    # i tokenem csrf z tego formularza.
    assert wynik["naProgu"] == 1
    zadanie = wynik["zadanie"]
    assert zadanie["url"] == "/sesja/aktywna"
    assert zadanie["opcje"]["method"] == "POST"
    assert zadanie["opcje"]["headers"]["HX-Request"] == "true"
    assert zadanie["opcje"]["body"] == "csrf=TOKEN-SESJI"
    # Odmowa 401 stoi pod formularzem tym samym zdaniem, a wpisany tekst zostaje.
    assert wynik["pokazany"] == SESJA_WYGASLA
    assert wynik["polePoOdmowie"] == "wpisane dane"
    # Kolejne pisanie w ciągu 5 minut nie wysyła, a po następnych 5 minutach wysyła ponownie.
    assert wynik["zaCzescia"] == 1
    assert wynik["nastepnyProg"] == 2

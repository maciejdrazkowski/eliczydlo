"""Sesja przy pisaniu: wygasła sesja nie kasuje formularza, a pisanie ją podtrzymuje.

Żądanie htmx bez ważnej sesji dostaje 401 z powodem. Przy POST zdanie mówi, że nic nie zapisano. Przy GET odpytania
stanu zadania mówi, żeby sprawdzić stan przed ponownym zleceniem. Bez nagłówka to przekierowanie na logowanie.
`ui.js` zgłasza aktywność najwyżej co 5 minut pisania, poza stronami logowania, i pokazuje odmowę tylko przy 401 i 403.
Skrypt `ui.js` sprawdzamy w Node, bo tylko on pokazuje odmowę pod formularzem; bez Node te testy się pomijają.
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
SESJA_WYGASLA_ZAPIS = "Sesja wygasła. Nic nie zapisano. Zaloguj się w nowej karcie, skopiuj wpisane dane, odśwież tę stronę i wyślij formularz."
SESJA_WYGASLA_ODPYTANIE = "Sesja wygasła. Zaloguj się w nowej karcie i sprawdź stan zadania, zanim zlecisz je ponownie."
STARY_FORMULARZ = "Formularz jest z poprzedniej sesji. Nic nie zapisano. Skopiuj wpisane dane i odśwież stronę."
UI_JS = Path(eliczydlo.web.__file__).parent / "static" / "ui.js"
MINUTA = 60_000

NODE = pytest.mark.skipif(shutil.which("node") is None, reason="test wymaga Node.js")


def test_htmx_bez_sesji_dostaje_401_z_powodem_i_nic_nie_zapisuje(klient, baza_ksiegowa):
    przed = baza_ksiegowa.execute("SELECT count(*) FROM kolejka_zadan").fetchone()[0]
    odp = klient.post(
        "/zadania/biala-lista",
        data={"token_operacji": "t" * 24, "nip": "1234563218"},
        headers=NAGLOWEK_HTMX,
    )
    assert odp.status_code == 401
    assert odp.json() == {"detail": SESJA_WYGASLA_ZAPIS}
    assert "location" not in odp.headers
    assert baza_ksiegowa.execute("SELECT count(*) FROM kolejka_zadan").fetchone()[0] == przed


def test_htmx_odpytanie_zadania_bez_sesji_dostaje_401_bez_zdania_o_zapisie(klient):
    odp = klient.get("/zadania/" + "a" * 43, headers=NAGLOWEK_HTMX)
    assert odp.status_code == 401
    assert odp.json() == {"detail": SESJA_WYGASLA_ODPYTANIE}
    assert "Nic nie zapisano" not in odp.json()["detail"]


def test_zwykle_zadanie_bez_sesji_idzie_na_logowanie(klient):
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
    # Druga karta loguje się w nowym oknie TOTP (kod z tej samej chwili jest zużyty), a nowa sesja ma inny token.
    klient.cookies.clear()
    zegar.przesun(seconds=30)
    zaloguj(klient, zegar)
    odp = klient.post("/sesja/aktywna", data={"csrf": stary})
    assert odp.status_code == 403
    assert odp.json() == {"detail": STARY_FORMULARZ}


_SKRYPT_UI = r"""
const fs = require("fs"), vm = require("vm");
const sc = JSON.parse(process.argv[3]);
const zdarzenia = {};
const pokazane = [];
const wyslane = [];
const odpowiedzi = sc.odpowiedzi.slice();
let teraz = 0;

function element() {
  return {
    attrs: {}, className: "", textContent: "", value: "", parentNode: {}, nextElementSibling: null,
    pola: {}, po: null,
    classList: { contains() { return false; }, add() {}, remove() {}, toggle() {} },
    setAttribute(k, v) { this.attrs[k] = v; },
    hasAttribute(k) { return k in this.attrs; },
    replaceChildren() {},
    insertAdjacentElement(pozycja, x) { this.po = x; pokazane.push(x.textContent); },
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
function fetch(url, opcje) {
  wyslane.push({ url, opcje });
  const o = odpowiedzi.shift();
  if (o === undefined || o.siec) return Promise.reject(new Error("brak połączenia"));
  return Promise.resolve({
    ok: o.status >= 200 && o.status < 300,
    status: o.status,
    json: () => (o.json === undefined ? Promise.reject(new Error("nie JSON")) : Promise.resolve(o.json)),
  });
}
const formularz = element();
const csrf = element();
csrf.value = sc.csrf;
formularz.pola['input[name="csrf"]'] = csrf;
const pole = element();
pole.form = formularz;
pole.value = "wpisane dane";
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
  document: doc,
  window: { matchMedia: () => ({ matches: true }), addEventListener() {} },
  location: { hash: "", pathname: sc.sciezka },
  history: {},
  Date: { now: () => teraz },
  fetch,
  setTimeout,
  console,
});
const tick = () => new Promise((r) => setTimeout(r, 0));
(async () => {
  const kroki = [];
  for (const krok of sc.kroki) {
    teraz = krok;
    (zdarzenia.input || []).forEach((f) => f({ target: pole }));
    await tick();
    kroki.push({ zapytania: wyslane.length, pokazane: pokazane.length });
  }
  console.log(JSON.stringify({
    kroki,
    wyslane: wyslane.map((w) => ({ url: w.url, metoda: w.opcje.method, naglowki: w.opcje.headers, cialo: w.opcje.body })),
    pokazane,
    wartoscPola: pole.value,
  }));
})();
"""


def _uruchom_ui(tmp_path: Path, kroki: list[int], odpowiedzi: list[dict], *, sciezka: str = "/") -> dict:
    """Pisze do formularza w kolejnych chwilach (ms od startu), zwraca zapytania i odmowy pokazane po każdym kroku."""
    skrypt = tmp_path / "ui_sesja.js"
    skrypt.write_text(_SKRYPT_UI, encoding="utf-8")
    scenariusz = {"sciezka": sciezka, "csrf": "TOKEN-SESJI", "kroki": kroki, "odpowiedzi": odpowiedzi}
    bieg = subprocess.run(
        ["node", str(skrypt), str(UI_JS), json.dumps(scenariusz, ensure_ascii=False)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    return json.loads(bieg.stdout)


@NODE
def test_ui_js_zglasza_aktywnosc_co_5_minut_i_pokazuje_odmowe_401(tmp_path: Path):
    wynik = _uruchom_ui(
        tmp_path,
        kroki=[4 * MINUTA, 5 * MINUTA, 5 * MINUTA + 30_000, 10 * MINUTA],
        odpowiedzi=[{"status": 401, "json": {"detail": SESJA_WYGASLA_ZAPIS}}, {"status": 200, "json": {}}],
    )
    # Pierwsze zgłoszenie dopiero po 5 minutach, drugie po następnych 5 minutach od pierwszego.
    assert [k["zapytania"] for k in wynik["kroki"]] == [0, 1, 1, 2]
    zadanie = wynik["wyslane"][0]
    assert zadanie["url"] == "/sesja/aktywna"
    assert zadanie["metoda"] == "POST"
    assert zadanie["naglowki"]["HX-Request"] == "true"
    assert zadanie["cialo"] == "csrf=TOKEN-SESJI"
    # Odmowa 401 stoi pod formularzem, a wpisany tekst zostaje.
    assert wynik["pokazane"] == [SESJA_WYGASLA_ZAPIS]
    assert wynik["wartoscPola"] == "wpisane dane"


@NODE
@pytest.mark.parametrize(
    ("odpowiedz", "oczekiwane"),
    [
        ({"status": 401, "json": {"detail": SESJA_WYGASLA_ZAPIS}}, [SESJA_WYGASLA_ZAPIS]),
        ({"status": 403, "json": {"detail": STARY_FORMULARZ}}, [STARY_FORMULARZ]),
        ({"status": 500}, []),
    ],
    ids=["401-pokazuje-powod", "403-pokazuje-powod", "5xx-nic-nie-pokazuje"],
)
def test_ui_js_pokazuje_odmowe_tylko_przy_401_i_403(tmp_path: Path, odpowiedz: dict, oczekiwane: list[str]):
    wynik = _uruchom_ui(tmp_path, kroki=[5 * MINUTA], odpowiedzi=[odpowiedz])
    assert wynik["kroki"][0]["zapytania"] == 1
    assert wynik["pokazane"] == oczekiwane
    assert wynik["wartoscPola"] == "wpisane dane"


@NODE
def test_ui_js_po_bledzie_sieci_ponawia_najwczesniej_po_30_s_bez_komunikatu(tmp_path: Path):
    wynik = _uruchom_ui(
        tmp_path,
        kroki=[5 * MINUTA, 5 * MINUTA + 29_000, 5 * MINUTA + 30_000],
        odpowiedzi=[{"siec": True}, {"status": 200, "json": {}}],
    )
    assert [k["zapytania"] for k in wynik["kroki"]] == [1, 1, 2]
    assert wynik["pokazane"] == []


@NODE
@pytest.mark.parametrize(
    "sciezka",
    [
        "/logowanie",
        "/logowanie/drugi-skladnik",
        "/logowanie/link/" + "a" * 43,
        "/logowanie/rejestracja",
    ],
    ids=["logowanie-html", "drugi-skladnik-html", "link-html", "rejestracja-html"],
)
def test_ui_js_na_stronach_logowania_nie_podtrzymuje_sesji(tmp_path: Path, sciezka: str):
    wynik = _uruchom_ui(
        tmp_path,
        kroki=[0, 5 * MINUTA, 10 * MINUTA, 15 * MINUTA],
        odpowiedzi=[],
        sciezka=sciezka,
    )
    assert [k["zapytania"] for k in wynik["kroki"]] == [0, 0, 0, 0]
    assert wynik["pokazane"] == []

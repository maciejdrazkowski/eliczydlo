"""Asercje dla przykładów, które dotąd sprawdzał tylko kod bez przeglądarki.

Każdy test to jeden punkt „Przykłady”, przy którym brakowało asercji na HTML, CSS albo JS.
Zachowań wymagających przeglądarki (fokus, zegar, klawisze) pilnuje `test_przegladarka_wyglad.py`.
"""

from __future__ import annotations

import re
from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import eliczydlo.strona as strona
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Brak,
    Czynnosc,
    Grupa,
    Kolumna,
    Komorka,
    Komunikat,
    Pole,
    Pusto,
    Rama,
    RodzajCzynnosci,
    RodzajPola,
    StanWysylki,
    Tabela,
    TabelaPol,
    Ton,
    Wiersz,
    WierszPol,
    Zgoda,
)
from eliczydlo.strona.wzornik import strony

STRONA = Path(strona.__file__).parent
SZABLONY = STRONA / "szablony"
STATYCZNE = STRONA / "statyczne"


def _makro(nazwa: str, argumenty: str, **kontekst: Any) -> str:
    szablon = '{% from "skladniki.html" import ' + nazwa + " with context %}{{ " + nazwa + "(" + argumenty + ") }}"
    return zbuduj_srodowisko(lambda: "token-testowy").from_string(szablon).render(rama=Rama(), **kontekst)


def _baza(rama: Rama) -> str:
    return zbuduj_srodowisko(lambda: "token-testowy").get_template("baza.html").render(rama=rama)


def _czytaj(sciezka: Path) -> str:
    return sciezka.read_text(encoding="utf-8")


def test_formularz_szukania_to_zwykly_get_bez_skryptu() -> None:
    html = _baza(Rama(znajdz="/znajdz"))
    poczatek = html.index('<form class="rama-znajdz"')
    formularz = html[poczatek : html.index("</form>", poczatek)]
    assert 'method="get" action="/znajdz" role="search"' in formularz
    assert 'name="szukaj"' in formularz
    assert "hx-" not in formularz
    assert "onsubmit" not in formularz


def test_pusta_rama_nie_rysuje_firmy_okresu_ani_menu() -> None:
    html = _baza(Rama())
    assert 'class="rama-firma"' not in html
    assert 'class="rama-okres"' not in html
    assert "menu-grupa" not in html


def test_150_wierszy_daje_100_na_liscie_i_liczbe_grupy_150() -> None:
    wiersze = tuple(
        Wiersz(id=str(nr), adres=f"/pozycja/{nr}", komorki=(Komorka(tekst=f"Pozycja {nr}"),), grupa="nie")
        for nr in range(100)
    )
    tabela = Tabela(
        id="t",
        podpis="Lista",
        kolumny=(Kolumna(klucz="nazwa", naglowek="Nazwa"),),
        wiersze=wiersze,
        pusto=Pusto(zdanie="Brak pozycji."),
        grupy=(Grupa(klucz="nie", nazwa="Niezapłacone", liczba=150),),
        nastepne="/lista?strona=2",
    )
    html = _makro("tabela", "t", t=tabela)
    # Jeden nagłówek i sto wierszy, bo lista przycięta do stu
    assert html.count("<tr") == 101
    assert '<span class="liczba">150</span>' in html
    assert "Pokaż następne wiersze" in html


def test_zestawienie_przewija_sie_w_swoim_obszarze() -> None:
    css = _czytaj(STATYCZNE / "skladniki.css")
    assert re.search(r"\.przewijanie \{\s*overflow-x: auto;", css) is not None


def test_ctrl_k_sprawdza_sie_przed_polem_znajdz_na_dokumencie() -> None:
    js = _czytaj(STATYCZNE / "klawisze.js")
    assert 'document.addEventListener("keydown"' in js
    assert js.index('e.key.toLowerCase() === "k"') < js.index("if (cel === poleZnajdz())")


def test_kalendarz_bierze_miesiac_z_meta_a_bez_niego_z_dzisiaj() -> None:
    js = _czytaj(STATYCZNE / "kalendarz.js")
    assert 'meta[name="kalendarz-miesiac"]' in js
    assert "dzisiaj()" in js
    assert '<meta name="kalendarz-miesiac" content="">' in _baza(Rama())


def test_przy_miesiacu_2026_11_puste_pole_daty_zostaje_puste() -> None:
    html = _baza(Rama(adres_okresow="/okres?miesiac=2026-11"))
    assert '<meta name="kalendarz-miesiac" content="2026-11">' in html
    pole = _makro("pole", "p", p=Pole(klucz="data", etykieta="Data", rodzaj=RodzajPola.DATA))
    assert 'id="p-data" name="data" value=""' in pole
    assert "data-kalendarz" in pole


def test_braki_odsylaja_do_pola_o_tym_samym_id() -> None:
    braki = _makro("braki", "b", b=(Brak(etykieta="Data sprzedaży", klucz="sprzedaz.data"),))
    assert 'href="#p-sprzedaz-data"' in braki
    pole = _makro("pole", "p", p=Pole(klucz="sprzedaz.data", etykieta="Data sprzedaży", rodzaj=RodzajPola.DATA))
    assert 'id="p-sprzedaz-data"' in pole


def test_zmiana_ceny_odswieza_tylko_podsumowanie() -> None:
    pole = _makro(
        "pole",
        "p, przelicz",
        p=Pole(klucz="pozycje.0.cena", etykieta="Cena", rodzaj=RodzajPola.KWOTA),
        przelicz="/przelicz",
    )
    assert 'hx-target="#podsumowanie"' in pole
    assert 'hx-select="#podsumowanie"' in pole
    assert "formularz-czesci" not in pole


def test_enter_w_polu_ceny_trafia_w_ukryty_przycisk_zamiast_dodaj() -> None:
    wiersze = tuple(
        WierszPol(pola=(Pole(klucz=f"pozycje.{nr}.cena", etykieta="Cena", rodzaj=RodzajPola.KWOTA),))
        for nr in range(2)
    )
    tabela = TabelaPol(klucz="pozycje", tytul="Pozycje", wiersze=wiersze, dodaj="dodaj:pozycje")
    html = _makro("tabela_pol", "t, przelicz", t=tabela, przelicz="/przelicz")
    # Pierwszy przycisk formularza przejmuje Enter, więc musi być wyłączony i przed wierszami
    assert html.index('<button type="submit" disabled hidden></button>') < html.index('class="pola-wiersza"')


def test_409_zostawia_formularz_i_pokazuje_co_dalej() -> None:
    html = _baza(Rama())
    assert (
        '{"code":"[45]..","swap":true,"error":true,"target":"#komunikat","select":"#komunikat","swapOverride":"outerHTML"}'
        in html
    )
    komunikat = _makro(
        "komunikat",
        "k",
        k=Komunikat(ton=Ton.BLAD, co_sie_stalo="Ktoś zmienił fakturę.", co_dalej="Odśwież stronę."),
    )
    assert "Odśwież stronę." in komunikat


def test_502_bez_komunikatu_pokazuje_tekst_z_szablonu() -> None:
    js = _czytaj(STATYCZNE / "odpowiedzi.js")
    assert 'htmx:beforeSwap' in js
    assert 'brak-polaczenia' in js
    assert '<template id="brak-polaczenia">' in _baza(Rama())
    assert "Brak połączenia z programem." in _baza(Rama())


def test_pobranie_nie_uzywa_htmx_a_plik_zapisuje_przez_blob() -> None:
    html = _makro(
        "czynnosci",
        "c",
        c=(Czynnosc(etykieta="Pobierz", adres="/pobierz", rodzaj=RodzajCzynnosci.POBRANIE),),
    )
    assert 'method="post" action="/pobierz"' in html
    assert "hx-" not in html
    pobrania = _czytaj(STATYCZNE / "pobrania.js")
    assert "Content-Disposition" in pobrania
    assert "blob" in pobrania


def test_druk_otwiera_drukowanie_bez_formularza() -> None:
    html = _makro("czynnosci", "c", c=(Czynnosc(etykieta="Drukuj", adres="", rodzaj=RodzajCzynnosci.DRUK),))
    assert "data-drukuj" in html
    assert "<form" not in html
    assert "window.print()" in _czytaj(STATYCZNE / "odpowiedzi.js")


def _wyliczenia(dana: object, zebrane: set[Enum]) -> None:
    if isinstance(dana, Enum):
        zebrane.add(dana)
    elif isinstance(dana, (tuple, list)):
        for element in dana:
            _wyliczenia(element, zebrane)
    elif is_dataclass(dana) and not isinstance(dana, type):
        for pole in fields(dana):
            _wyliczenia(getattr(dana, pole.name), zebrane)


def test_wzornik_ma_strone_dla_kazdego_stanu_wyliczenia() -> None:
    # Każdy stan (rodzaj czynności, ton, zgoda, stan wysyłki, rodzaj pola) musi wystąpić na którejś stronie wzornika
    zebrane: set[Enum] = set()
    for _, _, dane in strony():
        _wyliczenia(dane, zebrane)
    for typ in (RodzajCzynnosci, Ton, Zgoda, StanWysylki, RodzajPola):
        brakujace = set(typ) - {stan for stan in zebrane if isinstance(stan, typ)}
        assert brakujace == set(), f"{typ.__name__} bez strony wzornika: {sorted(m.name for m in brakujace)}"


def test_trzy_szablony_z_kontraktu_maja_ten_sam_tekst_tresci() -> None:
    zakupy = _czytaj(SZABLONY / "wzornik" / "zakupy.html")
    assert '{% block tresc %}{{ naglowek("Zakupy", e.zdanie, e.dodaj) }}{{ tabela(e.lista) }}{% endblock %}' in zakupy
    faktura = _czytaj(SZABLONY / "wzornik" / "nowa_faktura.html")
    assert '{% block tresc %}{{ naglowek("Nowa faktura", e.zdanie) }}{{ formularz(e.faktura) }}{% endblock %}' in faktura
    assert "{% block panel %}{{ podsumowanie(e.razem) }}{% endblock %}" in faktura
    assert "{% block pasek %}{{ pasek(e.dzialania) }}{% endblock %}" in faktura
    wynik = _czytaj(SZABLONY / "wynik_wysylki.html")
    assert '{% block tresc %}{{ naglowek(e.tytul, "") }}{{ wynik_wysylki(e.wynik) }}{% endblock %}' in wynik


def test_fokus_ma_zapas_na_rame_w_css() -> None:
    css = _czytaj(STATYCZNE / "uklad.css")
    assert re.search(r":focus \{\s*scroll-margin-top: calc\(var\(--o7\) \+ var\(--o1\)\);", css) is not None


def test_telefon_zaczyna_sie_ponizej_900_px() -> None:
    css = _czytaj(STATYCZNE / "uklad.css")
    assert "@media (max-width: 899px)" in css
    assert "@media (min-width: 900px)" in css


def test_dolny_pasek_telefonu_nie_zaslania_tresci_ani_paska_dzialan() -> None:
    css = _czytaj(STATYCZNE / "uklad.css")
    telefon = css[css.index("@media (max-width: 899px)") :]
    # Menu przyklejone do dołu, treść kończy się nad nim, a pasek czynności stoi nad menu
    assert re.search(r"\.menu \{\s*position: fixed;\s*left: 0;\s*right: 0;\s*bottom: 0;", telefon) is not None
    assert re.search(r"body \{\s*padding-bottom: calc\(62px \+ env\(safe-area-inset-bottom\)\);", telefon) is not None
    assert re.search(r"#pasek \{\s*bottom: calc\(62px \+ env\(safe-area-inset-bottom\)\);", telefon) is not None
    assert re.search(r"html \{\s*scroll-padding-bottom: 118px;", telefon) is not None


def test_wyglad_uklad_bez_koloru_na_sztywno_i_z_jednym_cieniem() -> None:
    css = _czytaj(STATYCZNE / "uklad.css")
    assert re.search(r"#[0-9a-fA-F]{3}\b|#[0-9a-fA-F]{6}\b", css) is None
    assert "rgb" not in css
    assert "gradient(" not in css
    sceny = [m.group(1).strip() for m in re.finditer(r"box-shadow:\s*([^;]+);", css)]
    assert sceny == ["var(--cien-papieru)"] * len(sceny)
    assert sceny, "okno musi mieć swój cień papieru"


"""Punkty, których HTML sam nie pokaże: szerokość, przewijanie, fokus, klawisze, zegar htmx i odpowiedzi.

Biegną w prawdziwym Chromium wskazanym zmienną `CHROMIUM`. Bez niej pomijają się z powodem,
więc bieg bez przeglądarki tych punktów nie dowodzi. Każdy test składa własną stronę z makr
`skladniki.html` i podaje ją przez lokalny serwer `Serwer`. Nic tu nie zależy od zegara ściennego:
czas htmx przesuwa `__przesun`, a czekanie liczy zegar monotoniczny.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import eliczydlo.strona as strona
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Formularz,
    Kolumna,
    Komorka,
    Komunikat,
    Para,
    Pole,
    Podsumowanie,
    PasekDzialan,
    Potwierdzenie,
    PozycjaMenu,
    Pusto,
    Rama,
    RodzajCzynnosci,
    RodzajKolumny,
    RodzajPola,
    Sekcja,
    Tabela,
    TabelaPol,
    Ton,
    Wiersz,
    WierszPol,
    Zgoda,
    ZgodyTabeli,
)
from tests.strona.przegladarka import CTRL, Przegladarka, Serwer, czekaj

STATYCZNE = Path(strona.__file__).parent / "statyczne"
CHROMIUM = os.environ.get("CHROMIUM", "")

pytestmark = pytest.mark.skipif(
    not CHROMIUM or not Path(CHROMIUM).exists(),
    reason="brak Chromium w zmiennej CHROMIUM; te punkty biegną w jobie z przeglądarką",
)

RAMA = Rama(
    firma="Firma testowa",
    adres_firm="/firmy",
    okres="Styczeń 2027",
    adres_okresow="/okres?miesiac=2027-01",
    znajdz="/znajdz",
)

# Układ z działami na górnym pasku, jak w programie: rama jest wtedy wyższa, więc pomiar na 1280 × 860 musi ją mieć
RAMA_Z_DZIALAMI = Rama(
    firma="Firma testowa",
    adres_firm="/firmy",
    okres="Styczeń 2027",
    adres_okresow="/okres?miesiac=2027-01",
    znajdz="/znajdz",
    dzialy=(
        PozycjaMenu(etykieta="Dziś", adres="/", aktywna=True, ikona="dzis"),
        PozycjaMenu(etykieta="Sprzedaż", adres="/sprzedaz", ikona="sprzedaz"),
        PozycjaMenu(etykieta="Zakupy", adres="/zakupy", czeka="2", ikona="zakupy"),
        PozycjaMenu(etykieta="Rozliczenie", adres="/rozliczenie", ikona="rozliczenie"),
        PozycjaMenu(etykieta="Doradca", adres="/doradca", ikona="doradca"),
    ),
)

# Zegar dla htmx: htmx przy `throttle` woła `window.setTimeout` w chwili zdarzenia, więc podmiana działa.
# `__przesun(ms)` uruchamia zadania, których termin minął, w kolejności terminów.
ZEGAR_WIRTUALNY = """(() => {
    let teraz = 0;
    const zadania = [];
    window.setTimeout = (fn, ms) => { zadania.push({ t: teraz + ms, fn }); return zadania.length; };
    window.clearTimeout = () => {};
    window.__przesun = (ms) => {
        const koniec = teraz + ms;
        for (;;) {
            let i = -1;
            for (let k = 0; k < zadania.length; k++) {
                if (zadania[k].t <= koniec && (i < 0 || zadania[k].t < zadania[i].t)) i = k;
            }
            if (i < 0) break;
            const [z] = zadania.splice(i, 1);
            teraz = z.t;
            z.fn();
        }
        teraz = koniec;
    };
})();"""

# Klik w odsyłacz nie nawiguje, a adres zostaje zapisany do sprawdzenia
REJESTR_KLIKNIEC = """(() => {
    window.__klikniete = [];
    document.addEventListener('click', (e) => {
        const a = e.target.closest('a');
        if (a) { e.preventDefault(); window.__klikniete.push(a.getAttribute('href')); }
    }, true);
})();"""

# Przechwytuje wysyłkę formularza, zanim htmx ją zobaczy, i zapisuje id formularza
REJESTR_WYSYLEK = """(() => {
    window.__wyslano = [];
    window.addEventListener('submit', (e) => {
        e.preventDefault();
        e.stopImmediatePropagation();
        window.__wyslano.push(e.target.id || e.target.action);
    }, true);
})();"""


# Atrapa mostu pywebview: zapis zostaje w sessionStorage, bo przejście na inną stronę go nie kasuje
ATRAPA_MOSTU = """(() => {
    window.pywebview = {
        _returnValuesCallbacks: {},
        _jsApiCallback: (funkcja) => sessionStorage.setItem('most', funkcja),
    };
})();"""

# Znacznik znika przy każdym przejściu na inny adres, więc jego obecność dowodzi, że strona nie nawigowała
ZNACZNIK = "window.__znacznik = 'ta-strona';"


@pytest.fixture
def serwer(tmp_path: Path) -> Iterator[Serwer]:
    katalog = tmp_path / "www"
    katalog.mkdir()
    (katalog / "statyczne").symlink_to(STATYCZNE)
    srv = Serwer(katalog)
    yield srv
    srv.zamknij()


@pytest.fixture
def przegladarka(tmp_path: Path) -> Iterator[Przegladarka]:
    profil = tmp_path / "profil"
    profil.mkdir()
    przegl = Przegladarka(CHROMIUM, profil)
    yield przegl
    przegl.zamknij()


def _renderuj(tresc: str, *, panel: str = "", dolny: str = "", rama: Rama = RAMA, **kontekst: Any) -> str:
    szablon = (
        '{% extends "baza.html" %}'
        '{% from "skladniki.html" import naglowek, tabela, formularz, pasek, potwierdzenie, czynnosci, '
        "podsumowanie, wyniki with context %}"
        "{% block tresc %}" + tresc + "{% endblock %}"
        "{% block panel %}" + panel + "{% endblock %}"
        "{% block pasek %}" + dolny + "{% endblock %}"
    )
    return zbuduj_srodowisko(lambda: "token-testowy").from_string(szablon).render(rama=rama, **kontekst)


def _lista(liczba: int, panel: bool = False) -> Tabela:
    return Tabela(
        id="lista",
        podpis="Lista pozycji",
        kolumny=(
            Kolumna(klucz="nazwa", naglowek="Nazwa"),
            Kolumna(klucz="kwota", naglowek="Kwota", rodzaj=RodzajKolumny.KWOTA),
        ),
        wiersze=tuple(
            Wiersz(
                id=str(nr),
                adres=f"/pozycja/{nr}",
                komorki=(Komorka(tekst=f"Pozycja {nr}"), Komorka(tekst=f"{nr},00 zł")),
            )
            for nr in range(1, liczba + 1)
        ),
        pusto=Pusto(zdanie="Brak pozycji."),
        panel=panel,
    )


def _zapis(etykieta: str, formularz: str, adres: str = "/zapisz") -> Czynnosc:
    return Czynnosc(
        etykieta=etykieta,
        adres=adres,
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="1",
        formularz=formularz,
    )


def _formularz_z_polem(pole: Pole, przelicz: str = "") -> Formularz:
    return Formularz(
        id="faktura",
        zapis=_zapis("Zapisz", "faktura"),
        czesci=(Sekcja(tytul="Dane", pola=(pole,)),),
        przelicz=przelicz,
    )


def test_przy_320_px_strona_nie_przewija_sie_w_bok(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    html = _renderuj("{{ naglowek('Zakupy', 'Jedno zdanie o stanie.') }}{{ tabela(t) }}", t=_lista(6))
    przegladarka.ustaw_widok(320, 700)
    przegladarka.idz(serwer.strona("strona.html", html))
    assert przegladarka.js("document.documentElement.scrollWidth <= window.innerWidth") is True


def test_cyfry_1111_i_0000_maja_rowna_szerokosc(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("<p>Tekst.</p>")))
    szerokosci = przegladarka.js(
        """(async () => {
            await document.fonts.ready;
            const mierz = (t) => {
                const s = document.createElement('span');
                s.textContent = t;
                document.body.appendChild(s);
                const w = s.getBoundingClientRect().width;
                s.remove();
                return w;
            };
            return [mierz('1111'), mierz('0000')];
        })()"""
    )
    assert abs(szerokosci[0] - szerokosci[1]) < 0.5


def test_przy_1280_na_860_widac_co_najmniej_pietnascie_wierszy(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    html = _renderuj("{{ naglowek('Zakupy', 'Zdanie o stanie.') }}{{ tabela(t) }}", rama=RAMA_Z_DZIALAMI, t=_lista(40))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", html))
    widoczne = przegladarka.js(
        """(() => {
            const rama = document.querySelector('.rama-zbior').getBoundingClientRect().bottom;
            return [...document.querySelectorAll('#tresc tbody tr')].filter((r) => {
                const b = r.getBoundingClientRect();
                return b.top >= rama && b.bottom <= window.innerHeight;
            }).length;
        })()"""
    )
    assert widoczne >= 15


def test_strzalki_na_liscie_bez_panelu_tylko_przenosza_fokus(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ tabela(t) }}", t=_lista(8))))
    przegladarka.js(ZNACZNIK)
    przegladarka.js("document.querySelector('#tresc tbody tr a').focus()")
    adres = przegladarka.js("location.href")
    for _ in range(3):
        przegladarka.klawisz("ArrowDown", 40)
    assert przegladarka.js("document.activeElement.getAttribute('href')") == "/pozycja/4"
    assert przegladarka.js("location.href") == adres
    assert przegladarka.js("window.__znacznik") == "ta-strona"
    assert [z for z in serwer.odwiedzone if z.startswith("/pozycja")] == []
    assert serwer.zapytania == []


def test_strzalki_na_liscie_z_panelem_pokazuja_wiersz_w_panelu(przegladarka: Przegladarka, serwer: Serwer) -> None:
    lista = _lista(8, panel=True)
    for nr in range(1, 9):
        szczegoly = f'<p class="szczegoly">Pozycja {nr}</p>'
        serwer.odpowiedz(f"/pozycja/{nr}", 200, _renderuj("{{ tabela(t) }}", t=lista, panel=szczegoly))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ tabela(t) }}", t=lista)))
    przegladarka.js(ZNACZNIK)
    przegladarka.js("document.querySelector('#tresc tbody tr a').focus()")
    for _ in range(3):
        przegladarka.klawisz("ArrowDown", 40)
    przegladarka.czekaj_js("document.querySelector('#panel .szczegoly')?.textContent === 'Pozycja 4'")
    assert przegladarka.js("location.pathname") == "/pozycja/4"
    assert przegladarka.js("window.__znacznik") == "ta-strona"


def test_fokus_na_wierszu_nie_chowa_sie_pod_rama(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ tabela(t) }}", rama=RAMA_Z_DZIALAMI, t=_lista(40))))
    wynik = przegladarka.js(
        """(() => {
            const a = document.querySelectorAll('#tresc tbody tr a')[29];
            a.focus();
            const rama = document.querySelector('.rama-zbior').getBoundingClientRect();
            const r = a.getBoundingClientRect();
            return { rama: rama.bottom, gora: r.top, dol: r.bottom, okno: window.innerHeight };
        })()"""
    )
    assert wynik["gora"] >= wynik["rama"]
    assert wynik["dol"] <= wynik["okno"]


def test_esc_zamyka_kalendarz_bez_zmiany_daty_a_fokus_wraca_do_pola(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    # Esc zamyka kalendarz i zostawia wpisaną datę; rama ustala miesiąc na styczeń 2027, więc dzień 15 istnieje
    pole = Pole(klucz="data", etykieta="Data sprzedaży", rodzaj=RodzajPola.DATA, wartosc="03.01.2027")
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js("document.querySelector('[data-kalendarz-otworz]').click()")
    przegladarka.klawisz("Escape", 27)
    assert przegladarka.js("document.getElementById('p-data').value") == "03.01.2027"
    assert przegladarka.js("document.activeElement.id") == "p-data"
    przegladarka.js("document.querySelector('[data-kalendarz-otworz]').click()")
    przegladarka.js("document.querySelector('[aria-label=\"15.01.2027\"]').click()")
    assert przegladarka.js("document.getElementById('p-data').value") == "15.01.2027"


def test_esc_w_pustym_polu_zostawia_pole_puste(przegladarka: Przegladarka, serwer: Serwer) -> None:
    pole = Pole(klucz="data", etykieta="Data sprzedaży", rodzaj=RodzajPola.DATA, wartosc="")
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js("document.querySelector('[data-kalendarz-otworz]').click()")
    przegladarka.klawisz("Escape", 27)
    assert przegladarka.js("document.getElementById('p-data').value") == ""
    assert przegladarka.js("document.activeElement.id") == "p-data"


def test_kalendarz_bez_daty_otwiera_miesiac_z_adresu_okresu(przegladarka: Przegladarka, serwer: Serwer) -> None:
    # Miesiąc z adresu okresu idzie w meta; pusty dzień to pierwszy dzień tego miesiąca
    rama = Rama(
        firma="Firma testowa",
        adres_firm="/firmy",
        okres="Listopad 2026",
        adres_okresow="/okres?miesiac=2026-11",
        znajdz="/znajdz",
    )
    pole = Pole(klucz="data", etykieta="Data sprzedaży", rodzaj=RodzajPola.DATA, wartosc="")
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", rama=rama, f=_formularz_z_polem(pole))))
    przegladarka.js("document.querySelector('[data-kalendarz-otworz]').click()")
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == "01.11.2026"
    assert przegladarka.js("document.getElementById('p-data').value") == ""


def test_kalendarz_bez_miesiaca_w_adresie_otwiera_biezacy(przegladarka: Przegladarka, serwer: Serwer) -> None:
    # Bez miesiąca w adresie kalendarz pokazuje dzień bieżący z zegara przeglądarki
    rama = Rama(firma="Firma testowa", adres_firm="/firmy", okres="Bieżący", adres_okresow="", znajdz="/znajdz")
    pole = Pole(klucz="data", etykieta="Data sprzedaży", rodzaj=RodzajPola.DATA, wartosc="")
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", rama=rama, f=_formularz_z_polem(pole))))
    dzis = przegladarka.js(
        "(() => { const t = new Date(); const d = (n) => String(n).padStart(2, '0'); "
        "return d(t.getDate()) + '.' + d(t.getMonth() + 1) + '.' + t.getFullYear(); })()"
    )
    przegladarka.js("document.querySelector('[data-kalendarz-otworz]').click()")
    assert przegladarka.js("document.activeElement.getAttribute('aria-label')") == dzis


def test_ctrl_enter_w_notatce_wysyla_formularz_panelu_nie_pasek(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    notatka = Formularz(
        id="notatka",
        zapis=_zapis("Zapisz notatkę", "notatka"),
        czesci=(Sekcja(tytul="Notatka", pola=(Pole(klucz="notatka", etykieta="Notatka", rodzaj=RodzajPola.DLUGI_TEKST),)),),
    )
    dolny = PasekDzialan(glowna=_zapis("Zapisz fakturę", "faktura"), zdanie="Stan.")
    html = _renderuj("<p>Lista.</p>", panel="{{ formularz(f) }}", dolny="{{ pasek(p) }}", f=notatka, p=dolny)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", html))
    przegladarka.js(REJESTR_WYSYLEK)
    przegladarka.js("document.getElementById('p-notatka').focus()")
    przegladarka.klawisz("Enter", 13, modyfikatory=CTRL)
    czekaj(lambda: len(przegladarka.js("window.__wyslano")) > 0)
    assert przegladarka.js("window.__wyslano") == ["notatka"]


def test_ctrl_enter_na_potwierdzeniu_nic_nie_wysyla(przegladarka: Przegladarka, serwer: Serwer) -> None:
    krok = Potwierdzenie(
        pytanie="Wysłać fakturę?",
        czesci=(),
        skutki=("Faktura trafi do KSeF.",),
        wykonaj=_zapis("Wyślij do KSeF", "wyslij", adres="/wyslij"),
        wroc=Czynnosc(etykieta="Wróć", adres="/wroc"),
        przepisz="FV/2026/17",
    )
    html = _renderuj("{{ potwierdzenie(p) }}", p=krok)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", html))
    przegladarka.js(REJESTR_WYSYLEK)
    przegladarka.js("document.getElementById('przepisz').focus()")
    przegladarka.klawisz("Enter", 13, modyfikatory=CTRL)
    # Zdarzenie wysyłki idzie synchronicznie z klawiszem, więc brak wpisu po nim jest dowodem
    assert przegladarka.js("window.__wyslano") == []


def test_pisanie_przez_szesc_minut_woła_sesje_dwa_razy(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.dodaj_skrypt_przed_strona(ZEGAR_WIRTUALNY)
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    # Pisanie co 30 s przez 6 minut: pierwsze zdarzenie wysyła, potem throttle 5 min, więc druga wysyłka w 300 s
    for _ in range(13):
        przegladarka.js(
            "document.getElementById('p-nazwa').dispatchEvent(new Event('input', { bubbles: true }))"
        )
        przegladarka.js("window.__przesun(30000)")
    czekaj(lambda: len([z for z in serwer.zapytania if z.sciezka == "/sesja/aktywna"]) >= 2)
    # Trzecia wysyłka nie przyjdzie przed 600 s czasu strony, a pętla kończy się na 390 s
    assert len([z for z in serwer.zapytania if z.sciezka == "/sesja/aktywna"]) == 2


def test_samo_otwarcie_strony_nie_wysyla_sesji(przegladarka: Przegladarka, serwer: Serwer) -> None:
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("<p>Tekst.</p>")))
    # Bez wczytanego htmx brak wysyłki nic by nie dowodził, więc najpierw sprawdzamy, że działa i że formularz ma wyzwalacz
    przegladarka.czekaj_js("typeof htmx === 'object' && document.getElementById('sesja-aktywna') !== null")
    assert przegladarka.js("document.getElementById('sesja-aktywna').getAttribute('hx-trigger')") == (
        "input from:body throttle:5m"
    )
    assert [z for z in serwer.zapytania if z.sciezka == "/sesja/aktywna"] == []


def test_strzalki_wybieraja_wynik_a_enter_go_otwiera(przegladarka: Przegladarka, serwer: Serwer) -> None:
    wyniki = (
        Czynnosc(etykieta="Faktura FV/2026/16", adres="/faktury/16"),
        Czynnosc(etykieta="Kontrahent Alfa", adres="/kontrahenci/1"),
        Czynnosc(etykieta="Zakup biuro", adres="/zakupy/9"),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ wyniki(w) }}", w=wyniki)))
    przegladarka.js(REJESTR_KLIKNIEC)
    przegladarka.js("document.getElementById('rama-szukaj').focus()")
    przegladarka.klawisz("ArrowDown", 40)
    assert przegladarka.js("document.activeElement.getAttribute('href')") == "/faktury/16"
    przegladarka.klawisz("Enter", 13)
    czekaj(lambda: len(przegladarka.js("window.__klikniete")) == 1)
    assert przegladarka.js("window.__klikniete") == ["/faktury/16"]


def test_dwie_strzalki_w_dol_i_enter_otwieraja_drugi_wynik(przegladarka: Przegladarka, serwer: Serwer) -> None:
    wyniki = (
        Czynnosc(etykieta="Faktura FV/2026/16", adres="/faktury/16"),
        Czynnosc(etykieta="Kontrahent Alfa", adres="/kontrahenci/1"),
        Czynnosc(etykieta="Zakup biuro", adres="/zakupy/9"),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ wyniki(w) }}", w=wyniki)))
    przegladarka.js(REJESTR_KLIKNIEC)
    przegladarka.js("document.getElementById('rama-szukaj').focus()")
    przegladarka.klawisz("ArrowDown", 40)
    przegladarka.klawisz("ArrowDown", 40)
    przegladarka.klawisz("Enter", 13)
    czekaj(lambda: len(przegladarka.js("window.__klikniete")) == 1)
    assert przegladarka.js("window.__klikniete") == ["/kontrahenci/1"]


def test_enter_w_polu_ceny_nie_dodaje_ani_nie_usuwa_pozycji(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    pozycje = TabelaPol(
        klucz="pozycje",
        tytul="Pozycje",
        wiersze=(
            WierszPol(pola=(Pole(klucz="pozycje.0.cena", etykieta="Cena", rodzaj=RodzajPola.KWOTA, wartosc="10,00"),)),
            WierszPol(pola=(Pole(klucz="pozycje.1.cena", etykieta="Cena", rodzaj=RodzajPola.KWOTA, wartosc="20,00"),)),
        ),
        dodaj="dodaj:pozycje",
    )
    formularz = Formularz(id="faktura", zapis=_zapis("Zapisz", "faktura"), czesci=(pozycje,), przelicz="/przelicz")
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=formularz)))
    przegladarka.js("document.getElementById('p-pozycje-0-cena').focus()")
    przegladarka.klawisz("Enter", 13)
    # Enter idzie przez domyślny przycisk, czyli ukryty zapis, który stoi pierwszy w formularzu
    czekaj(lambda: any(z.sciezka == "/zapisz" for z in serwer.zapytania))
    assert not any("dodaj:" in z.cialo or "usun:" in z.cialo for z in serwer.zapytania)
    assert not any(z.sciezka == "/przelicz" for z in serwer.zapytania)


def test_dwie_szybkie_zmiany_zgody_koncza_na_stanie_z_drugiej(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    zgody = ZgodyTabeli(
        id="zgody-1",
        przyjmij=Czynnosc(etykieta="Przyjmij zgody", adres="/zgody", rodzaj=RodzajCzynnosci.ZAPIS, id_polecenia="7", formularz="zgody-1"),
        przelicz="/przelicz",
    )
    wiersze = (
        Wiersz(id="12", adres="", komorki=(Komorka(tekst="Papier"), Komorka(tekst="57,00 zł")), zgoda=Zgoda.PUSTA, kod="A1"),
        Wiersz(id="13", adres="", komorki=(Komorka(tekst="Toner"), Komorka(tekst="12,00 zł")), zgoda=Zgoda.PUSTA, kod="B2"),
    )
    tabela = Tabela(
        id="lista",
        podpis="Lista",
        kolumny=(Kolumna(klucz="nazwa", naglowek="Nazwa"), Kolumna(klucz="kwota", naglowek="Kwota", rodzaj=RodzajKolumny.KWOTA)),
        wiersze=wiersze,
        pusto=Pusto(zdanie="Brak."),
        zgody=zgody,
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ tabela(t) }}", t=tabela)))
    # Dwa kliknięcia w jednym zadaniu: htmx z `hx-sync="…:replace"` ma zostawić wysyłkę z obiema zgodami
    przegladarka.js(
        "(() => { const cb = document.querySelectorAll('input.zgoda-wiersza'); cb[0].click(); cb[1].click(); })()"
    )
    czekaj(
        lambda: any(
            z.sciezka == "/przelicz" and "A1" in z.cialo and "B2" in z.cialo for z in serwer.zapytania
        )
    )


def test_zmiana_ceny_odswieza_podsumowanie_i_zostawia_sasiednie_pole(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    uwagi = Pole(klucz="uwaga", etykieta="Uwaga", rodzaj=RodzajPola.TEKST)
    cena = Pole(klucz="cena", etykieta="Cena", rodzaj=RodzajPola.KWOTA, wartosc="1 000,00")
    formularz = Formularz(
        id="faktura",
        zapis=_zapis("Zapisz", "faktura"),
        czesci=(Sekcja(tytul="Dane", pola=(uwagi, cena)),),
        przelicz="/przelicz",
    )
    przed = Podsumowanie(tytul="Razem", kwoty=(Para(etykieta="Netto", wartosc="1 000,00 zł"),))
    po = Podsumowanie(tytul="Razem", kwoty=(Para(etykieta="Netto", wartosc="2 000,00 zł"),))
    serwer.odpowiedz("/przelicz", 200, _renderuj("<p>Formularz.</p>", panel="{{ podsumowanie(p) }}", p=po))
    przegladarka.ustaw_widok(1280, 860)
    html = _renderuj("{{ formularz(f) }}", panel="{{ podsumowanie(p) }}", f=formularz, p=przed)
    przegladarka.idz(serwer.strona("strona.html", html))
    przegladarka.js(
        """(() => {
            document.getElementById('p-uwaga').value = 'Ala';
            const c = document.getElementById('p-cena');
            c.value = '2000,00';
            c.dispatchEvent(new Event('change', { bubbles: true }));
        })()"""
    )
    przegladarka.czekaj_js(
        "document.getElementById('podsumowanie') && document.getElementById('podsumowanie').textContent.includes('2 000,00 zł')"
    )
    assert przegladarka.js("document.getElementById('p-uwaga').value") == "Ala"


def test_pole_odswieza_nie_blokuje_zapisu_po_podmianie(przegladarka: Przegladarka, serwer: Serwer) -> None:
    # Zmiana pola z odswieza podmienia .formularz-czesci. Element wyzwalający znika z DOM, więc
    # przyciski formularza muszą wrócić do stanu aktywnego po odpowiedzi, a nie tylko po zdarzeniu na body.
    rodzaj = Pole(
        klucz="rodzaj",
        etykieta="Rodzaj",
        rodzaj=RodzajPola.LISTA,
        wartosc="a",
        wybory=(("a", "A"), ("b", "B")),
        wybrane="a",
        odswieza=True,
    )
    formularz = _formularz_z_polem(rodzaj, przelicz="/przelicz")
    serwer.odpowiedz("/przelicz", 200, _renderuj("{{ formularz(f) }}", f=formularz))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=formularz)))
    przegladarka.js("(() => { const s = document.getElementById('p-rodzaj'); s.value = 'b'; s.dispatchEvent(new Event('change', { bubbles: true })); })()")
    czekaj(lambda: any(z.sciezka == "/przelicz" for z in serwer.zapytania))
    czekaj(
        lambda: przegladarka.js(
            "Array.from(document.querySelectorAll('button')).filter(b => b.innerText.trim() === 'Zapisz').length > 0 && "
            "Array.from(document.querySelectorAll('button')).filter(b => b.innerText.trim() === 'Zapisz').every(b => !b.disabled)"
        )
    )


def test_409_zostawia_wpisane_pola_i_pokazuje_co_dalej(przegladarka: Przegladarka, serwer: Serwer) -> None:
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    komunikat = Komunikat(
        ton=Ton.BLAD,
        co_sie_stalo="Faktura zmieniła się w tle.",
        co_dalej="Odśwież stronę i wpisz dane ponownie.",
    )
    serwer.odpowiedz("/zapisz", 409, _renderuj("<p>Formularz.</p>", e=SimpleNamespace(komunikat=komunikat)))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js(
        "(() => { document.getElementById('p-nazwa').value = 'Ala'; document.getElementById('p-nazwa').form.requestSubmit(); })()"
    )
    przegladarka.czekaj_js("document.querySelector('#komunikat .co-dalej') !== null")
    assert przegladarka.js("document.querySelector('#komunikat .co-dalej').textContent") == (
        "Odśwież stronę i wpisz dane ponownie."
    )
    assert przegladarka.js("document.getElementById('p-nazwa').value") == "Ala"


def test_502_bez_komunikatu_pokazuje_tekst_z_szablonu(przegladarka: Przegladarka, serwer: Serwer) -> None:
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    serwer.odpowiedz("/zapisz", 502, "<html><body>Bramka nie odpowiada.</body></html>")
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js(
        "(() => { document.getElementById('p-nazwa').value = 'Ala'; document.getElementById('p-nazwa').form.requestSubmit(); })()"
    )
    przegladarka.czekaj_js("document.querySelector('#komunikat .co-sie-stalo') !== null")
    assert przegladarka.js("document.querySelector('#komunikat .co-sie-stalo').textContent") == (
        "Brak połączenia z programem. Wpisane dane zostały w formularzu."
    )
    assert przegladarka.js("document.getElementById('p-nazwa').value") == "Ala"


def test_zerwane_polaczenie_przy_zapisie_pokazuje_brak_polaczenia_i_zostawia_pola(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    # Offline w DevTools zrywa żądanie przed odpowiedzią, więc htmx idzie w sendError, a nie w 502
    pole = Pole(klucz="nazwa", etykieta="Nazwa", rodzaj=RodzajPola.TEKST)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ formularz(f) }}", f=_formularz_z_polem(pole))))
    przegladarka.js("document.getElementById('p-nazwa').value = 'Ala'")
    przegladarka.strona("Network.enable")
    przegladarka.strona(
        "Network.emulateNetworkConditions",
        {"offline": True, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1},
    )
    przegladarka.js("document.getElementById('p-nazwa').form.requestSubmit()")
    przegladarka.czekaj_js("document.querySelector('#komunikat .co-sie-stalo') !== null")
    assert przegladarka.js("document.querySelector('#komunikat .co-sie-stalo').textContent") == (
        "Brak połączenia z programem. Wpisane dane zostały w formularzu."
    )
    assert przegladarka.js("document.getElementById('p-nazwa').value") == "Ala"


def test_pobranie_wysyla_zwykly_post_bez_htmx(przegladarka: Przegladarka, serwer: Serwer) -> None:
    pobranie = Czynnosc(
        etykieta="Pobierz XML", adres="/pobierz", rodzaj=RodzajCzynnosci.POBRANIE, pola=(("format", "xml"),)
    )
    serwer.odpowiedz(
        "/pobierz",
        200,
        b"<faktura/>",
        naglowki=(("Content-Type", "application/xml"), ("Content-Disposition", 'attachment; filename="f.xml"')),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ czynnosci(c) }}", c=(pobranie,))))
    przegladarka.js("document.querySelector('form.czynnosc button').click()")
    czekaj(lambda: any(z.sciezka == "/pobierz" for z in serwer.zapytania))
    wysylka = [z for z in serwer.zapytania if z.sciezka == "/pobierz"]
    assert len(wysylka) == 1
    assert wysylka[0].htmx is False


def test_przekierowanie_na_logowanie_nie_zapisuje_pliku(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz("/pliki/okres/plik.pdf", 303, b"", naglowki=(("Location", "/logowanie"),))
    serwer.odpowiedz("/logowanie", 200, "<p>Zaloguj się.</p>", naglowki=(("Content-Type", "text/html; charset=utf-8"),))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj('<a href="/pliki/okres/plik.pdf" data-pobranie>Pobierz plik</a>')))
    przegladarka.js(ATRAPA_MOSTU)
    przegladarka.js("document.querySelector('a[data-pobranie]').click()")
    # Nieudane pobranie kończy się nawigacją na logowanie, a do mostu nic nie trafia
    czekaj(lambda: "/logowanie" in serwer.odwiedzone)
    przegladarka.czekaj_js("location.pathname === '/logowanie' && document.readyState === 'complete'")
    assert przegladarka.js("sessionStorage.getItem('most')") is None


def test_strona_html_zamiast_pliku_nie_zapisuje_pliku(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz("/pliki/okres/plik.pdf", 200, "<p>Zaloguj się.</p>", naglowki=(("Content-Type", "text/html; charset=utf-8"),))
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj('<a href="/pliki/okres/plik.pdf" data-pobranie>Pobierz plik</a>')))
    przegladarka.js(ATRAPA_MOSTU)
    przegladarka.js("document.querySelector('a[data-pobranie]').click()")
    # Pobranie i nawigacja to dwa żądania tego samego adresu, więc drugie dowodzi, że strona wróciła do zwykłego odsyłacza
    czekaj(lambda: serwer.odwiedzone.count("/pliki/okres/plik.pdf") >= 2)
    przegladarka.czekaj_js("document.readyState === 'complete'")
    assert przegladarka.js("sessionStorage.getItem('most')") is None


def test_plik_z_odpowiedzi_200_idzie_do_mostu(przegladarka: Przegladarka, serwer: Serwer) -> None:
    serwer.odpowiedz(
        "/pliki/okres/plik.pdf",
        200,
        b"%PDF-1.4",
        naglowki=(("Content-Type", "application/octet-stream"), ("Content-Disposition", 'attachment; filename="plik.pdf"')),
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj('<a href="/pliki/okres/plik.pdf" data-pobranie>Pobierz plik</a>')))
    przegladarka.js(ATRAPA_MOSTU)
    przegladarka.js("document.querySelector('a[data-pobranie]').click()")
    przegladarka.czekaj_js("sessionStorage.getItem('most') === 'zapisz_pobranie'")
    assert serwer.odwiedzone.count("/pliki/okres/plik.pdf") == 1
    assert przegladarka.js("location.pathname") == "/strona.html"


def test_druk_wywoluje_drukowanie_bez_wysylki(przegladarka: Przegladarka, serwer: Serwer) -> None:
    druk = Czynnosc(etykieta="Drukuj", adres="", rodzaj=RodzajCzynnosci.DRUK)
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("strona.html", _renderuj("{{ czynnosci(c) }}", c=(druk,))))
    przegladarka.js("window.__druk = 0; window.print = () => { window.__druk += 1; };")
    przegladarka.js("document.querySelector('[data-drukuj]').click()")
    assert przegladarka.js("window.__druk") == 1
    assert serwer.zapytania == []


def test_bez_klucza_dostepu_przycisk_zostaje_ukryty_a_pole_kodu_przyjmuje_kod(
    przegladarka: Przegladarka, serwer: Serwer
) -> None:
    # Bez PublicKeyCredential passkey.js nie odkrywa przycisku, a pole kodu z aplikacji przyjmuje wpisany kod.
    ukryty = "document.querySelector('[data-passkey]').hidden"
    tresc = (
        '{% from "skladniki.html" import przycisk_passkey, pole_tekstu with context %}'
        '{{ przycisk_passkey("Dodaj klucz dostępu", "rejestracja", "/opcje", "/weryfikuj") }}'
        '{{ pole_tekstu("kod", "kod", "Kod z aplikacji", tryb="numeric", autouzupelnianie="one-time-code", wymagane=true) }}'
        '<script src="/statyczne/passkey.js"></script>'
    )
    przegladarka.ustaw_widok(1280, 860)
    przegladarka.idz(serwer.strona("rejestracja.html", _renderuj(tresc)))
    # Kontrola: z kluczami dostępu przycisk się pokazuje, więc jego ukrycie niżej coś dowodzi.
    assert przegladarka.js(ukryty) is False

    przegladarka.dodaj_skrypt_przed_strona("delete window.PublicKeyCredential;")
    przegladarka.idz(serwer.adres("/rejestracja.html"))
    assert przegladarka.js(ukryty) is True
    assert (
        przegladarka.js(
            "(() => { const p = document.getElementById('kod'); p.value = '123456';"
            " return p.value === '123456' && p.checkValidity() && p.offsetParent !== null; })()"
        )
        is True
    )

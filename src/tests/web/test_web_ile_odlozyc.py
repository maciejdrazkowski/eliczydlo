"""Ekran „Ile odłożyć” na stronie i polecenie `podatki ile-odlozyc` w CLI:
strona i terminal pokazują te same napisy, które zwraca ten sam adapter
(`klienci.polecenia.pobierz_ile_odlozyc`), a strona nie zamienia odmowy
(„nieznana”) na zero. Liczby same sprawdza `test_uslugi_ile_odlozyc.py`;
tu chodzi o to, że strona działa i nic po drodze się nie rozjeżdża.
"""

from __future__ import annotations

import html as html_modul
import re
from datetime import UTC, datetime

import pytest

from eliczydlo.klienci import polecenia
from tests.conftest import zasiej_zbieg_tytulow
from tests.pomocnicze_ile_odlozyc import wplata_klienta, zapisz_profil, zaksieguj_marzec
from tests.web.pomocnicze_miesiaca import OKRES, kontekst, tekst_strony, uruchom_cli


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Składka i zaliczka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


@pytest.fixture
def zegar_marzec(zegar):
    """Zestawienie roku liczy należne do dnia z zegara strony, a ten sam zegar
    steruje logowaniem (`csrf_sesji`). Przypinam go na 2026-03-25, dzień szacunku
    z usługi, zanim fixture logowania ruszy."""
    zegar.teraz = datetime(2026, 3, 25, 10, 0, 0, tzinfo=UTC)
    return zegar


def test_strona_ile_odlozyc_pokazuje_napisy_z_adaptera(klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa):
    dane = polecenia.pobierz_ile_odlozyc(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())

    odp = klient.get(f"/ile-odlozyc?okres={OKRES}")

    assert odp.status_code == 200, odp.text
    tekst = tekst_strony(odp)
    assert "Ile odłożyć" in tekst
    for skladnik in (dane.vat, dane.pit, dane.zdrowotna, dane.razem):
        assert skladnik.napis() in tekst
        if skladnik.status == "nieznana":
            assert skladnik.powod.split(".")[0] in tekst


def test_cli_ile_odlozyc_pokazuje_te_same_napisy_co_adapter(ustawienia, podmiot_web, baza_ksiegowa, capsys):
    dane = polecenia.pobierz_ile_odlozyc(ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst())

    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "podatki", "ile-odlozyc", "--okres", OKRES)

    assert kod == 0, wyjscie
    assert f"Ile odłożyć — {OKRES}" in wyjscie
    assert dane.razem.napis() in wyjscie
    assert dane.vat.napis() in wyjscie


OKRES_Z_KWOTAMI = "2026-03"
KWOTY_MARCA = ("230,00 zł", "190,00 zł", "432,54 zł", "852,54 zł")


def test_strona_cli_i_usluga_pokazuja_te_same_kwoty_z_profilem_i_wplata(
    zegar_marzec, klient, csrf_sesji, ustawienia, podmiot_web, baza_ksiegowa, capsys
):
    """Profil liniowy, KPiR marca i wpłata 1230 zł za fakturę 1000 zł netto
    + VAT 230 zł. Usługa daje 230,00 / 190,00 / 432,54 / 852,54 zł; te same literały
    muszą być na stronie i w wyjściu CLI. Na pustej bazie kwoty byłyby „nieznana”
    albo zero i nie dowodziłyby zgodności.

    Zestawienie roku na 2026-03-25 (zegar strony i `--na-dzien`), liczone ręcznie:
    VAT 230,00 zł z faktury marca; PIT 0 + 0 + 1000 × 19% = 190,00 zł (składka
    zdrowotna nie była zapłacona do marca, więc nic się nie odlicza); składka
    zdrowotna 314,96 zł (styczeń, minimum do stycznia 2026 włącznie) + 432,54 zł
    (luty) + 432,54 zł (marzec) = 1180,04 zł. Wpłacone VAT, PIT i zdrowotna to 0,00 zł,
    więc różnica to całe należne. Te same liczby stoją w
    `test_zestawienie_2026_do_marca_liczby_recznie`."""
    zapisz_profil(baza_ksiegowa)
    zaksieguj_marzec(baza_ksiegowa, ustawienia.cfg)
    wplata_klienta(baza_ksiegowa, faktura_id=1)

    dane = polecenia.pobierz_ile_odlozyc(
        ustawienia.cfg, baza_ksiegowa, OKRES_Z_KWOTAMI, kontekst=kontekst()
    )
    assert (dane.vat.napis(), dane.pit.napis(), dane.zdrowotna.napis(), dane.razem.napis()) == KWOTY_MARCA

    odp = klient.get(f"/ile-odlozyc?okres={OKRES_Z_KWOTAMI}")

    assert odp.status_code == 200, odp.text
    html_strony = odp.text
    # Kwota musi stać w swoim kafelku, obok właściwego podpisu. Sam podciąg nie
    # wystarcza: "230,00 zł" jest też w "1230,00 zł" z tabeli wpłat.
    for podpis, napis in (
        ("VAT z dopasowanych wpłat", "230,00 zł"),
        ("PIT — zaliczka miesiąca", "190,00 zł"),
        ("Składka zdrowotna", "432,54 zł"),
        ("Odłóż razem", "852,54 zł"),
    ):
        assert _kafelek_z_podpisem(html_strony, podpis) == napis, podpis
    # Zestawienie roku: każdy wiersz w tabeli z należnym, wpłaconym i różnicą.
    assert _wiersz_tabeli_zestawienia(html_strony, "VAT") == [
        "VAT", "230,00 zł", "0,00 zł", "brakuje 230,00 zł",
    ]
    assert _wiersz_tabeli_zestawienia(html_strony, "PIT — zaliczki") == [
        "PIT — zaliczki", "190,00 zł", "0,00 zł", "brakuje 190,00 zł",
    ]
    assert _wiersz_tabeli_zestawienia(html_strony, "Składka zdrowotna") == [
        "Składka zdrowotna", "1180,04 zł", "0,00 zł", "brakuje 1180,04 zł",
    ]

    kod, wyjscie = uruchom_cli(
        podmiot_web, capsys, "podatki", "ile-odlozyc", "--okres", OKRES_Z_KWOTAMI,
        "--na-dzien", "2026-03-25",
    )

    assert kod == 0, wyjscie
    # CLI: każdy składnik w swoim wierszu, z etykietą w tej samej linii.
    for etykieta, napis in (
        ("VAT z dopasowanych wpłat:", "230,00 zł"),
        ("PIT — zaliczka miesiąca:", "190,00 zł"),
        ("Składka zdrowotna:", "432,54 zł"),
        ("Odłóż razem:", "852,54 zł"),
    ):
        linia = next(w for w in wyjscie.splitlines() if etykieta in w)
        assert napis in linia, linia
    # Zestawienie roku w CLI: należne, wpłacone i różnica w tej kolejności.
    for nazwa, nalezne, roznica in (
        ("VAT", "230,00 zł", "brakuje 230,00 zł"),
        ("PIT — zaliczki", "190,00 zł", "brakuje 190,00 zł"),
        ("Składka zdrowotna", "1180,04 zł", "brakuje 1180,04 zł"),
    ):
        linia = _linia_zestawienia_cli(wyjscie, nazwa)
        wzor = rf"należne {re.escape(nalezne)}\s+wpłacone\s+0,00 zł — {re.escape(roznica)}$"
        assert re.search(wzor, linia), linia


def _linia_zestawienia_cli(wyjscie: str, nazwa: str) -> str:
    """Wiersz zestawienia roku w wyjściu CLI. Rezerwa ma etykiety z dwukropkiem
    (`PIT — zaliczka miesiąca:`), więc wiersz zestawienia wyróżnia słowo „należne”."""
    return next(
        w for w in wyjscie.splitlines() if w.lstrip().startswith(nazwa) and "należne" in w
    )


def test_powod_vat_stoi_pod_tabela_wplat(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wpłata częściowa (1000 zł za fakturę brutto 1230 zł) daje VAT „nieznana”.
    Powód ma stać w akapicie pod tabelą wpłat; komórka tabeli pokazuje tylko „—”."""
    zapisz_profil(baza_ksiegowa)
    zaksieguj_marzec(baza_ksiegowa, ustawienia.cfg)
    wplata_klienta(baza_ksiegowa, faktura_id=1, kwota="1000.00")

    odp = klient.get(f"/ile-odlozyc?okres={OKRES_Z_KWOTAMI}")

    assert odp.status_code == 200, odp.text
    html_strony = odp.text
    koniec_tabeli = html_strony.index("</table>", html_strony.index('id="ile-odlozyc-wplaty"'))
    akapit = re.search(r'<p class="podtytul">VAT: (.*?)\.</p>', html_strony, re.S)
    assert akapit is not None, "brak akapitu z powodem VAT"
    assert akapit.start() > koniec_tabeli, "powód VAT stoi w tabeli, a ma stać pod nią"
    powod = html_modul.unescape(akapit.group(1))
    assert powod.startswith("wpłaty za fakturę "), powod
    assert "dają 1000,00 zł, a jej brutto to 1230,00 zł" in powod, powod
    assert "Pod tabelą jest powód pierwszej z nich" in html_strony


def _wiersz_tabeli_zestawienia(html_strony: str, nazwa: str) -> list[str]:
    """Komórki wiersza tabeli zestawienia, którego pierwsza komórka to `nazwa`."""
    wiersz = re.search(
        rf'<tr>\s*<td data-label="Podatek / składka">{re.escape(nazwa)}</td>(.*?)</tr>',
        html_strony,
        re.S,
    )
    assert wiersz is not None, f"brak wiersza {nazwa!r} w zestawieniu"
    komorki = re.findall(r"<td[^>]*>(.*?)</td>", wiersz.group(0), re.S)
    return [html_modul.unescape(re.sub(r"<[^>]+>", "", k)).strip() for k in komorki]


def _kafelek_z_podpisem(html_strony: str, podpis: str) -> str:
    """Tekst `div.wartosc` z kafelka, którego `div.podpis` zaczyna się od `podpis`."""
    blok = re.search(
        rf'<div class="podpis">{re.escape(podpis)}.*?<div class="wartosc">(.*?)</div>',
        html_strony,
        re.S,
    )
    assert blok is not None, f"brak kafelka z podpisem {podpis!r}"
    return html_modul.unescape(re.sub(r"<[^>]+>", "", blok.group(1))).strip()

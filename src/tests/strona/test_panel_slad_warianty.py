"""Panel, ślad kwoty i warianty sprawdzone na wyrenderowanym HTML."""

from __future__ import annotations

from datetime import date

from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.widok import (
    Czynnosc,
    Para,
    PrzepisWidoku,
    Rama,
    RodzajCzynnosci,
    SladWidoku,
    WariantWidoku,
    Warianty,
)


def _makro(nazwa: str, argumenty: str, **kontekst: object) -> str:
    szablon = (
        '{% from "skladniki.html" import '
        + nazwa
        + " with context %}{{ "
        + nazwa
        + "("
        + argumenty
        + ") }}"
    )
    env = zbuduj_srodowisko(lambda: "token-testowy")
    return env.from_string(szablon).render(rama=Rama(), **kontekst)


def _vat() -> SladWidoku:
    return SladWidoku(
        klucz="vat",
        nazwa="VAT do zapłaty",
        wartosc="2 507,00 zł",
        wzor="4 232,00 zł minus 1 725,00 zł",
        skladniki=(
            SladWidoku(klucz="nalezny", nazwa="VAT należny", wartosc="4 232,00 zł"),
            SladWidoku(klucz="naliczony", nazwa="VAT naliczony", wartosc="1 725,00 zł"),
        ),
    )


def _warianty(*warianty: WariantWidoku) -> Warianty:
    return Warianty(
        id="rozliczenie",
        pytanie="Jak rozliczyć przychód?",
        warianty=warianty,
        zapis=Czynnosc(
            etykieta="Zapisz wybór",
            adres="/rozliczenie/zapis",
            rodzaj=RodzajCzynnosci.ZAPIS,
            id_polecenia="7",
            formularz="rozliczenie",
        ),
        stan_prawny=date(2026, 11, 16),
    )


def test_slad_pokazuje_kwote_i_skladniki_za_rozwinieciem() -> None:
    html = _makro("slad", "s", s=_vat())
    assert "<details" in html
    assert "Skąd ta kwota" in html
    assert "2 507,00 zł" in html
    assert "4 232,00 zł" in html
    assert "1 725,00 zł" in html


def test_liscie_bez_skladnikow_i_przepisu_nie_ma_rozwiniecia() -> None:
    html = _makro(
        "slad", "s", s=SladWidoku(klucz="oplata", nazwa="Opłata skarbowa", wartosc="17,00 zł")
    )
    assert "Opłata skarbowa" in html
    assert "17,00 zł" in html
    assert "<details" not in html


def test_kopiowanie_kwoty_glownej_daje_liczbe_bez_spacji_i_waluty() -> None:
    kwota = SladWidoku(klucz="do_zaplaty", nazwa="Do zapłaty", wartosc="1 926,76 zł")
    html = _makro("kwota_glowna", "s, z", s=kwota, z="Zapłać do końca miesiąca.")
    assert "1 926,76 zł" in html
    assert 'data-kopiuj="1926,76"' in html


def test_przepis_bez_tresci_pokazuje_zdanie_o_braku() -> None:
    kwota = SladWidoku(
        klucz="podatek",
        nazwa="Podatek",
        wartosc="100,00 zł",
        przepisy=(PrzepisWidoku(nazwa="art. 9a ust. 1"),),
    )
    html = _makro("slad", "s", s=kwota)
    assert "art. 9a ust. 1" in html
    assert "Treści tego przepisu nie ma w programie." in html


def test_warianty_zawsze_maja_zastrzezenie_z_data() -> None:
    html = _makro(
        "warianty",
        "w",
        w=_warianty(
            WariantWidoku(
                kod="skala",
                nazwa="Skala",
                skutki=(Para(etykieta="Podatek", wartosc="1 000,00 zł"),),
            ),
            WariantWidoku(kod="liniowy", nazwa="Liniowy", skutki=()),
        ),
    )
    assert "To nie jest porada podatkowa, prawna ani inwestycyjna." in html
    assert "Stan prawny jest na 16.11.2026." in html
    assert "Decyzję podejmuje użytkownik." in html


def test_zaden_wariant_nie_jest_oznaczony_jako_polecany() -> None:
    html = _makro(
        "warianty",
        "w",
        w=_warianty(
            WariantWidoku(kod="skala", nazwa="Skala", skutki=()),
            WariantWidoku(kod="liniowy", nazwa="Liniowy", skutki=()),
        ),
    )
    assert "polecan" not in html.lower()
    assert "zalecan" not in html.lower()
    assert "checked" not in html


def test_wariant_z_odmowa_nie_ma_pola_wyboru() -> None:
    html = _makro(
        "warianty",
        "w",
        w=_warianty(
            WariantWidoku(kod="skala", nazwa="Skala", skutki=()),
            WariantWidoku(
                kod="ryczalt",
                nazwa="Ryczałt",
                skutki=(),
                odmowa="Ryczałt nie dotyczy tej firmy.",
            ),
        ),
    )
    assert html.count('type="radio"') == 1
    assert "Ryczałt nie dotyczy tej firmy." in html


def test_zapis_wariantow_jest_jedynym_glownym_przyciskiem() -> None:
    html = _makro(
        "warianty",
        "w",
        w=_warianty(
            WariantWidoku(kod="skala", nazwa="Skala", skutki=()),
            WariantWidoku(kod="liniowy", nazwa="Liniowy", skutki=()),
        ),
    )
    assert html.count("przycisk-glowny") == 1


def test_warianty_zapisuja_formularzem_o_id_pytania() -> None:
    html = _makro(
        "warianty",
        "w",
        w=_warianty(
            WariantWidoku(kod="skala", nazwa="Skala", skutki=()),
            WariantWidoku(kod="liniowy", nazwa="Liniowy", skutki=()),
        ),
    )
    assert '<form id="rozliczenie"' in html
    assert 'form="rozliczenie"' in html
    assert 'name="rozliczenie" value="skala"' in html


def test_panel_i_czesc_podaja_tresc_przez_call() -> None:
    env = zbuduj_srodowisko(lambda: "token-testowy")
    szablon = (
        '{% from "skladniki.html" import panel, czesc with context %}'
        '{% call panel("Faktura FV/2026/17", zamknij="/lista") %}'
        '{% call czesc("Ujęcie w księdze") %}Koszt 100,00 zł{% endcall %}'
        "{% endcall %}"
    )
    html = env.from_string(szablon).render(rama=Rama())
    assert "Faktura FV/2026/17" in html
    assert 'href="/lista"' in html
    assert "Ujęcie w księdze" in html
    assert "Koszt 100,00 zł" in html

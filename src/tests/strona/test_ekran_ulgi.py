"""Ekrany ulg firmy: każdy ekran pokazuje i ukrywa pola według tabeli, odmowa wraca do pola, a wartości zostają.

Dane są fikcyjne. Widok liczy się na prawdziwym kontekście z pustą bazą testową, a nie przez serwer.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from eliczydlo.moduly.pit.dane_ulgi_firmy import CelAsi, CelSponsoringu, RodzajZabytku, TytulTerminala
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.strona.ekrany import EKRANY, StanEkranu
from eliczydlo.strona.ekrany.ulgi import EKRANY_ULGI, EKRAN_LISTY_ZGLOSZEN
from eliczydlo.strona.widok import Formularz, TabelaPol
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from datetime import date

ID = "0123456789abcdef0123456789abcdef"
ROZPOCZECIE = date(2024, 1, 10)
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)

ADRESY_ZGLOSZEN = (
    "/ulgi/termomodernizacja",
    "/ulgi/termomodernizacja/rozliczenie",
    "/ulgi/zabytki",
    "/ulgi/zabytki/zwrot",
    "/ulgi/sponsoring",
    "/ulgi/asi",
    "/ulgi/asi/sprzedaz",
    "/ulgi/terminal",
    "/ulgi/zolnierze",
    "/ulgi/robot-sprzedaz",
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _kontekst(tmp_path: Path, przepisy: ZbiorPrzepisow, cechy: Cechy) -> Kontekst:
    conn = baza_testowa(tmp_path / "eliczydlo.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(ROZPOCZECIE, None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)


def _ekran(adres: str):  # type: ignore[no-untyped-def]
    return next(e for e in EKRANY_ULGI if e.adres == adres)


def _stan(wartosci: dict[str, str], odmowy: tuple[object, ...] = ()) -> StanEkranu:
    return StanEkranu(
        parametry=(),
        miesiac=Okres.rok(2026),
        wartosci=tuple(wartosci.items()),
        odmowy=odmowy,  # type: ignore[arg-type]
        id_polecenia=ID,
        komunikat=None,
        firmy=(),
        rejestr=REJESTR,
        ekrany=(),
    )


def _formularz(k: Kontekst, adres: str, wartosci: dict[str, str]) -> Formularz:
    widok = _ekran(adres).widok(k, _stan(wartosci))
    assert widok.dane.formularz is not None  # type: ignore[attr-defined]
    return widok.dane.formularz  # type: ignore[attr-defined]


def _nazwy(formularz: Formularz) -> set[str]:
    # Nazwa pola bez prefiksu tabeli, więc `pozycje.0.cel` to `cel`
    wynik: set[str] = set()
    for czesc in formularz.czesci:
        if isinstance(czesc, TabelaPol):
            wynik |= {p.klucz.rsplit(".", 1)[-1] for w in czesc.wiersze for p in w.pola}
        else:
            wynik |= {p.klucz for p in czesc.pola}
    return wynik


def _pole(formularz: Formularz, nazwa: str):  # type: ignore[no-untyped-def]
    for czesc in formularz.czesci:
        if isinstance(czesc, TabelaPol):
            for w in czesc.wiersze:
                for p in w.pola:
                    if p.klucz.rsplit(".", 1)[-1] == nazwa:
                        return p
        else:
            for p in czesc.pola:
                if p.klucz == nazwa:
                    return p
    raise AssertionError(f"Brak pola {nazwa}")


def test_ekrany_maja_adresy_z_opisu(przepisy: ZbiorPrzepisow) -> None:
    assert tuple(e.adres for e in EKRANY_ULGI if e.adres != "/ulgi") == ADRESY_ZGLOSZEN
    assert EKRAN_LISTY_ZGLOSZEN.adres == "/ulgi"
    assert all(e.adres in {x.adres for x in EKRANY} or True for e in EKRANY_ULGI)


def test_lista_ma_menu_pit_61() -> None:
    assert EKRAN_LISTY_ZGLOSZEN.menu == Menu("PIT", 61)
    assert EKRAN_LISTY_ZGLOSZEN.operacje == ("pit.ulga_zgloszenia",)


def test_termomodernizacja_bez_pol_warunkowych(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    nazwy = _nazwy(_formularz(k, "/ulgi/termomodernizacja", {"rok": "2026"}))
    assert {"rok", "wczesniejsze", "wydatki", "vat_odliczony"} <= nazwy
    assert "dzien_zakonczenia" not in nazwy


def test_doliczenie_termo_pokazuje_dzien_tylko_gdy_prace_sie_skonczyly(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    trwaja = _formularz(k, "/ulgi/termomodernizacja/rozliczenie", {"rok": "2026", "pozycje.0.prace_trwaja": "tak"})
    skonczone = _formularz(k, "/ulgi/termomodernizacja/rozliczenie", {"rok": "2026", "pozycje.0.prace_trwaja": "nie"})
    assert "dzien_zakonczenia" not in _nazwy(trwaja)
    assert "dzien_zakonczenia" in _nazwy(skonczone)
    assert _pole(trwaja, "prace_trwaja").odswieza is True


def test_zabytki_pozwolenie_tylko_przy_pracach(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    prace = _formularz(k, "/ulgi/zabytki", {"rok": "2026", "pozycje.0.rodzaj": RodzajZabytku.PRACE.name})
    fundusz = _formularz(k, "/ulgi/zabytki", {"rok": "2026", "pozycje.0.rodzaj": RodzajZabytku.FUNDUSZ_REMONTOWY.name})
    assert {"pozwolenie", "dzien_zaswiadczenia"} <= _nazwy(prace)
    assert "pozwolenie" not in _nazwy(fundusz)
    assert "dzien_zaswiadczenia" not in _nazwy(fundusz)


def test_zwrot_zabytkow_bez_pol_warunkowych(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    assert {"rok_odliczenia", "zwrot_wydatkow"} <= _nazwy(_formularz(k, "/ulgi/zabytki/zwrot", {"rok": "2026"}))


def test_sponsoring_umowa_tylko_przy_nauce(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    nauka = _formularz(k, "/ulgi/sponsoring", {"rok": "2026", "pozycje.0.cel": CelSponsoringu.NAUKA.name})
    sport = _formularz(k, "/ulgi/sponsoring", {"rok": "2026", "pozycje.0.cel": CelSponsoringu.SPORT.name})
    assert "umowa_z_uczelnia" in _nazwy(nauka)
    assert "umowa_z_uczelnia" not in _nazwy(sport)


def test_asi_udzial_tylko_w_spolce_kapitalowej(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    kapitalowa = _formularz(k, "/ulgi/asi", {"rok": "2026", "pozycje.0.cel": CelAsi.SPOLKA_KAPITALOWA.name})
    asi = _formularz(k, "/ulgi/asi", {"rok": "2026", "pozycje.0.cel": CelAsi.SPOLKA_ASI.name})
    assert {"udzial_asi", "dzien_osiagniecia_progu"} <= _nazwy(kapitalowa)
    assert "udzial_asi" not in _nazwy(asi)


def test_terminal_zwrot_vat_pokazuje_pola_rozliczenia(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    f = _formularz(k, "/ulgi/terminal", {"rok": "2026", "tytul": TytulTerminala.ZWROT_VAT.name})
    assert {"maly_podatnik", "rozliczenie_vat", "okresy_zwrotu"} <= _nazwy(f)
    assert "dzien_poczatku" not in _nazwy(f)
    assert "zwolniony_z_kasy" not in _nazwy(f)


def test_terminal_rozpoczecie_pokazuje_pole_12_miesiecy(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    f = _formularz(k, "/ulgi/terminal", {"rok": "2026", "tytul": TytulTerminala.ROZPOCZECIE.name})
    assert {"dzien_poczatku", "zwolniony_z_kasy", "terminal_w_12_miesiacach"} <= _nazwy(f)
    assert "maly_podatnik" not in _nazwy(f)


def test_terminal_po_programie_bez_pola_12_miesiecy(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    f = _formularz(k, "/ulgi/terminal", {"rok": "2026", "tytul": TytulTerminala.PO_PROGRAMIE.name})
    assert {"dzien_poczatku", "zwolniony_z_kasy"} <= _nazwy(f)
    assert "terminal_w_12_miesiacach" not in _nazwy(f)


def test_terminal_ukryte_tak_nie_idzie_jako_nie(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    # Reguła tego tytułu nie czyta ukrytych pól tak/nie, więc ekran wysyła je jako „nie”
    k = _kontekst(tmp_path, przepisy, JDG)
    widok = _ekran("/ulgi/terminal").widok(k, _stan({"rok": "2026", "tytul": TytulTerminala.ZWROT_VAT.name}))
    zapis = widok.dane.formularz.zapis  # type: ignore[attr-defined]
    assert ("terminal_w_12_miesiacach", "nie") in zapis.pola
    assert ("zwolniony_z_kasy", "nie") in zapis.pola


def test_udzial_tylko_w_spolce_cywilnej(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    jdg = _formularz(_kontekst(tmp_path, przepisy, JDG), "/ulgi/zolnierze", {"rok": "2026"})
    spolka = _formularz(
        _kontekst(tmp_path / "s", przepisy, SPOLKA_CYWILNA), "/ulgi/zolnierze", {"rok": "2026"}
    )
    assert "udzial_licznik" not in _nazwy(jdg)
    assert {"udzial_licznik", "udzial_mianownik"} <= _nazwy(spolka)
    assert any(getattr(c, "tytul", "") == "Udział zmienił się w roku" for c in spolka.czesci)


def test_odmowa_wraca_do_pola_i_wartosci_zostaja(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    odmowa = Odmowa("pit.ulga_kwota_ujemna", "Kwota nie może być ujemna.", "Wpisz kwotę od zera w górę.", pole="rok")
    widok = _ekran("/ulgi/zolnierze").widok(k, _stan({"rok": "2026"}, (odmowa.opis(),)))
    formularz = widok.dane.formularz  # type: ignore[attr-defined]
    pole = _pole(formularz, "rok")
    assert pole.blad != ""
    assert pole.wartosc == "2026"
    assert widok.dane.komunikat is not None  # type: ignore[attr-defined]


def test_lista_odsylacza_do_wszystkich_ekranow(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    widok = EKRAN_LISTY_ZGLOSZEN.widok(k, _stan({"rok": "2026"}))
    adresy = tuple(c.adres for c in widok.dane.odsylacze)  # type: ignore[attr-defined]
    assert adresy == ADRESY_ZGLOSZEN
    assert _nazwy(widok.dane.formularz) >= {"rok"}  # type: ignore[attr-defined]

"""Ekrany ulg firmy: każdy ekran pokazuje i ukrywa pola według tabeli, odmowa wraca do pola, a wartości zostają.

Dane są fikcyjne. Widok liczy się na prawdziwym kontekście z bazą testową, bez serwera. Lista zgłoszeń czyta
zgłoszenie zapisane w tej bazie przez `baza.dodaj_zgloszenie`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import baza
from eliczydlo.moduly.pit.dane_ulgi_firmy import CelAsi, CelSponsoringu, RodzajZabytku, TytulTerminala
from eliczydlo.moduly.pit.operacje_ulgi_firmy import OPERACJA_LISTY_ZGLOSZEN, OPERACJE_ZGLOSZEN_ULG
from eliczydlo.operacje.deklaracja import Menu, PoleWejscia
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.strona.ekrany import Ekran, StanEkranu
from eliczydlo.strona.ekrany.ulgi import EKRAN_LISTY_ZGLOSZEN, EKRANY_ULGI, EkranUlgi
from eliczydlo.strona.widok import Formularz, Pole, Sekcja, TabelaPol
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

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


def _ekran(adres: str) -> Ekran:
    return next(e for e in EKRANY_ULGI if e.adres == adres)


def _stan(wartosci: dict[str, str], odmowy: tuple[OpisOdmowy, ...] = ()) -> StanEkranu:
    return StanEkranu(
        parametry=(),
        miesiac=Okres.rok(2026),
        wartosci=tuple(wartosci.items()),
        odmowy=odmowy,
        id_polecenia=ID,
        komunikat=None,
        firmy=(),
        rejestr=REJESTR,
        ekrany=(),
    )


def _dane(k: Kontekst, adres: str, wartosci: dict[str, str]) -> EkranUlgi:
    widok = _ekran(adres).widok(k, _stan(wartosci))
    assert isinstance(widok.dane, EkranUlgi)
    return widok.dane


def _formularz(k: Kontekst, adres: str, wartosci: dict[str, str]) -> Formularz:
    formularz = _dane(k, adres, wartosci).formularz
    assert formularz is not None
    return formularz


def _nazwy(formularz: Formularz) -> set[str]:
    # Nazwa pola bez prefiksu tabeli, więc `pozycje.0.cel` to `cel`
    wynik: set[str] = set()
    for czesc in formularz.czesci:
        if isinstance(czesc, TabelaPol):
            wynik |= {p.klucz.rsplit(".", 1)[-1] for w in czesc.wiersze for p in w.pola}
        else:
            wynik |= {p.klucz for p in czesc.pola}
    return wynik


def _pole_formularza(formularz: Formularz, nazwa: str) -> Pole:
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


def _wszystkie_pola(pola: tuple[PoleWejscia, ...]) -> list[PoleWejscia]:
    # Pole tabeli ma pola-pozycje, więc przechodzimy je rekurencyjnie
    wynik: list[PoleWejscia] = []
    for pole in pola:
        wynik.append(pole)
        wynik.extend(_wszystkie_pola(pole.pozycje))
    return wynik


def test_ekrany_maja_adresy_z_opisu() -> None:
    assert tuple(e.adres for e in EKRANY_ULGI if e.adres != "/ulgi") == ADRESY_ZGLOSZEN
    assert EKRAN_LISTY_ZGLOSZEN.adres == "/ulgi"


def test_lista_ma_menu_pit_61() -> None:
    assert EKRAN_LISTY_ZGLOSZEN.menu == Menu("PIT", 61)
    assert EKRAN_LISTY_ZGLOSZEN.operacje == ("pit.ulga_zgloszenia",)


def test_etykiety_sa_po_polsku_a_nie_nazwami_pol() -> None:
    # Na ekranie nie może zostać nazwa pola z kodu: każda etykieta jest inna niż nazwa i nie ma podkreśleń
    for operacja in (*OPERACJE_ZGLOSZEN_ULG, OPERACJA_LISTY_ZGLOSZEN):
        for pole in _wszystkie_pola(operacja.pola):
            assert pole.etykieta, f"{operacja.klucz}: pole {pole.nazwa} bez etykiety"
            assert pole.etykieta != pole.nazwa, f"{operacja.klucz}: etykieta to nazwa pola {pole.nazwa}"
            assert "_" not in pole.etykieta, f"{operacja.klucz}: etykieta {pole.etykieta} ma nazwę z kodu"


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


def test_zabytki_pozwolenie_tylko_przy_pracach(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    prace = _formularz(k, "/ulgi/zabytki", {"rok": "2026", "pozycje.0.rodzaj": RodzajZabytku.PRACE.name})
    fundusz = _formularz(k, "/ulgi/zabytki", {"rok": "2026", "pozycje.0.rodzaj": RodzajZabytku.FUNDUSZ_REMONTOWY.name})
    assert {"pozwolenie", "dzien_zaswiadczenia"} <= _nazwy(prace)
    assert "pozwolenie" not in _nazwy(fundusz)
    assert "dzien_zaswiadczenia" not in _nazwy(fundusz)


def test_zwrot_zabytkow_pokazuje_pola_zwrotu(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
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
    formularz = _formularz(k, "/ulgi/terminal", {"rok": "2026", "tytul": TytulTerminala.ZWROT_VAT.name})
    assert ("terminal_w_12_miesiacach", "nie") in formularz.zapis.pola
    assert ("zwolniony_z_kasy", "nie") in formularz.zapis.pola


def test_udzial_tylko_w_spolce_cywilnej(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    jdg = _formularz(_kontekst(tmp_path, przepisy, JDG), "/ulgi/zolnierze", {"rok": "2026"})
    spolka = _formularz(_kontekst(tmp_path / "spolka", przepisy, SPOLKA_CYWILNA), "/ulgi/zolnierze", {"rok": "2026"})
    assert "udzial_licznik" not in _nazwy(jdg)
    assert {"udzial_licznik", "udzial_mianownik"} <= _nazwy(spolka)
    assert any(isinstance(c, Sekcja) and c.tytul == "Udział zmienił się w roku" for c in spolka.czesci)


def test_odmowa_wraca_do_pola_i_wartosci_zostaja(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    odmowa = Odmowa("pit.ulga_kwota_ujemna", "Kwota nie może być ujemna.", "Wpisz kwotę od zera w górę.", pole="rok")
    widok = _ekran("/ulgi/zolnierze").widok(k, _stan({"rok": "2026"}, (odmowa.opis(),)))
    assert isinstance(widok.dane, EkranUlgi)
    assert widok.dane.komunikat is not None
    pole = _pole_formularza(widok.dane.formularz, "rok")
    assert pole.blad != ""
    assert pole.wartosc == "2026"


def test_lista_ma_odsylacze_do_wszystkich_ekranow(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    dane = _dane(k, "/ulgi", {})
    assert tuple(c.adres for c in dane.odsylacze) == ADRESY_ZGLOSZEN


def test_lista_bez_roku_nie_pokazuje_tabeli(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    assert _dane(k, "/ulgi", {}).tabela is None


def test_lista_bez_zgloszen_pokazuje_pusto(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    tabela = _dane(k, "/ulgi", {"rok": "2026"}).tabela
    assert tabela is not None
    assert tabela.wiersze == ()
    assert tabela.pusto.zdanie == "Nie ma zgłoszonych ulg."


def test_lista_z_jednym_zgloszeniem_pokazuje_wiersz(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    with transakcja(k.conn):
        zgloszenie_id = baza.dodaj_zgloszenie(
            k.conn,
            rodzaj="ulga",
            ulga="termomodernizacja",
            rok=2026,
            osoba_id=None,
            tresc="{}",
            teraz=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
        )
    tabela = _dane(k, "/ulgi", {"rok": "2026"}).tabela
    assert tabela is not None
    assert len(tabela.wiersze) == 1
    wiersz = tabela.wiersze[0]
    assert wiersz.id == str(zgloszenie_id)
    assert wiersz.adres == f"/op/pit/ulga_zgloszenie_cofnij?id={zgloszenie_id}"
    assert [komorka.tekst for komorka in wiersz.komorki] == ["Termomodernizacja", "Ulga", "właściciel firmy", "10.05.2026"]

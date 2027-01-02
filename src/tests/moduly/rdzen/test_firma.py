"""Dane firmy i zgłoszenie zmiany: terminy według przepisów, odmowy usługi, zapis zmian, karta firmy i operacje."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza, baza_firma, usluga_kody, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import (
    AdresFirmy,
    DaneZmiany,
    KodPkd,
    PokazFirme,
    RodzajProfilu,
    SprawdzZmiane,
    StatusRejestracji,
    TrybZaliczekPit,
    ZmianaDanych,
    ZmienFirme,
    ZmienUrzad,
)
from eliczydlo.moduly.rdzen.dane_kody import WykazUrzedow
from eliczydlo.moduly.rdzen.operacje_firma import OPERACJE_FIRMY, OperacjaFirmy
from eliczydlo.moduly.rdzen.reguly_firma import ZGLOSZENIE_ZMIANY
from eliczydlo.operacje.wejscie_danych import z_tekstow
from eliczydlo.moduly.rdzen.usluga_firma import (
    dane_podatnika,
    firma_pokaz,
    poczatek_dzialalnosci,
    sprawdz_zmiane,
    status_vat,
    tryb_zaliczek,
    urzad_firmy,
    zmien_firme,
    zmien_urzad,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.baza.okno import zmien_od
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

NIP = "1234567890"
ROZPOCZECIE = date(2024, 1, 10)

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.CZYNNY,
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)

ADRES = AdresFirmy(
    kraj="Polska",
    wojewodztwo=None,
    powiat=None,
    gmina=None,
    miejscowosc="Kraków",
    ulica="Długa",
    nr_domu="5",
    nr_lokalu=None,
    kod_pocztowy="31-000",
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _kontekst(tmp_path: Path, przepisy: ZbiorPrzepisow, cechy: Cechy = JDG) -> Kontekst:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(ROZPOCZECIE, None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), przepisy=przepisy, firma=firma)


def _firma_w_bazie(k: Kontekst) -> None:
    """Zakłada podmiot, nazwę, adres i PKD. E-mail, telefon, REGON i KRS zostają puste."""
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, NIP, ROZPOCZECIE, k.zegar.teraz())
    usluga_zapisy.zmien_ustawienie(k, "firma.nazwa", "Firma testowa", ROZPOCZECIE)
    usluga_zapisy.zmien_ustawienie(k, "firma.adres", json.dumps(asdict(ADRES), sort_keys=True), ROZPOCZECIE)
    usluga_zapisy.zmien_ustawienie(k, "firma.pkd", '{"glowny": "62.10.B", "pozostale": []}', ROZPOCZECIE)


def _bez_terminu(obliczenie: Obliczenie) -> bool | None:
    try:
        wartosc = obliczenie.ustalenie("bez_terminu").wartosc
    except KeyError:
        return None
    return wartosc if isinstance(wartosc, bool) else None


def _gdzie_termin(przepisy: ZbiorPrzepisow, cechy: Cechy, zmiana: ZmianaDanych, dzien: date) -> tuple[str, date | None]:
    """Gdzie zgłosić i termin z reguły. Liczy przez `policz`, bez bazy."""
    obliczenie = policz(ZGLOSZENIE_ZMIANY, DaneZmiany(zmiana=zmiana), cechy=cechy, na_dzien=dzien, przepisy=przepisy)
    gdzie = obliczenie.ustalenie("gdzie").wartosc
    assert isinstance(gdzie, str)
    for klucz in ("rdzen.termin_zmiany_ceidg", "rdzen.termin_aktualizacji_nip", "ksiegi.termin_wniosku_krs"):
        termin = obliczenie.termin(klucz)
        if termin is not None:
            return gdzie, termin.dzien
    return gdzie, None


@pytest.mark.parametrize(
    ("cechy", "zmiana", "dzien", "gdzie", "termin"),
    [
        # JDG, spółka cywilna i spółka z o.o. z różnymi podstawami terminu.
        (JDG, ZmianaDanych.ADRES, date(2026, 3, 10), "CEIDG", date(2026, 3, 17)),
        (JDG, ZmianaDanych.RACHUNEK_FIRMOWY, date(2026, 3, 10), "CEIDG, część dla urzędu skarbowego", date(2026, 3, 17)),
        (SPOLKA_CYWILNA, ZmianaDanych.ADRES, date(2025, 1, 2), "urząd skarbowy, NIP-2", date(2025, 1, 9)),
        (SPOLKA_CYWILNA, ZmianaDanych.NAZWISKO, date(2026, 3, 10), "CEIDG wspólnika i urząd skarbowy, NIP-2", date(2026, 3, 17)),
        (SPOLKA_CYWILNA, ZmianaDanych.OBYWATELSTWO, date(2026, 3, 10), "CEIDG wspólnika", date(2026, 3, 17)),
        (SPOLKA_ZOO, ZmianaDanych.RACHUNEK_FIRMOWY, date(2026, 3, 10), "urząd skarbowy, NIP-8", date(2026, 3, 17)),
        (SPOLKA_ZOO, ZmianaDanych.ADRES, date(2026, 3, 10), "KRS", date(2026, 3, 17)),
        (SPOLKA_ZOO, ZmianaDanych.PKD, date(2025, 1, 2), "KRS", date(2025, 1, 9)),
        # Zdarzenie 7.03.2026 plus 7 dni wypada w sobotę 14.03.2026. Termin nie przesuwa się na poniedziałek.
        (JDG, ZmianaDanych.PKD, date(2026, 3, 7), "CEIDG", date(2026, 3, 14)),
    ],
)
def test_gdzie_i_termin_z_przykladow(
    przepisy: ZbiorPrzepisow,
    cechy: Cechy,
    zmiana: ZmianaDanych,
    dzien: date,
    gdzie: str,
    termin: date,
) -> None:
    assert _gdzie_termin(przepisy, cechy, zmiana, dzien) == (gdzie, termin)


def test_data_dzialalnosci_jdg_nie_ma_terminu(przepisy: ZbiorPrzepisow) -> None:
    # Litera b art. 15 ust. 1 pkt 1 CEIDG nie podaje terminu.
    obliczenie = policz(
        ZGLOSZENIE_ZMIANY,
        DaneZmiany(zmiana=ZmianaDanych.DATA_DZIALALNOSCI),
        cechy=JDG,
        na_dzien=date(2026, 3, 10),
        przepisy=przepisy,
    )
    assert obliczenie.ustalenie("gdzie").wartosc == "CEIDG"
    assert _bez_terminu(obliczenie) is True
    assert obliczenie.termin("rdzen.termin_zmiany_ceidg") is None


def test_nazwisko_wspolnika_ma_termin_ceidg_i_nip(przepisy: ZbiorPrzepisow) -> None:
    # Nazwisko wspólnika zgłasza się w CEIDG wspólnika i w NIP-2 spółki, każde w 7 dni od zmiany.
    obliczenie = policz(
        ZGLOSZENIE_ZMIANY,
        DaneZmiany(zmiana=ZmianaDanych.NAZWISKO),
        cechy=SPOLKA_CYWILNA,
        na_dzien=date(2026, 3, 10),
        przepisy=przepisy,
    )
    assert obliczenie.ustalenie("gdzie").wartosc == "CEIDG wspólnika i urząd skarbowy, NIP-2"
    termin_ceidg = obliczenie.termin("rdzen.termin_zmiany_ceidg")
    termin_nip = obliczenie.termin("rdzen.termin_aktualizacji_nip")
    assert termin_ceidg is not None
    assert termin_nip is not None
    assert termin_ceidg.dzien == date(2026, 3, 17)
    assert termin_nip.dzien == date(2026, 3, 17)


def test_zoo_dane_osoby_odmawiaja(przepisy: ZbiorPrzepisow) -> None:
    # Dane członka zarządu nie dotyczą spółki z o.o., więc zgłoszenie takiej zmiany odpada.
    with pytest.raises(Odmowa) as blad:
        policz(
            ZGLOSZENIE_ZMIANY,
            DaneZmiany(zmiana=ZmianaDanych.OBYWATELSTWO),
            cechy=SPOLKA_ZOO,
            na_dzien=date(2026, 3, 10),
            przepisy=przepisy,
        )
    assert blad.value.kod == "rdzen.zmiana_nie_dotyczy_spolki"
    assert blad.value.pole == "zmiana"


def test_sprawdz_zmiane_termin_minal(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Zegar po terminie: termin 17.03.2026 już minął.
    k = replace(_kontekst(tmp_path, przepisy), zegar=Zegar(datetime(2026, 3, 20, 10, tzinfo=UTC)))
    wynik = sprawdz_zmiane(k, SprawdzZmiane(zmiana=ZmianaDanych.ADRES, dzien_zmiany=date(2026, 3, 10)))
    assert wynik.termin == date(2026, 3, 17)
    assert wynik.po_terminie is True
    assert wynik.zdanie == "Termin minął 17.03.2026."


def test_sprawdz_zmiane_zglos_do(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Zegar przed terminem: termin 17.03.2026 jeszcze trwa.
    k = replace(_kontekst(tmp_path, przepisy), zegar=Zegar(datetime(2026, 3, 12, 10, tzinfo=UTC)))
    wynik = sprawdz_zmiane(k, SprawdzZmiane(zmiana=ZmianaDanych.ADRES, dzien_zmiany=date(2026, 3, 10)))
    assert wynik.po_terminie is False
    assert wynik.zdanie == "Zgłoś do 17.03.2026."


def test_sprawdz_zmiane_przed_12_06_2024_nie_liczy(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Przepis o terminie obowiązuje od 12.06.2024, więc starsza zmiana nie ma terminu do policzenia.
    k = _kontekst(tmp_path, przepisy)
    wynik = sprawdz_zmiane(k, SprawdzZmiane(zmiana=ZmianaDanych.ADRES, dzien_zmiany=date(2024, 5, 1)))
    assert wynik.gdzie == ""
    assert wynik.obliczenie is None
    assert wynik.zdanie == "Terminu dla tak dawnej zmiany program nie liczy."


def test_dane_podatnika_spolki_bez_osoby_i_bez_kontaktu(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # W spółce nie ma osoby fizycznej w danych podatnika, a brak kontaktu daje None.
    k = _kontekst(tmp_path, przepisy, SPOLKA_ZOO)
    _firma_w_bazie(k)
    dane = dane_podatnika(k, date(2026, 3, 10))
    assert dane.osoba_fizyczna is False
    assert dane.imie is None
    assert dane.nazwisko is None
    assert dane.data_urodzenia is None
    assert dane.nazwa == "Firma testowa"
    assert dane.email is None
    assert dane.telefon is None
    assert dane.adres == ADRES


def test_zmiana_bez_zmian_odmawia(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Zapis bez żadnej różnicy nie ma nic do zgłoszenia.
    k = _kontekst(tmp_path, przepisy, SPOLKA_ZOO)
    _firma_w_bazie(k)
    with pytest.raises(Odmowa) as blad:
        zmien_firme(k, _zmien_firme())
    assert blad.value.kod == "rdzen.firma_bez_zmian"
    assert blad.value.pole is None


@pytest.mark.parametrize(
    ("pkd_glowny", "pozostale", "kod", "pole"),
    [
        # Powtórzenie głównego kodu, kod bez kropek i kod pozostały bez głównego.
        ("62.10.B", (KodPkd("62.10.B"),), "rdzen.pkd_powtorzony", "pkd_pozostale.1.kod"),
        ("6210", (), "rdzen.pkd_bledny", "pkd_glowny"),
        (None, (KodPkd("62.10.B"),), "rdzen.pkd_brak_glownego", "pkd_glowny"),
    ],
)
def test_pkd_odmowy(
    przepisy: ZbiorPrzepisow,
    tmp_path: Path,
    pkd_glowny: str | None,
    pozostale: tuple[KodPkd, ...],
    kod: str,
    pole: str,
) -> None:
    k = _kontekst(tmp_path, przepisy, SPOLKA_ZOO)
    _firma_w_bazie(k)
    with pytest.raises(Odmowa) as blad:
        zmien_firme(k, _zmien_firme(nazwa="Nowa nazwa", pkd_glowny=pkd_glowny, pkd_pozostale=pozostale))
    assert blad.value.kod == kod
    assert blad.value.pole == pole


@pytest.mark.parametrize(
    ("cechy", "krs", "kod"),
    [
        # KRS z dziewięciu cyfr w spółce z o.o. i KRS w JDG.
        (SPOLKA_ZOO, "123456789", "rdzen.krs_bledny"),
        (JDG, "1234567890", "rdzen.krs_nie_dotyczy"),
    ],
)
def test_krs_odmowy(przepisy: ZbiorPrzepisow, tmp_path: Path, cechy: Cechy, krs: str, kod: str) -> None:
    k = _kontekst(tmp_path, przepisy, cechy)
    _firma_w_bazie(k)
    with pytest.raises(Odmowa) as blad:
        zmien_firme(k, _zmien_firme(nazwa="Nowa nazwa", krs=krs))
    assert blad.value.kod == kod
    assert blad.value.pole == "krs"


def test_regon_osmiocyfrowy_odmawia_przy_polu_regon(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # REGON z ośmiu cyfr: odmowa idzie z kodem długości z reguły REGON i wskazuje pole `regon`.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    with pytest.raises(Odmowa) as blad:
        zmien_firme(k, _zmien_firme(nazwa="Nowa nazwa", regon="12345678"))
    assert blad.value.kod == "rdzen.regon_dlugosc"
    assert blad.value.pole == "regon"


def test_zmiana_emaila_od_dnia_zmiany(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # E-mail zmieniony od 1.04.2026: na 31.03 brak, na 30.04 nowy.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    zmien_firme(k, _zmien_firme(od=date(2026, 4, 1), nazwa="Firma testowa", email="nowy@example.pl"))
    assert dane_podatnika(k, date(2026, 3, 31)).email is None
    assert dane_podatnika(k, date(2026, 4, 30)).email == "nowy@example.pl"


def test_zmiana_nazwy_i_telefonu_daje_dwa_oswiadczenia(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Nazwa i telefon zmienione razem dają dwa oświadczenia: NAZWA_FIRMY i KONTAKT.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    wynik = zmien_firme(k, _zmien_firme(od=date(2026, 3, 10), nazwa="Nowa nazwa", telefon="600100200"))
    assert [zapisana.zmiana for zapisana in wynik.zmiany] == [ZmianaDanych.NAZWA_FIRMY, ZmianaDanych.KONTAKT]
    oswiadczenie = usluga_zapisy.oswiadczenie(
        k, "rdzen.zmiana_firmy", "NAZWA_FIRMY", Okres(date(2026, 3, 10), date(2026, 3, 10))
    )
    assert oswiadczenie is not None
    assert oswiadczenie.id == wynik.zmiany[0].id


def test_zmiana_urzadu_spoza_wykazu_odmawia(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Kod urzędu spoza wykazu nie przechodzi.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    with pytest.raises(Odmowa) as blad:
        zmien_urzad(k, ZmienUrzad(od=date(2026, 3, 10), kod="0000"))
    assert blad.value.kod == "rdzen.urzad_nieznany"


def test_urzad_bez_okna_to_none_a_po_zmianie_jest_kod(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Bez okna urzędu odczyt oddaje None, a po zapisie okno ma kod z wykazu.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    assert urzad_firmy(k, date(2026, 3, 10)) is None
    kod = usluga_kody.urzedy(WykazUrzedow.PELNY)[0].kod
    zmien_urzad(k, ZmienUrzad(od=date(2026, 3, 10), kod=kod))
    urzad = urzad_firmy(k, date(2026, 3, 10))
    assert urzad is not None
    assert urzad.kod == kod


def test_brak_profilu_vat_to_odmowa(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    with pytest.raises(Odmowa) as blad:
        status_vat(k, date(2026, 3, 10))
    assert blad.value.kod == "rdzen.brak_profilu_vat"


def test_karta_firmy_okna_vat_po_zmianie_od_dnia(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Dwa okna VAT: nowsze idzie pierwsze, a stare obowiązuje tylko do 30.06.2026.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    with transakcja(k.conn):
        zmien_od(
            k.conn,
            "profil_vat",
            date(2026, 1, 1),
            {"status": "czynny", "czestotliwosc_jpk": None, "metoda_kasowa": None, "podstawa": "test"},
            teraz=k.zegar.teraz(),
        )
        zmien_od(
            k.conn,
            "profil_vat",
            date(2026, 7, 1),
            {"status": "zwolniony", "czestotliwosc_jpk": None, "metoda_kasowa": None, "podstawa": "test"},
            teraz=k.zegar.teraz(),
        )
    assert status_vat(k, date(2026, 6, 30)) is StatusRejestracji.CZYNNY
    assert status_vat(k, date(2026, 7, 1)) is StatusRejestracji.ZWOLNIONY
    karta = firma_pokaz(k, PokazFirme(dzien=date(2026, 6, 30)))
    vat = [okno for okno in karta.profile if okno.rodzaj is RodzajProfilu.VAT]
    assert [okno.okno.od for okno in vat] == [date(2026, 7, 1), date(2026, 1, 1)]
    assert [okno.obowiazuje for okno in vat] == [False, True]
    assert karta.adres == "Długa 5, 31-000 Kraków"


def test_tryb_zaliczek_kwartalne_i_brak_odpowiedzi(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Kwartalne zaliczki, a potem okno bez odpowiedzi.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    with transakcja(k.conn):
        zmien_od(k.conn, "profil_pit", date(2026, 1, 1), {"forma": "SKALA", "zaliczki": "kwartalne"}, teraz=k.zegar.teraz())
        zmien_od(k.conn, "profil_pit", date(2027, 1, 1), {"forma": "SKALA", "zaliczki": None}, teraz=k.zegar.teraz())
    assert tryb_zaliczek(k, date(2026, 6, 1)) is TrybZaliczekPit.KWARTALNE
    assert tryb_zaliczek(k, date(2027, 6, 1)) is None


def test_poczatek_dzialalnosci_z_podmiotu(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # Początek działalności czyta się z podmiotu.
    k = _kontekst(tmp_path, przepisy, JDG)
    _firma_w_bazie(k)
    assert poczatek_dzialalnosci(k) == ROZPOCZECIE


def test_zmiana_krs_zapisuje_podmiot_bez_oswiadczenia(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    # REGON i KRS nie mają daty: wiersz podmiotu dostaje wartość, a oświadczenia zmiany nie powstają.
    k = _kontekst(tmp_path, przepisy, SPOLKA_ZOO)
    _firma_w_bazie(k)
    wynik = zmien_firme(k, _zmien_firme(od=date(2026, 3, 10), nazwa="Firma testowa", krs="1234567890"))
    assert wynik.zmiany == ()
    assert wynik.uwagi
    assert baza_firma.podmiot_wiersz(k.conn)["krs"] == "1234567890"


def test_operacje_firmy_maja_ekran_zmiany() -> None:
    klucze = {operacja.klucz: operacja for operacja in OPERACJE_FIRMY}
    assert set(klucze) == {"rdzen.firma_pokaz", "rdzen.zmiana_sprawdz", "rdzen.firma_zmien", "rdzen.urzad_zmien"}
    assert klucze["rdzen.firma_zmien"].ekran == "/firma/dane"
    assert klucze["rdzen.firma_pokaz"].menu is not None


def _operacja_zmiany() -> OperacjaFirmy:
    return next(op for op in OPERACJE_FIRMY if op.klucz == "rdzen.firma_zmien")


def _teksty_zmiany(od: str, **dodatkowe: str) -> dict[str, str]:
    # Pola tak jak z CLI: bez wpisanego pola PKD pozostałe nie ma w słowniku żadnego klucza pkd_pozostale
    return {
        "od": od,
        "nazwa": "Firma testowa",
        "pkd_glowny": "62.10.B",
        "adres_kraj": ADRES.kraj,
        "adres_miejscowosc": ADRES.miejscowosc,
        "adres_ulica": ADRES.ulica or "",
        "adres_nr_domu": ADRES.nr_domu,
        "adres_kod_pocztowy": ADRES.kod_pocztowy,
        **dodatkowe,
    }


def _pozostale_po_zapisie(k: Kontekst, dzien: date) -> list[str]:
    tekst = usluga_zapisy.ustawienie_na(k, "firma.pkd", dzien)
    return json.loads(tekst or "{}")["pozostale"]


# Przypadek z recenzji r057 i polecenie prowadzącego: brak pola PKD pozostałe nie kasuje zapisanych kodów.
def test_brak_pola_pkd_pozostale_zachowuje_zapisane_kody(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    zmien_firme(k, _zmien_firme(od=date(2026, 3, 10), pkd_pozostale=(KodPkd("63.11.Z"), KodPkd("74.10.Z"))))
    polecenie = z_tekstow(_operacja_zmiany(), _teksty_zmiany("2026-04-01", telefon="600700800"), {})
    assert isinstance(polecenie, ZmienFirme)
    assert polecenie.pkd_pozostale == ()
    assert polecenie.usun_pkd_pozostale is False
    wynik = zmien_firme(k, polecenie)
    assert [zapisana.zmiana for zapisana in wynik.zmiany] == [ZmianaDanych.KONTAKT]
    assert _pozostale_po_zapisie(k, date(2026, 12, 31)) == ["63.11.Z", "74.10.Z"]
    assert len(wynik.uwagi) == 1
    assert wynik.uwagi[0].startswith("Dodatkowe kody PKD zostały bez zmian.")


def test_jawne_usuniecie_pkd_pozostale_kasuje_kody(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    zmien_firme(k, _zmien_firme(od=date(2026, 3, 10), pkd_pozostale=(KodPkd("63.11.Z"), KodPkd("74.10.Z"))))
    teksty = _teksty_zmiany("2026-04-01", telefon="600700800", usun_pkd_pozostale="tak")
    polecenie = z_tekstow(_operacja_zmiany(), teksty, {})
    assert isinstance(polecenie, ZmienFirme)
    assert polecenie.usun_pkd_pozostale is True
    wynik = zmien_firme(k, polecenie)
    assert _pozostale_po_zapisie(k, date(2026, 12, 31)) == []
    assert wynik.uwagi == ()


# Flaga usunięcia razem z wpisanym kodem jest sprzeczna, więc program odmawia i nic nie zapisuje.
def test_usuniecie_z_wpisanym_kodem_pkd_odmawia_bez_zapisu(tmp_path: Path, przepisy: ZbiorPrzepisow) -> None:
    k = _kontekst(tmp_path, przepisy)
    _firma_w_bazie(k)
    zmien_firme(k, _zmien_firme(od=date(2026, 3, 10), pkd_pozostale=(KodPkd("63.11.Z"),)))
    teksty = _teksty_zmiany(
        "2026-04-01", telefon="600700800", usun_pkd_pozostale="tak", **{"pkd_pozostale.1.kod": "63.11.Z"}
    )
    polecenie = z_tekstow(_operacja_zmiany(), teksty, {})
    assert isinstance(polecenie, ZmienFirme)
    with pytest.raises(Odmowa) as blad:
        zmien_firme(k, polecenie)
    assert blad.value.kod == "rdzen.pkd_usun_z_kodami"
    assert _pozostale_po_zapisie(k, date(2026, 12, 31)) == ["63.11.Z"]


def _zmien_firme(
    *,
    od: date = date(2026, 3, 10),
    nazwa: str = "Firma testowa",
    regon: str | None = None,
    krs: str | None = None,
    email: str | None = None,
    telefon: str | None = None,
    pkd_glowny: str | None = "62.10.B",
    pkd_pozostale: tuple[KodPkd, ...] = (),
) -> ZmienFirme:
    return ZmienFirme(
        od=od,
        nazwa=nazwa,
        regon=regon,
        krs=krs,
        email=email,
        telefon=telefon,
        pkd_glowny=pkd_glowny,
        pkd_pozostale=pkd_pozostale,
        adres_kraj=ADRES.kraj,
        adres_wojewodztwo=ADRES.wojewodztwo,
        adres_powiat=ADRES.powiat,
        adres_gmina=ADRES.gmina,
        adres_miejscowosc=ADRES.miejscowosc,
        adres_ulica=ADRES.ulica,
        adres_nr_domu=ADRES.nr_domu,
        adres_nr_lokalu=ADRES.nr_lokalu,
        adres_kod_pocztowy=ADRES.kod_pocztowy,
    )

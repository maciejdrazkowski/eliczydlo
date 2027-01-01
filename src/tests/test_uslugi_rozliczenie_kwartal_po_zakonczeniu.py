"""Miesiąc 3 kwartału po zakończeniu działalności przy kwartalnych zaliczkach (art. 44 ust. 3g-3h ustawy o PIT,
art. 21 ust. 1a ustawy o zryczałtowanym podatku dochodowym).

Ręcznie, liniowy 19 %, bez składek zapłaconych: przychód stycznia 10 000 zł, koszt lutego 2 000 zł, dochód
narastająco do lutego 8 000 zł, zaliczka za I kwartał 8 000 × 19 % = 1 520 zł. Działalność kończy się 15.02.2027,
więc marzec jest miesiącem 3 kwartału po końcu: termin 20.04.2027, tytuł kwartału PPL 27K01. Składki za marzec nie ma.

Ryczałt 17 % (pkt 1), 2026 r.: przychód stycznia i lutego po 1 000 zł, 2 000 × 17 % = 340 zł za I kwartał, termin
20.04.2026, tytuł PPE 26K01. Działalność kończy się 15.02.2026.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import ile_odlozyc as uslugi_ile_odlozyc
from eliczydlo.uslugi import okres_dzialalnosci as uslugi_okres
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot, zasiej_koszt_kpir, zasiej_zbieg_tytulow

NIP = "1122003017"
KONIEC = date(2027, 2, 15)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


# Dziś tej sceny: po końcu działalności (15.02.2027), w zakresie profilu od 1.01.2027. Zegar CI stoi w 2026 r.,
# więc bez zamrożenia dziś nie miałoby profilu i stan miesiąca odmawiałby już przy wejściu, zanim test coś sprawdzi.
DZIS = date(2027, 4, 21)


@pytest.fixture(autouse=True)
def _dzis_sceny(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uslugi_rozliczenie, "_dzis", lambda: DZIS)


def _cfg(tmp_path, *, od: date = date(2027, 1, 1), koniec: date = KONIEC) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": od, "data_zakonczenia": koniec},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _przygotuj(
    conn: sqlite3.Connection, *, zaliczki_sposob: str | None, status_vat: str = "niezarejestrowany"
) -> None:
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat=status_vat,
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob=zaliczki_sposob,
        # Bramka art. 22k ust. 11 pyta o wcześniejszą działalność przy kwartalnych w roku startu (2027).
        wczesniejsza_dzialalnosc=False,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac="2027-01",
        data_zdarzenia=date(2027, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal("10000"),
        nip_pracodawcow=[],
    )
    zasiej_koszt_kpir(conn, "2027-02", 2000)


def _pit(wynik: uslugi_rozliczenie.PlatnosciMiesiaca):
    pozycje = [p for p in wynik.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT]
    assert len(pozycje) == 1
    return pozycje[0]


def test_platnosci_marzec_po_koncu_pokazuje_zaliczke_za_kwartal_z_terminem_20_04(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob="kwartalne")

    wynik = uslugi_rozliczenie.platnosci_miesiaca(_cfg(tmp_path), conn, "2027-03", dzisiaj=DZIS)

    pit = _pit(wynik)
    assert pit.kwota == Decimal("1520")
    assert pit.termin == "2027-04-20"
    # Prognoza gotówki szacuje taką pozycję z końca kwartału, a nie z miesiąca środkowego.
    assert pit.kwartalna is True
    assert pit.tytul_przelewu == f"PPL 27K01 / NIP {NIP}"
    assert wplaty.RODZAJ_SKLADKA_ZDROWOTNA not in [p.rodzaj for p in wynik.pozycje]
    assert wynik.informacje[0] == uslugi_okres.tekst_skladki_po_zakonczeniu(KONIEC, "2027-03")
    assert wynik.razem == Decimal("1520")


def test_zaleglosc_zaliczki_kwartalnej_po_terminie_ma_ta_sama_kwote(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob="kwartalne")

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 4, 21))

    pit = [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]
    assert [(p.okres, p.termin, p.brakuje) for p in pit] == [("2027-03", date(2027, 4, 20), Decimal("1520"))]


def test_skrzynka_pokazuje_zaliczke_za_kwartal_po_koncu_jako_termin_i_zaleglosc_za_marzec(tmp_path, conn):
    # Koniec 15.02.2027: marzec jest po końcu, ale to miesiąc 3 kwartału i jedyny okres zaliczki za I kwartał.
    _przygotuj(conn, zaliczki_sposob="kwartalne")
    cfg = _cfg(tmp_path)

    terminy, _brak, _odmowa = uslugi_skrzynka._wplaty_pit_i_ryczaltu(cfg, conn, date(2027, 3, 1))
    zalegle = uslugi_skrzynka._pozycje_zaleglosci(cfg, conn, date(2027, 4, 21), z_kopii=False)

    assert [(t.data, t.opis) for t in terminy] == [(date(2027, 4, 20), "Zaliczka PIT-36L za I kwartał 2027")]
    assert [p.identyfikator for p in zalegle if p.identyfikator.startswith("zalegle:Zaliczka PIT")] == [
        "zalegle:Zaliczka PIT-36L:2027-03:wpłata"
    ]


def test_platnosci_czerwiec_po_koncu_jest_nie_dotyczy(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob="kwartalne")

    wynik = uslugi_rozliczenie.platnosci_miesiaca(_cfg(tmp_path), conn, "2027-06", dzisiaj=DZIS)

    assert wplaty.RODZAJ_ZALICZKA_PIT not in [p.rodzaj for p in wynik.pozycje]
    assert wynik.informacje[0] == uslugi_okres.tekst_po_zakonczeniu(KONIEC, "2027-06")


def test_platnosci_marzec_przy_wplatach_miesiecznych_jest_nie_dotyczy(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob=None)

    wynik = uslugi_rozliczenie.platnosci_miesiaca(_cfg(tmp_path), conn, "2027-03", dzisiaj=DZIS)

    assert wplaty.RODZAJ_ZALICZKA_PIT not in [p.rodzaj for p in wynik.pozycje]
    assert wynik.informacje[0] == uslugi_okres.tekst_po_zakonczeniu(KONIEC, "2027-03")


def test_zakres_ile_odlozyc_po_koncu_zostaje_tylko_miesiac_3_kwartalu(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob="kwartalne")
    assert uslugi_ile_odlozyc._miesiace_zakresu(_cfg(tmp_path), conn, 2027, 12) == [
        "2027-01",
        "2027-02",
        "2027-03",
    ]


def test_zakres_ile_odlozyc_przy_wplatach_miesiecznych_konczy_sie_na_zakonczeniu(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob=None)
    assert uslugi_ile_odlozyc._miesiace_zakresu(_cfg(tmp_path), conn, 2027, 12) == ["2027-01", "2027-02"]


def test_wyliczenia_marzec_po_koncu_maja_karte_pit_z_kwota_kwartalna(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob="kwartalne")

    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(_cfg(tmp_path), conn, "2027-03")

    pit = wynik.pozycje[0]
    assert pit.nazwa == "PIT-36L"
    assert pit.kwota == Decimal("1520")
    assert wynik.nie_dotyczy == (uslugi_okres.tekst_skladki_po_zakonczeniu(KONIEC, "2027-03"),)
    assert wynik.razem == Decimal("1520")


def test_krok_4_marzec_po_koncu_jest_zablokowany_gdy_odmawia_zaliczka_kwartalna(tmp_path, conn, monkeypatch):
    # Odmowa PIT za miesiąc zakończenia (tu wstrzyknięta) blokuje krok 4 z powodem i zostaje w karcie z myślnikiem.
    _przygotuj(conn, zaliczki_sposob="kwartalne")
    monkeypatch.setattr(uslugi_rozliczenie, "_dane_pit_lub_powod", lambda *_a: (None, "odmowa testowa"))
    cfg = _cfg(tmp_path)

    assert uslugi_rozliczenie._stan_kroku_wyliczen_po_zakonczeniu(cfg, conn, "2027-03") == (
        "Zablokowane",
        "odmowa testowa",
    )
    karta = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2027-03").pozycje[0]
    assert karta.kwota is None
    assert karta.zastrzezenie == "odmowa testowa"


def test_krok_4_marzec_po_koncu_zakonczony_gdy_zaliczka_policzona(tmp_path, conn):
    _przygotuj(conn, zaliczki_sposob="kwartalne")

    assert uslugi_rozliczenie._stan_kroku_wyliczen_po_zakonczeniu(_cfg(tmp_path), conn, "2027-03") == (
        "Zakończone",
        "",
    )


def test_odmowa_ewidencji_vat_nie_chowa_pozycji_pit_w_wyliczeniach_i_platnosciach(tmp_path, conn, monkeypatch):
    # Styczeń przed końcem działalności, VAT czynny. Odmowa ewidencji (BladProgramuError) idzie do pozycji VAT
    # z kwotą nieznaną i powodem. PIT (10 000 zł × 19 % = 1 900 zł) zostaje widoczny, a suma jest myślnikiem.
    _przygotuj(conn, zaliczki_sposob=None, status_vat="czynny")
    powod = "Obniżenie VAT nieaktualne: wpis liczony z innego Z odmawia."

    def odmowa(*_a, **_k):
        raise NieprawidloweDaneError(powod, kod="jpk.obnizenie_nieaktualne")

    monkeypatch.setattr(uslugi_rozliczenie, "_kwoty_vat_wg_metody", odmowa)
    cfg = _cfg(tmp_path)

    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2027-01")
    pit, _skladka, vat = wyliczenia.pozycje
    assert pit.kwota == Decimal("1900")
    assert vat.kwota is None
    assert vat.zastrzezenie == powod
    assert wyliczenia.razem is None
    assert wyliczenia.razem_tekst == "—"

    platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2027-01", dzisiaj=DZIS)
    assert _pit(platnosci).kwota == Decimal("1900")
    vat_platnosci = next(p for p in platnosci.pozycje if p.rodzaj == "vat")
    assert vat_platnosci.kwota is None
    assert vat_platnosci.powod_braku_kwoty == powod
    assert platnosci.razem is None
    assert platnosci.pozostalo is None


def _przygotuj_ryczalt(cfg: Konfiguracja, conn: sqlite3.Connection) -> None:
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    for miesiac in (1, 2):
        uslugi_ryczalt.dodaj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            data_uzyskania=date(2026, miesiac, 10),
            kwota=Decimal("1000"),
            punkt="1",
            numer_dowodu=f"FV/{miesiac}",
            data_wpisu=date(2026, miesiac, 10),
            dzisiaj=date(2026, 4, 10),
            najem_prywatny=None,
        )


def test_platnosci_ryczalt_marzec_po_koncu_ma_kwote_kwartalna_i_termin_20_04(tmp_path, conn):
    cfg = _cfg(tmp_path, od=date(2026, 1, 1), koniec=date(2026, 2, 15))
    _przygotuj_ryczalt(cfg, conn)

    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-03", dzisiaj=date(2026, 4, 10))

    pozycja = next(p for p in wynik.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU)
    assert pozycja.kwota == Decimal("340")
    assert pozycja.termin == "2026-04-20"
    assert pozycja.tytul_przelewu.startswith("PPE 26K01")
    assert wplaty.RODZAJ_ZALICZKA_PIT not in [p.rodzaj for p in wynik.pozycje]

"""Środek trwały powyżej progu art. 22d ust. 1 PIT nie idzie kosztem do KPiR.

Próg liczy się od wartości początkowej z faktury: netto plus VAT, którego
nie odlicza się (art. 22g ust. 3 PIT). Do progu włącznie koszt wchodzi do
KPiR jak dotąd. Wszystkie oczekiwane kwoty są policzone ręcznie, nie przez
testowany kod.
Przepisy sprawdzone w tekście aktu: Dz.U. 2026 poz. 592 (tekst jednolity
ustawy o podatku dochodowym od osób fizycznych, obwieszczenie Marszałka
Sejmu z 17 kwietnia 2026 r., stan prawny na 1 kwietnia 2026 r.; aktualny
tekst jednolity potwierdzony przez ELI dla DU 1991/350).

Art. 22d ust. 1: „Podatnicy mogą nie dokonywać odpisów amortyzacyjnych od
składników majątku, o których mowa w art. 22a i 22b, których wartość
początkowa, określona zgodnie z art. 22g, nie przekracza 10 000 zł;
wydatki poniesione na ich nabycie stanowią wówczas koszty uzyskania
przychodów w miesiącu oddania ich do używania." — powyżej progu składnik
wchodzi do ewidencji (art. 22d ust. 2) i koszt powstaje odpisami.

Art. 22g ust. 3: „Za cenę nabycia uważa się kwotę należną zbywcy, powiększoną
o koszty związane z zakupem naliczone do dnia przekazania środka trwałego
(...) oraz pomniejszoną o podatek od towarów i usług, z wyjątkiem przypadków,
gdy zgodnie z odrębnymi przepisami podatek od towarów i usług nie stanowi
podatku naliczonego albo podatnikowi nie przysługuje obniżenie kwoty
należnego podatku o podatek naliczony albo zwrot różnicy podatku (...)". —
kwota należna minus VAT odliczony, czyli netto plus VAT nieodliczony.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import skrzynka
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu

NIP_DOSTAWCY = "1112223344"
POLOWA = Decimal("0.5")
ZERO = Decimal("0")
KOLUMNY_KOSZTU = ("12", "13", "14", "15")


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def _faktura(
    conn: sqlite3.Connection,
    *,
    nr: str,
    netto: str,
    vat: str,
    zrodlo: str = "ksef",
    sprzedawca: str = "Dostawca Testowy",
    data: str = "2026-08-05",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, status_walidacji_xsd
        ) VALUES (?, ?, ?, ?, '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', 'zakup.xml', ?, 'ok')
        """,
        (
            nr,
            f"FV/{nr}",
            NIP_DOSTAWCY,
            sprzedawca,
            data,
            data,
            data,
            data,
            netto,
            vat,
            str(Decimal(netto) + Decimal(vat)),
            zrodlo,
        ),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _ksieguj(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    faktura_id: int,
    *,
    kolumna: str = "13",
    odliczenie: str = "pelne",
    proporcja: Decimal | None = None,
    podstawa_czesciowego: str | None = None,
    srodek: bool = False,
    miesiac: str = "2026-08",
    rodzaj_samochodu: str | None = None,
) -> uslugi_kpir.WynikZaksiegowaniaZakupu:
    # Przy pojazd_86a bez `rodzaj_samochodu` program odmawia, gdy koszt wchodzi do KPiR (wartość do progu <= 10 000 zł).
    return uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac=miesiac,
        kolumna_kosztu=kolumna,
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego=podstawa_czesciowego,
        srodek_trwaly=srodek,
        samochod=None if rodzaj_samochodu is None else uslugi_kpir.samochod_zakupu_z_pol(rodzaj_samochodu, None),
    )


def _kolumny(conn: sqlite3.Connection, faktura_id: int) -> dict[str, Decimal]:
    """Kolumny kosztów KPiR wpisu z faktury: 12, 13, 14, 15 i ich suma 16."""
    wiersz = conn.execute(
        "SELECT kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, "
        "kol15_pozostale_wydatki, kol16_razem_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()
    return {nr: Decimal(w) for nr, w in zip(("12", "13", "14", "15", "16"), wiersz, strict=True)}


def _rejestr(conn: sqlite3.Connection, faktura_id: int) -> tuple[Decimal | None, ...]:
    wiersz = conn.execute(
        "SELECT k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_id,),
    ).fetchone()
    return tuple(Decimal(w) if w is not None else None for w in wiersz)


def _przyjmij_srodek(conn: sqlite3.Connection, wartosc: str, data: date) -> None:
    kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Ploter", "491", data, Decimal(wartosc), Decimal("0.20")
    )


def test_srodek_12300_netto_nie_wchodzi_do_kpir_jako_koszt(conn, cfg):
    # 12 300 zł netto, VAT 2 829 zł, pełne odliczenie: wartość początkowa 12 300 zł > 10 000 zł.
    f = _faktura(conn, nr="S1", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    assert _kolumny(conn, f)["13"] == Decimal("0")


def test_srodek_12300_koszt_idzie_odpisem_wedlug_stawki_raz(conn, cfg):
    f = _faktura(conn, nr="S2", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    srodek_id = kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Serwer",
        "491",
        date(2026, 8, 5),
        Decimal("12300.00"),
        Decimal("0.20"),
    )
    # 12 300 × 0,20 = 2 460 rocznie, 205,00 miesięcznie; pierwsza rata miesiąc po przyjęciu.
    kpir_srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    odpis = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'odpis_amortyzacyjny' AND zrodlo_id = ?",
        (srodek_id,),
    ).fetchone()
    assert Decimal(odpis[0]) == Decimal("205.00")
    # Cały plan sumuje się do wartości początkowej: koszt raz, nie 24 600.
    plan = kpir_srodki_trwale.plan_odpisow(conn, srodek_id)
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("12300.00")
    assert _kolumny(conn, f)["13"] == Decimal("0")


@pytest.mark.parametrize(
    ("netto", "vat", "odliczenie", "proporcja", "kol13"),
    [
        # Dokładnie 10 000,00 zł wartości początkowej: próg nie jest przekroczony, koszt zostaje.
        ("10000.00", "2300.00", "pelne", None, "10000.00"),
        # Grosz ponad próg: koszt znika z KPiR.
        ("10000.01", "2300.00", "pelne", None, "0.00"),
        ("9999.99", "2299.99", "pelne", None, "9999.99"),
        # Wartość początkowa 10 000,00 zł przez VAT nieodliczony: nadal koszt, a koszt to
        # netto plus cały VAT nieodliczony (VAT nieodliczony idzie do kosztu także bez flagi).
        ("9999.99", "0.01", "brak", None, "10000.00"),
        # Wartość początkowa 10 000,01 zł: powyżej progu.
        ("9999.99", "0.02", "brak", None, "0.00"),
        # Brak odliczenia: 9 000 zł netto + 2 070 zł VAT nieodliczonego = 11 070 zł.
        ("9000.00", "2070.00", "brak", None, "0.00"),
        # Ten sam zakup z pełnym odliczeniem: wartość 9 000 zł, koszt zostaje.
        ("9000.00", "2070.00", "pelne", None, "9000.00"),
        # Połowa VAT nieodliczona: 1 035 zł, wartość 10 035 zł.
        ("9000.00", "2070.00", "czesciowe", POLOWA, "0.00"),
        # Zaokrąglenie: 0,03 × 0,5 = 0,015 → 0,02 odliczone, 0,01 nieodliczone, wartość 10 000,00 zł.
        ("9999.99", "0.03", "czesciowe", POLOWA, "10000.00"),
    ],
)
def test_prog_liczy_sie_od_wartosci_poczatkowej_z_vat_nieodliczonym(
    conn, cfg, netto, vat, odliczenie, proporcja, kol13
):
    f = _faktura(conn, nr="P1", netto=netto, vat=vat)
    _ksieguj(
        conn,
        cfg,
        f,
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego="pojazd_86a" if odliczenie == "czesciowe" else None,
        srodek=True,
        # Test bada wartość do progu, nie limit: przy pojazd_86a rodzaj podany wprost (`bez_limitu`). Powyżej progu
        # ten rodzaj nie zmienia kosztu (koszt zero), poniżej nie zmienia kwoty, bo limit `bez_limitu` jej nie ogranicza.
        rodzaj_samochodu="bez_limitu",
    )
    assert _kolumny(conn, f)["13"] == Decimal(kol13)


@pytest.mark.parametrize("kolumna", KOLUMNY_KOSZTU)
def test_powyzej_progu_zeruje_kazda_kolumne_kosztu_i_kol16(conn, cfg, kolumna):
    """Próg działa w każdej kolumnie kosztów, nie tylko w domyślnej 13. Kolumna
    16 sumuje wyłącznie kol. 14 i 15, więc zero powyżej progu to zero wszędzie."""
    f = _faktura(conn, nr=f"G{kolumna}", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, kolumna=kolumna, srodek=True)
    assert _kolumny(conn, f) == {nr: ZERO for nr in ("12", "13", "14", "15", "16")}


@pytest.mark.parametrize("kolumna", KOLUMNY_KOSZTU)
def test_do_progu_koszt_trafia_do_wybranej_kolumny_a_kol16_to_14_plus_15(conn, cfg, kolumna):
    f = _faktura(conn, nr=f"D{kolumna}", netto="9000.00", vat="2070.00")
    _ksieguj(conn, cfg, f, kolumna=kolumna, srodek=True)
    kol = _kolumny(conn, f)
    assert kol[kolumna] == Decimal("9000.00")
    for nr in KOLUMNY_KOSZTU:
        if nr != kolumna:
            assert kol[nr] == ZERO
    # Kol. 16 = kol. 14 + kol. 15 (`kpir.model.zaksieguj_fakture_zakupu`).
    assert kol["16"] == (Decimal("9000.00") if kolumna in ("14", "15") else ZERO)


def test_srodek_bez_flagi_nie_zmienia_kosztu_powyzej_progu(conn, cfg):
    f = _faktura(conn, nr="P2", netto="20000.00", vat="4600.00")
    _ksieguj(conn, cfg, f, srodek=False)
    assert _kolumny(conn, f)["13"] == Decimal("20000.00")


def test_srodek_netto_nie_wchodzi_do_kpir_jako_koszt(conn, cfg):
    # Netto 20 000 zł, pełne odliczenie: wartość początkowa 20 000 zł > 10 000 zł, koszt tylko odpisami (art. 22d ust. 1 PIT).
    f = _faktura(conn, nr="P3", netto="20000.00", vat="4600.00")
    _ksieguj(conn, cfg, f, srodek=True)
    assert _kolumny(conn, f)["13"] == Decimal("0")
    assert _rejestr(conn, f) == (Decimal("20000.00"), Decimal("4600.00"), None, None)


def test_srodek_powyzej_progu_wpis_ma_fakt_bez_polecenia_i_faktura_zaksiegowana(conn, cfg):
    f = _faktura(conn, nr="P4", netto="20000.00", vat="4600.00")
    wynik = _ksieguj(conn, cfg, f, srodek=True)
    assert wynik.wpis_id is not None
    opis, suma = conn.execute(
        "SELECT kol8_opis, kol16_razem_wydatki FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()
    assert opis.endswith("— środek trwały powyżej progu: koszt odpisami")
    # Polecenie dla użytkownika idzie w wyniku operacji, nie do opisu KPiR (JPK K_6).
    assert "przyjmij" not in opis
    assert Decimal(suma) == Decimal("0")
    status = conn.execute(
        "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = ?", (f,)
    ).fetchone()[0]
    assert status == "zaksiegowana"


def test_dlugi_opis_miesci_sie_w_256_i_zachowuje_dopisek(conn, cfg):
    """Nazwa sprzedawcy o długości przekraczającej limit pola K_6 / K_5A (256
    znaków, `TZnakowyJPK`) jest skracana; dopisek o progu zostaje w całości."""
    dluga = "Spółka " * 60
    f = _faktura(conn, nr="P4L", netto="12300.00", vat="2829.00", sprzedawca=dluga)
    wynik = _ksieguj(conn, cfg, f, srodek=True)
    (opis,) = conn.execute(
        "SELECT kol8_opis FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()
    assert len(opis) <= kpir_model.MAKS_OPIS_KPIR
    assert opis.endswith(kpir_model._OPIS_SRODKA_POWYZEJ_PROGU)
    assert opis.startswith("Zakup — Spółka")


def test_wynik_powyzej_progu_niesie_zero_kosztu_i_wartosc_poczatkowa(conn, cfg):
    f = _faktura(conn, nr="W1", netto="12300.00", vat="2829.00")
    wynik = _ksieguj(conn, cfg, f, srodek=True)
    assert wynik.koszt_w_kpir == Decimal("0")
    assert wynik.wartosc_poczatkowa == Decimal("12300.00")
    assert wynik.wartosc_powyzej_progu is True
    assert wynik.opis_kosztu == (
        "Koszt w KPiR: 0.00 zł. Wartość początkowa środka 12300.00 zł przekracza 10000 zł "
        "(art. 22d ust. 1 ustawy o PIT): koszt powstanie odpisami, gdy środek zostanie "
        f"przyjęty w ewidencji środków trwałych (kpir srodek-trwaly przyjmij --wartosc 12300.00 --faktura-id {f}). "
        "Do tego czasu pozycja zostaje w skrzynce pracy."
    )


def test_polecenie_przyjecia_niesie_id_faktury_nie_wpisu(conn, cfg):
    """Polecenie przyjęcia zamyka pozycję skrzynki tylko z `--faktura-id` tej faktury. Id wpisu KPiR to inna liczba
    (faktura #2, wpis #3: wpis #1 to remanent z fixtury, wpis #2 to zakup W0), więc napis musi nieść id faktury, a nie
    wpisu. Bez zaksięgowania W0 wpis i faktura miałyby ten sam numer #2 i asercja nic by nie rozstrzygała."""
    w0 = _faktura(conn, nr="W0", netto="100.00", vat="23.00")
    _ksieguj(conn, cfg, w0)
    f = _faktura(conn, nr="W5", netto="12300.00", vat="2829.00")
    wynik = _ksieguj(conn, cfg, f, srodek=True)
    assert wynik.wpis_id != f
    assert wynik.faktura_zakupu_id == f
    assert wynik.opis_kosztu.endswith(
        f"(kpir srodek-trwaly przyjmij --wartosc 12300.00 --faktura-id {f}). Do tego czasu pozycja zostaje w skrzynce pracy."
    )


def test_wynik_do_progu_ma_koszt_i_bez_ostrzezenia(conn, cfg):
    f = _faktura(conn, nr="W2", netto="9000.00", vat="2070.00")
    wynik = _ksieguj(conn, cfg, f, srodek=True)
    assert wynik.koszt_w_kpir == Decimal("9000.00")
    assert wynik.wartosc_poczatkowa == Decimal("9000.00")
    assert wynik.wartosc_powyzej_progu is False
    assert wynik.opis_kosztu == "Koszt w KPiR: 9000.00 zł."


def test_zakup_powyzej_progu_bez_flagi_zostaje_kosztem_i_ostrzega(conn, cfg):
    f = _faktura(conn, nr="W3", netto="20000.00", vat="4600.00")
    wynik = _ksieguj(conn, cfg, f, srodek=False)
    assert wynik.koszt_w_kpir == Decimal("20000.00")
    assert wynik.wartosc_poczatkowa is None
    assert wynik.wartosc_powyzej_progu is True
    assert "Jeśli to środek trwały" in wynik.opis_kosztu
    assert "Program nie cofa zaksięgowanej faktury" in wynik.opis_kosztu


def test_zakup_do_progu_bez_flagi_nie_ostrzega(conn, cfg):
    f = _faktura(conn, nr="W4", netto="9000.00", vat="2070.00")
    wynik = _ksieguj(conn, cfg, f, srodek=False)
    assert wynik.wartosc_powyzej_progu is False
    assert wynik.opis_kosztu == "Koszt w KPiR: 9000.00 zł."


def test_zdarzenie_dziennika_ma_netto_w_kwota_a_koszt_osobno(conn, cfg):
    f = _faktura(conn, nr="D1", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_faktury_zakupu'"
    ).fetchone()
    dane = json.loads(wiersz[0])
    assert Decimal(dane["kwota"]) == Decimal("12300.00")
    assert Decimal(dane["koszt_w_kpir"]) == Decimal("0")
    assert dane["srodek_trwaly"] is True


def test_srodek_czesciowe_bez_proporcji_odmawia_bez_wpisu(conn, cfg):
    f = _faktura(conn, nr="P5", netto="12300.00", vat="2829.00")
    with pytest.raises(NieprawidloweDaneError):
        _ksieguj(
            conn, cfg, f, odliczenie="czesciowe", proporcja=None, podstawa_czesciowego="pojazd_86a", srodek=True
        )
    liczba = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    assert liczba == 0


def test_korekta_ze_znakiem_minus_nie_wchodzi_jako_srodek(conn, cfg):
    f = _faktura(conn, nr="SK13", netto="-12300.00", vat="-2829.00")
    with pytest.raises(NieprawidloweDaneError, match="korygująca"):
        _ksieguj(conn, cfg, f, srodek=True)
    liczba = conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0]
    assert liczba == 0


def test_zakup_spoza_ksef_prog_liczy_sie_od_netto_pln(conn):
    # Kwota netto w walucie 2 500 EUR × 4,3000 = 10 750,00 zł: powyżej progu w złotych.
    f = _faktura(conn, nr="POZA-KSEF/P6/1", netto="2500.00", vat="0.00", zrodlo="poza_ksef")
    conn.execute(
        "UPDATE faktura_zakupu SET waluta = 'EUR', kurs_nbp = '4.3000', "
        "tabela_nbp = '149/A/NBP/2026', netto_pln = '10750.00' WHERE id = ?",
        (f,),
    )
    conn.commit()
    wynik = kpir_model.zaksieguj_fakture_zakupu(
        conn, f, miesiac="2026-08", kolumna_kosztu="13", srodek_trwaly=True
    )
    assert wynik is not None
    kol13 = conn.execute(
        "SELECT kol13_koszty_uboczne_zakupu FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)
    ).fetchone()[0]
    assert Decimal(kol13) == Decimal("0")
    assert wynik.wartosc_powyzej_progu is True


def test_domena_odmawia_ujemnego_vat_nieodliczonego(conn):
    f = _faktura(conn, nr="P7", netto="12300.00", vat="2829.00")
    with pytest.raises(ValueError, match="nie może być ujemny"):
        kpir_model.zaksieguj_fakture_zakupu(
            conn,
            f,
            miesiac="2026-08",
            kolumna_kosztu="13",
            srodek_trwaly=True,
            vat_nieodliczony=Decimal("-1"),
        )


@pytest.mark.parametrize(
    ("vat", "odliczenie", "proporcja", "oczekiwane"),
    [
        ("230.00", "pelne", None, "0.00"),
        ("230.00", "brak", None, "230.00"),
        ("230.00", "czesciowe", POLOWA, "115.00"),
        ("0.03", "czesciowe", POLOWA, "0.01"),
    ],
)
def test_vat_nieodliczony_wartosci_reczne(vat, odliczenie, proporcja, oczekiwane):
    assert rv_model.vat_nieodliczony(Decimal(vat), odliczenie, proporcja) == Decimal(oczekiwane)


@pytest.mark.parametrize(
    ("odliczenie", "proporcja"),
    [("czesciowe", None), ("czesciowe", Decimal("1")), ("pelne", POLOWA)],
)
def test_vat_nieodliczony_odmawia_zlej_proporcji(odliczenie, proporcja):
    with pytest.raises(ValueError):
        rv_model.vat_nieodliczony(Decimal("230.00"), odliczenie, proporcja)


# --- skrzynka pracy: pozycja zamyka się tylko powiązaniem z fakturą ---


def _przyjmij_z_faktura(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    faktura_id: int | None,
    wartosc: str,
    data: date,
) -> None:
    uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        nazwa="Ploter",
        kst="491",
        data_przyjecia=data,
        wartosc_poczatkowa=Decimal(wartosc),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura_id,
    )


def _pozycje_ids(conn: sqlite3.Connection) -> list[str]:
    return [p.identyfikator for p in skrzynka._pozycje_srodkow_do_przyjecia(conn)]


def test_skrzynka_pokazuje_zakup_powyzej_progu_bez_powiazanego_srodka(conn, cfg):
    f = _faktura(conn, nr="SK1", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    pozycje = skrzynka._pozycje_srodkow_do_przyjecia(conn)
    assert len(pozycje) == 1, pozycje
    (pozycja,) = pozycje
    assert pozycja.identyfikator == f"kontrola:srodek-do-przyjecia:{f}"
    assert (pozycja.kategoria, pozycja.waga) == ("Do decyzji", "Wysoki")
    assert pozycja.cel_nawigacji == "Środki trwałe"
    assert "15129.00" not in pozycja.zdanie  # brutto nie jest wartością
    assert "12300.00" in pozycja.tytul
    assert f"--faktura-id {f}" in pozycja.naprawa
    assert "nie-srodek" in pozycja.naprawa


def test_skrzynka_zamyka_pozycje_srodkiem_powiazanym_z_faktura_o_innej_wartosci(conn, cfg):
    # Transport i montaż wchodzą do wartości początkowej (art. 22g ust. 1 PIT):
    # środek za 13 500 zł przy fakturze 12 300 + VAT 2 829 zł nie ma być równy kwocie.
    f = _faktura(conn, nr="SK2", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    _przyjmij_z_faktura(conn, cfg, f, "13500.00", date(2026, 8, 5))
    assert skrzynka._pozycje_srodkow_do_przyjecia(conn) == ()


def test_skrzynka_zamyka_pozycje_srodkiem_przyjetym_przed_data_faktury(conn, cfg):
    # Dostawa 28.12, faktura 03.01: środek przyjęty do używania przed datą faktury.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2026, 12, 31), wartosc=Decimal("0")
    )
    f = _faktura(conn, nr="SK3", netto="12300.00", vat="2829.00", data="2027-01-03")
    _ksieguj(conn, cfg, f, srodek=True, miesiac="2027-01")
    _przyjmij_z_faktura(conn, cfg, f, "12300.00", date(2026, 12, 28))
    assert skrzynka._pozycje_srodkow_do_przyjecia(conn) == ()


def test_skrzynka_cudzy_srodek_o_tej_samej_wartosci_nie_zamyka_pozycji(conn, cfg):
    # Środek bez powiązania (leasing, zakup z innego źródła) o tej samej kwocie
    # nie jest tym zakupem: pozycja zostaje.
    f = _faktura(conn, nr="SK4", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    _przyjmij_z_faktura(conn, cfg, None, "12300.00", date(2026, 8, 6))
    assert _pozycje_ids(conn) == [f"kontrola:srodek-do-przyjecia:{f}"]


def test_skrzynka_dwa_zakupy_o_tej_samej_wartosci_kazdy_wymaga_wlasnego_srodka(conn, cfg):
    f1 = _faktura(conn, nr="SK5A", netto="12300.00", vat="2829.00")
    f2 = _faktura(conn, nr="SK5B", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f1, srodek=True)
    _ksieguj(conn, cfg, f2, srodek=True)
    _przyjmij_z_faktura(conn, cfg, f2, "12300.00", date(2026, 8, 6))
    assert _pozycje_ids(conn) == [f"kontrola:srodek-do-przyjecia:{f1}"]


def test_przyjecie_odmawia_wartosci_nizszej_niz_netto_plus_vat_nieodliczony(conn, cfg):
    f = _faktura(conn, nr="SK6", netto="9000.00", vat="2070.00")
    _ksieguj(conn, cfg, f, odliczenie="brak", srodek=True)
    # netto + VAT nieodliczony = 11 070 zł; 9 000 zł to za mało.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przyjmij_z_faktura(conn, cfg, f, "9000.00", date(2026, 8, 6))
    assert blad.value.kod == "kpir.wartosc_srodka_za_niska"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0
    assert _pozycje_ids(conn) == [f"kontrola:srodek-do-przyjecia:{f}"]


def test_przyjecie_z_wartoscia_rowna_minimum_zamyka_pozycje(conn, cfg):
    f = _faktura(conn, nr="SK7", netto="9000.00", vat="2070.00")
    _ksieguj(conn, cfg, f, odliczenie="brak", srodek=True)
    _przyjmij_z_faktura(conn, cfg, f, "11070.00", date(2026, 8, 6))
    assert skrzynka._pozycje_srodkow_do_przyjecia(conn) == ()


def test_faktura_nie_moze_miec_dwoch_srodkow(conn, cfg):
    f = _faktura(conn, nr="SK8", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    _przyjmij_z_faktura(conn, cfg, f, "12300.00", date(2026, 8, 6))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przyjmij_z_faktura(conn, cfg, f, "13000.00", date(2026, 8, 7))
    assert blad.value.kod == "kpir.faktura_juz_przypisana_srodkowi"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 1


def test_przyjecie_srodka_z_faktury_w_kwarantannie_xsd_odmawia(conn, cfg):
    """Od przyjętego środka idą odpisy do KPiR, więc faktura z błędem XSD nie może go założyć."""
    f = _faktura(conn, nr="SK13", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    conn.execute("UPDATE faktura_zakupu SET status_walidacji_xsd = 'blad' WHERE id = ?", (f,))
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przyjmij_z_faktura(conn, cfg, f, "12300.00", date(2026, 8, 6))
    assert blad.value.kod == "faktury.faktura_zakupu_xsd"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_przyjecie_z_faktura_bez_flagi_srodka_odmawia(conn, cfg):
    f = _faktura(conn, nr="SK9", netto="9000.00", vat="2070.00")
    _ksieguj(conn, cfg, f, srodek=False)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przyjmij_z_faktura(conn, cfg, f, "11070.00", date(2026, 8, 6))
    assert blad.value.kod == "kpir.srodek_bez_faktury"


def test_nie_srodek_zamyka_pozycje_wpisem_w_dzienniku_bez_zmiany_kosztu(conn, cfg):
    f = _faktura(conn, nr="SK10", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    koszt_przed = _kolumny(conn, f)
    uslugi_kpir.oznacz_zakup_jako_nie_srodek(
        conn,
        kontekst=kontekst_testowy(),
        faktura_zakupu_id=f,
        uzasadnienie="materiał zużyty w produkcji",
    )
    assert skrzynka._pozycje_srodkow_do_przyjecia(conn) == ()
    assert _kolumny(conn, f) == koszt_przed  # koszt w KPiR bez zmian
    wpis = conn.execute(
        "SELECT operacja, encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'zakup_nie_srodek'"
    ).fetchone()
    assert wpis[1] == f
    assert json.loads(wpis[2])["uzasadnienie"] == "materiał zużyty w produkcji"


def test_nie_srodek_bez_uzasadnienia_odmawia_bez_wpisu(conn, cfg):
    f = _faktura(conn, nr="SK11", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.oznacz_zakup_jako_nie_srodek(
            conn, kontekst=kontekst_testowy(), faktura_zakupu_id=f, uzasadnienie="   "
        )
    assert blad.value.kod == "kpir.brak_uzasadnienia"
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_nie_srodek'"
    ).fetchone()[0] == 0
    assert len(skrzynka._pozycje_srodkow_do_przyjecia(conn)) == 1


def test_nie_srodek_dla_faktury_ze_srodkiem_odmawia(conn, cfg):
    f = _faktura(conn, nr="SK12", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    _przyjmij_z_faktura(conn, cfg, f, "12300.00", date(2026, 8, 6))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.oznacz_zakup_jako_nie_srodek(
            conn, kontekst=kontekst_testowy(), faktura_zakupu_id=f, uzasadnienie="pomyłka"
        )
    assert blad.value.kod == "kpir.faktura_juz_przypisana_srodkowi"


def test_zakup_zagraniczny_z_flaga_trafia_do_skrzynki(conn, cfg):
    # Import usług z flagą środka: dawniej `zrodlo = 'ksef'` wykluczało go z pozycji.
    # Ścieżka prawdziwa: rejestr VAT z flagą (import usług), potem księgowanie.
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo,
            netto_pln, podatek_import_pln, kraj_dostawcy, dostawca_nr_vat, kurs_nbp,
            tabela_nbp, data_zaplaty, data_wykonania, data_obowiazku, netto_vat_pln
        ) VALUES ('POZA-KSEF/IE1234567FA/ZG1', 'ZG1', '', 'Dostawca Alfa', '1122003017',
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  '12300.00', '0', '12300.00', 'PLN', '', 'poza_ksef',
                  '12300.00', '2829.00', 'IE', 'IE1234567FA', NULL, NULL, '2026-08-05',
                  '2026-08-05', '2026-08-05', '12300.00')
        """
    )
    conn.commit()
    f = db.wymagany_lastrowid(cur)
    from eliczydlo.rejestr_vat import import_uslug

    conn.execute("UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = 'pelne' WHERE id = ?", (f,))
    import_uslug.zasilanie_import_uslug(conn, f, srodek_trwaly=True)
    kpir_model.zaksieguj_fakture_zakupu(
        conn, f, miesiac="2026-08", kolumna_kosztu="15", srodek_trwaly=True
    )
    assert _pozycje_ids(conn) == [f"kontrola:srodek-do-przyjecia:{f}"]
    # Netto 12 300 zł, VAT importu odliczony w pełni: wartość początkowa 12 300 zł, nie tylko identyfikator pozycji.
    assert [p.wartosc for p in uslugi_kpir.zakupy_bez_przyjetego_srodka(conn)] == [Decimal("12300.00")]


def test_zakup_zagraniczny_z_vat_obcym_do_kosztow_liczy_go_w_wartosci_srodka(conn, cfg):
    # Import usług 9 000 zł netto, VAT importu 2 070 zł odliczony w pełni, polski VAT sprzedawcy 2 000 zł wybrany do
    # kosztów. Cena nabycia (art. 22g ust. 3 PIT) to 9 000 + 2 000 = 11 000 zł, bo VAT importu nie jest nieodliczony.
    # 11 000 zł > 10 000 zł: koszt w KPiR zero, środek. Skrzynka i przyjęcie liczą 11 000 zł, nie samo netto 9 000 zł.
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo,
            netto_pln, podatek_import_pln, kraj_dostawcy, dostawca_nr_vat, kurs_nbp,
            tabela_nbp, data_zaplaty, data_wykonania, data_obowiazku, netto_vat_pln,
            vat_obcy_pln, vat_obcy_do_kosztow
        ) VALUES ('POZA-KSEF/IE1234567FA/ZG3', 'ZG3', '', 'Dostawca Alfa', '1122003017',
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  '9000.00', '0', '9000.00', 'PLN', '', 'poza_ksef',
                  '9000.00', '2070.00', 'IE', 'IE1234567FA', NULL, NULL, '2026-08-05',
                  '2026-08-05', '2026-08-05', '9000.00', '2000.00', 1)
        """
    )
    conn.commit()
    f = db.wymagany_lastrowid(cur)
    from eliczydlo.rejestr_vat import import_uslug

    conn.execute("UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = 'pelne' WHERE id = ?", (f,))
    import_uslug.zasilanie_import_uslug(conn, f, srodek_trwaly=True)
    kpir_model.zaksieguj_fakture_zakupu(conn, f, miesiac="2026-08", kolumna_kosztu="15", srodek_trwaly=True)

    assert _kolumny(conn, f)["15"] == Decimal("0")
    (pozycja,) = uslugi_kpir.zakupy_bez_przyjetego_srodka(conn)
    assert pozycja.wartosc == Decimal("11000.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _przyjmij_z_faktura(conn, cfg, f, "9000.00", date(2026, 8, 6))
    assert blad.value.kod == "kpir.wartosc_srodka_za_niska"
    _przyjmij_z_faktura(conn, cfg, f, "11000.00", date(2026, 8, 6))
    assert _pozycje_ids(conn) == []


def test_import_uslug_z_flaga_srodka_idzie_do_k40_k41(conn, cfg):
    # Ta sama reguła co KSeF: środek to K_40/K_41, zwykły zakup to K_42/K_43.
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo,
            netto_pln, podatek_import_pln, kraj_dostawcy, dostawca_nr_vat, kurs_nbp,
            tabela_nbp, data_zaplaty, data_wykonania, data_obowiazku, netto_vat_pln
        ) VALUES ('POZA-KSEF/IE1234567FA/ZG2', 'ZG2', '', 'Dostawca Alfa', '1122003017',
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  '12300.00', '0', '12300.00', 'PLN', '', 'poza_ksef',
                  '12300.00', '2829.00', 'IE', 'IE1234567FA', NULL, NULL, '2026-08-05',
                  '2026-08-05', '2026-08-05', '12300.00')
        """
    )
    conn.commit()
    f = db.wymagany_lastrowid(cur)
    from eliczydlo.rejestr_vat import import_uslug

    conn.execute("UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = 'pelne' WHERE id = ?", (f,))
    import_uslug.zasilanie_import_uslug(conn, f, srodek_trwaly=True)
    k40_41 = conn.execute(
        "SELECT k_40, k_41, k_42, k_43, srodek_trwaly FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (f,),
    ).fetchone()
    assert (k40_41[0], k40_41[1], k40_41[2], k40_41[3], k40_41[4]) == ("12300.00", "2829.00", None, None, 1)


def test_opis_zakupu_bez_miejsca_na_nazwe_nie_dopisuje_wielokropka():
    # Prefiks i ogon wypełniają cały limit: nazwa znika, a opis ma dokładnie limit znaków.
    prefiks = "P" * 100
    ogon = "O" * (kpir_model.MAKS_OPIS_KPIR - 100)
    opis = kpir_model._opis_zakupu(prefiks, "Dostawca", ogon)
    assert opis == prefiks + ogon
    assert len(opis) == kpir_model.MAKS_OPIS_KPIR
    assert "\u2026" not in opis


def test_opis_zakupu_z_jednym_wolnym_znakiem_skraca_do_wielokropka():
    prefiks = "P" * 100
    ogon = "O" * (kpir_model.MAKS_OPIS_KPIR - 101)
    opis = kpir_model._opis_zakupu(prefiks, "Dostawca", ogon)
    assert opis == prefiks + "\u2026" + ogon
    assert len(opis) == kpir_model.MAKS_OPIS_KPIR


def test_naprawa_srodka_podaje_stawke_jako_ulamek_ktory_program_przyjmuje(conn, cfg):
    # Program odrzuca stawkę spoza (0, 1]: `20%` nie jest liczbą, a `20` wypada poza przedział.
    # Podpowiedź musi podawać ułamek, a nie procent.
    f = _faktura(conn, nr="SK13", netto="12300.00", vat="2829.00")
    _ksieguj(conn, cfg, f, srodek=True)
    (pozycja,) = skrzynka._pozycje_srodkow_do_przyjecia(conn)
    assert "--stawka <ułamek, np. 0.20>" in pozycja.naprawa
    assert "20%" not in pozycja.naprawa

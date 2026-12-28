"""Zwolnienie z VAT (art. 113 ustawy o VAT): WDT i eksport w limicie, dostawa środka
trwałego poza limitem, wyłączenia z ust. 13 w profilu, VAT-R w terminarzu.

Rachunek ręczny: limit 2026 i 2027 to 240 000,00 zł (rejestr reguł). Przekroczenie to suma
większa od limitu, więc 240 000,00 zł samo go nie przekracza. Dane faktur są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zwolnienie_vat
from tests.conftest import NIP_TESTOWY, zasiej_zbieg_tytulow
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy
from tests.test_uslugi_zwolnienie_vat import _cfg, _faktura_do_ostrzezenia, _profil_zwolniony, _sprzedaz, _zw_113

DZISIAJ = date(2026, 8, 29)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zapisz_profil(
    conn: sqlite3.Connection,
    *,
    status: str,
    wylaczenia: tuple[str, ...] = (),
    od: date = date(2026, 1, 1),
) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="skala",
        status_vat=status,
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
        wylaczenia_art113=wylaczenia,
    )


# --- limit: WDT i eksport (art. 113 ust. 1 w zw. z art. 2 pkt 22) ------------------


def test_wdt_w_limicie_odbiera_zwolnienie_od_nastepnego_roku(conn, tmp_path: Path):
    # Ręcznie: 200 000,00 (K_19) + 50 000,00 (K_21) = 250 000,00 > 240 000,00 w 2026 r.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00", numer="FV/2026/1", data="2026-03-10")
    _sprzedaz(conn, "0 WDT", "50000.00", numer="FV/2026/2", data="2026-09-05")

    utrata = zwolnienie_vat.utrata_z_roku_poprzedniego(_cfg(tmp_path), conn, rok=2027)

    assert utrata is not None
    assert utrata.suma == Decimal("250000.00")


def test_eksport_w_limicie_odbiera_zwolnienie_od_nastepnego_roku(conn, tmp_path: Path):
    # Ręcznie: 200 000,00 (K_19) + 50 000,00 (K_22) = 250 000,00 > 240 000,00 w 2026 r.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00", numer="FV/2026/1", data="2026-03-10")
    _sprzedaz(conn, "0 EX", "50000.00", numer="FV/2026/2", data="2026-09-05")

    utrata = zwolnienie_vat.utrata_z_roku_poprzedniego(_cfg(tmp_path), conn, rok=2027)

    assert utrata is not None
    assert utrata.suma == Decimal("250000.00")


def test_samo_200_000_krajowych_zostawia_zwolnienie(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00", numer="FV/2026/1", data="2026-03-10")

    assert zwolnienie_vat.utrata_z_roku_poprzedniego(_cfg(tmp_path), conn, rok=2027) is None


# --- limit: dostawa środka trwałego poza limitem (art. 113 ust. 2 pkt 3) ----------


def _srodek_sprzedany_z_faktury(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Składnik przyjęty w 2026 r. i zbyty fakturą `faktura_id` z 20.09.2026 r.
    Przychód zbycia trafia do KPiR z numerem faktury jako źródłem, tak jak przy wystawieniu."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Maszyna do szycia",
        kst="465",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        # Stawka z Wykazu dla KŚT 465 (14 %). Wyższa wymaga art. 22i ust. 2 PIT, którego program nie wybiera za podatnika.
        stawka_amortyzacji_roczna=Decimal("0.14"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    wpis_id = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta=NIP_TESTOWY,
        nazwa_kontrahenta="Nabywca sp. z o.o.",
        opis="Faktura FV/2026/2",
        kwota_netto=Decimal("30000"),
        nip_pracodawcow=[],
        zrodlo_id=faktura_id,
    )
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="FV/2026/2",
        przychod_z_kpir_wpisu_id=wpis_id,
    )


def test_sprzedaz_srodka_trwalego_nie_wlicza_sie_do_limitu(conn, tmp_path: Path):
    # Ręcznie: 230 000,00 zł sprzedaży + 30 000,00 zł środka trwałego = 260 000,00 zł.
    # Bez wyłączenia suma przekroczyłaby limit; bez środka trwałego zostaje 230 000,00 zł.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "230000.00", numer="FV/2026/1", data="2026-03-10")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-09-20", pozycje=(("zw", "30000.00", "0.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _srodek_sprzedany_z_faktury(conn, faktura_id)

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=2026, dzisiaj=DZISIAJ)

    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    assert licznik.uzycie == Decimal("230000.00")
    assert licznik.utrata is None


def test_faktura_wielopozycyjna_z_zbyciem_nie_orzeka_utraty(conn, tmp_path: Path):
    # Dwie pozycje na fakturze: program nie zna kwoty samego składnika, a cała faktura wchodzi do sumy.
    # Ręcznie: 230 000 + 30 000 = 260 000 > 240 000. Gdyby 30 000 to była sprzedaż składnika, limit
    # by nie przekroczył (230 000 ≤ 240 000). Program tego nie wie, więc nie orzeka utraty, tylko to pokazuje.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "230000.00", numer="FV/2026/1", data="2026-03-10")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/2",
        data="2026-09-20",
        pozycje=(("zw", "15000.00", "0.00"), ("zw", "15000.00", "0.00")),
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _srodek_sprzedany_z_faktury(conn, faktura_id)

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=2026, dzisiaj=DZISIAJ)

    assert isinstance(licznik, zwolnienie_vat.NieustalonaUtrata)
    assert licznik.przekroczenie.numer == "FV/2026/2"
    assert licznik.przekroczenie.suma == Decimal("260000.00")
    assert "kilka pozycji" in licznik.zdanie(spolka=False, status_w_configu=True)


def test_ostrzezenie_po_niepewnym_zbyciu_mowi_o_fakturze_a_nie_o_profilu(conn, tmp_path: Path):
    # To samo zbycie co wyżej (FV/2026/2 z 20.09.2026). Od tego dnia status jest nieustalony z powodu faktury,
    # a nie braku profilu, więc faktura zw z 5.10.2026 dostaje ostrzeżenie o fakturze.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "230000.00", numer="FV/2026/1", data="2026-03-10")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/2",
        data="2026-09-20",
        pozycje=(("zw", "15000.00", "0.00"), ("zw", "15000.00", "0.00")),
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _srodek_sprzedany_z_faktury(conn, faktura_id)

    zw = _faktura_do_ostrzezenia(date(2026, 10, 5), "100.00")
    ostrzezenia = zwolnienie_vat.ostrzezenia_dla_faktury(_cfg(tmp_path), conn, zw)

    assert len(ostrzezenia) == 1
    assert "kilka pozycji" in ostrzezenia[0]
    assert "profil" not in ostrzezenia[0]


def test_niepewne_zbycie_nie_daje_granicy_zw_po_utracie_ani_pewnego_prawa(conn, tmp_path: Path):
    # Ręcznie: 230 000,00 zł sprzedaży (FV/2026/1) + FV/2026/2 z 20.09.2026: 15 000,00 + 15 000,00 zł, zbycie
    # składnika. Suma 260 000,00 zł > 240 000,00 zł, ale kwota składnika jest nieznana, więc dzień utraty nie jest
    # pewny: FV/2026/3 z 5.10 (zw, 1 000,00 zł) nie trafia do "zw po utracie", a zakup z 1.10 nie dostaje pewnego prawa.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "230000.00", numer="FV/2026/1", data="2026-03-10")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/2",
        data="2026-09-20",
        pozycje=(("zw", "15000.00", "0.00"), ("zw", "15000.00", "0.00")),
    )
    conn.execute("UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _srodek_sprzedany_z_faktury(conn, faktura_id)
    _zw_113(conn, numer="FV/2026/3", data="2026-10-05", netto="1000.00")
    cfg = _cfg(tmp_path)

    licznik = zwolnienie_vat.licznik(cfg, conn, rok=2026, dzisiaj=DZISIAJ)
    assert isinstance(licznik, zwolnienie_vat.NieustalonaUtrata)
    assert licznik.powod is not None
    assert zwolnienie_vat.zw_po_utracie(cfg, conn, 2026) == ()
    assert zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, date(2026, 10, 1)) == "nieustalony"

    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 10, 5))
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul.startswith("Zbycie składnika")
    assert "Dopisz w profilu" not in pozycja.naprawa
    assert "składnika" in pozycja.naprawa


def test_niepewna_suma_roku_poprzedniego_daje_nieustalony_a_nie_utrate(conn, tmp_path: Path):
    # Ręcznie: 2026 r.: 225 000,00 zł sprzedaży (FV/2026/1) + FV/2026/2 z 20.09.2026: samochód 30 000,00 zł (zbycie
    # składnika) i towar 1 000,00 zł. Suma 256 000,00 zł > 240 000,00 zł, a bez FV/2026/2 jest 225 000,00 zł, czyli w limicie.
    # Kwota składnika jest nieznana, więc w 2027 r. nie ma pewnej utraty, tylko stan nieustalony z powodem.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "225000.00", numer="FV/2026/1", data="2026-03-10")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/2",
        data="2026-09-20",
        pozycje=(("zw", "30000.00", "0.00"), ("zw", "1000.00", "0.00")),
    )
    conn.execute("UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _srodek_sprzedany_z_faktury(conn, faktura_id)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    dzien = date(2027, 1, 5)

    niepewna = zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2027)

    assert isinstance(niepewna, zwolnienie_vat.NieustalonaUtrata)
    assert niepewna.przekroczenie.numer == "FV/2026/2"
    assert "w fakturze z kilkoma pozycjami w 2026 r. (FV/2026/2)" in niepewna.zdanie(spolka=False, status_w_configu=True)
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, dzien) == "nieustalony"
    assert isinstance(
        zwolnienie_vat.licznik(cfg, conn, rok=2027, dzisiaj=dzien), zwolnienie_vat.NieustalonaUtrata
    )
    assert zwolnienie_vat.odmowa_zw_po_przekroczeniu(cfg, conn, _faktura_do_ostrzezenia(dzien, "1000.00")) is None
    ostrzezenia = zwolnienie_vat.ostrzezenia_dla_faktury(cfg, conn, _faktura_do_ostrzezenia(dzien, "1000.00"))
    assert len(ostrzezenia) == 1
    assert "w fakturze z kilkoma pozycjami w 2026 r." in ostrzezenia[0]
    assert zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, dzien) == "nieustalony"


def test_pewna_suma_roku_poprzedniego_nadal_daje_utrate(conn, tmp_path: Path):
    # Ręcznie: 2026 r.: 241 000,00 zł sprzedaży (FV/2026/1) + FV/2026/2 z samochódem 30 000,00 zł i towarem 1 000,00 zł.
    # Bez FV/2026/2 suma to 241 000,00 zł > 240 000,00 zł, więc utrata jest pewna. Suma roku z całą fakturą: 272 000,00 zł.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "241000.00", numer="FV/2026/1", data="2026-03-10")
    faktura_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FV/2026/2",
        data="2026-09-20",
        pozycje=(("zw", "30000.00", "0.00"), ("zw", "1000.00", "0.00")),
    )
    conn.execute("UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    _srodek_sprzedany_z_faktury(conn, faktura_id)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))

    utrata = zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2027)

    assert isinstance(utrata, zwolnienie_vat.UtrataPrawaWRoku)
    assert utrata.suma == Decimal("272000.00")
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2027, 1, 5)) == "utrata"


# --- VAT-R w terminarzu (art. 96 ust. 5 ustawy o VAT) ----------------------------


def test_rezygnacja_od_1_marca_daje_vat_r_do_28_lutego_bez_przesuniecia(conn, tmp_path: Path):
    # 28.02.2027 to niedziela. Termin przed zdarzeniem nie przesuwa się na dzień roboczy.
    _profil_zwolniony(conn, od=date(2026, 1, 1), do=date(2027, 2, 28))
    _zapisz_profil(conn, status="czynny", od=date(2027, 3, 1))

    terminy = uslugi_skrzynka.terminy_podmiotu(_cfg(tmp_path), conn, date(2027, 2, 1))
    vat_r = [t for t in terminy if t.opis.startswith("zgłoszenie VAT-R")]

    assert [t.data for t in vat_r] == [date(2027, 2, 28)]


# --- wyłączenia z art. 113 ust. 13 w profilu -----------------------------------


def test_zwolniony_z_wylaczeniem_odmowa_i_nic_nie_zapisane(conn):
    with pytest.raises(NieprawidloweDaneError, match="nie przysługuje") as blad:
        _zapisz_profil(conn, status="zwolniony", wylaczenia=("uslugi_prawnicze",))

    assert blad.value.kod == "podatki.profil.zwolnienie_wylaczone"
    assert conn.execute("SELECT COUNT(*) FROM profil_podatkowy").fetchone()[0] == 0


def test_zaplanuj_zmiane_na_zwolniony_z_wylaczeniem_zostawia_otwarty_profil(conn):
    _zapisz_profil(conn, status="czynny", od=date(2026, 1, 1))

    with pytest.raises(NieprawidloweDaneError):
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2027, 1, 1),
            forma_opodatkowania="skala",
            status_vat="zwolniony",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="2213",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Testowo",
            wylaczenia_art113=("sciaganie_dlugow",),
        )

    otwarty = podatki_profil.lista(conn)[0]
    assert otwarty.obowiazuje_do is None
    assert otwarty.status_vat == "czynny"


def test_czynny_z_wylaczeniami_wraca_z_profilu_posortowany(conn):
    _zapisz_profil(conn, status="czynny", wylaczenia=("uslugi_prawnicze", "doradztwo"))

    assert podatki_profil.lista(conn)[0].wylaczenia_art113 == ("doradztwo", "uslugi_prawnicze")


def test_nieznany_kod_wylaczenia_odmowa(conn):
    with pytest.raises(NieprawidloweDaneError, match="Nieznany rodzaj"):
        _zapisz_profil(conn, status="czynny", wylaczenia=("fryzjerstwo",))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        'status_vat = "niezarejestrowany"\n'
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


_ZAPISZ = (
    "podatki", "profil", "zapisz",
    "--od", "2026-01-01",
    "--forma-opodatkowania", "skala",
    "--czestotliwosc-jpk", "miesieczna",
    "--kod-urzedu-skarbowego", "1435",
    "--nazwa-urzedu", "US Test",
    "--adres-urzedu", "ul. Testowa 1",
)


def test_cli_zwolniony_z_wylaczeniem_odmowa_z_komunikatem(repo, capsys):
    kod = main(["--config", str(repo / "config.toml"), *_ZAPISZ,
                "--status-vat", "zwolniony", "--wylaczenia-art113", "uslugi_prawnicze"])

    assert kod == 1
    assert "BŁĄD: Status VAT „zwolniony” nie przysługuje" in capsys.readouterr().out


def test_cli_zwolniony_bez_odpowiedzi_odmowa_z_podpowiedzia(repo, capsys):
    kod = main(["--config", str(repo / "config.toml"), *_ZAPISZ, "--status-vat", "zwolniony"])

    assert kod == 1
    wynik = capsys.readouterr().out
    assert "wymaga odpowiedzi" in wynik
    assert "„brak”" in wynik
    assert "uslugi_prawnicze" in wynik


def test_pusty_tekst_odpowiedzi_to_brak_odpowiedzi_a_nie_brak_wylaczen():
    # Pusta odpowiedź z okna albo strony nie może zostać zgadnięta jako „brak wyłączeń”.
    assert uslugi_podatki.wylaczenia_art113_z_tekstu(None) is None
    assert uslugi_podatki.wylaczenia_art113_z_tekstu("") is None
    assert uslugi_podatki.wylaczenia_art113_z_tekstu("   ") is None
    assert uslugi_podatki.wylaczenia_art113_z_tekstu("brak") == ()
    assert uslugi_podatki.wylaczenia_art113_z_tekstu(" uslugi_prawnicze, doradztwo ") == (
        "uslugi_prawnicze",
        "doradztwo",
    )


def test_cli_zwolniony_z_odpowiedzia_brak_zapisuje_pusta_liste(repo):
    kod = main(["--config", str(repo / "config.toml"), *_ZAPISZ,
                "--status-vat", "zwolniony", "--wylaczenia-art113", "brak"])

    assert kod == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert podatki_profil.lista(conn)[0].wylaczenia_art113 == ()
    finally:
        conn.close()


def test_czynny_bez_odpowiedzi_zapisuje_sie_bez_pytania(repo):
    kod = main(["--config", str(repo / "config.toml"), *_ZAPISZ, "--status-vat", "czynny"])

    assert kod == 0


def test_wiersz_bez_odpowiedzi_czyta_sie_jako_none(conn):
    # Wiersz sprzed migracji 0158 ma NULL. Odczyt go nie odrzuca, a odpowiedź pozostaje brakiem.
    _zapisz_profil(conn, status="zwolniony", wylaczenia=None)

    assert podatki_profil.lista(conn)[0].wylaczenia_art113 is None


def test_cli_czynny_z_wylaczeniem_zapisuje_kody(repo):
    kod = main(["--config", str(repo / "config.toml"), *_ZAPISZ,
                "--status-vat", "czynny", "--wylaczenia-art113", "uslugi_prawnicze,doradztwo"])

    assert kod == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert podatki_profil.lista(conn)[0].wylaczenia_art113 == ("doradztwo", "uslugi_prawnicze")
    finally:
        conn.close()


def _zbycie_auta_z_faktury(conn: sqlite3.Connection, faktura_id: int, data: str, netto: str) -> None:
    """Zbycie środka zaksięgowane z faktury jak w programie: wpis KPiR z faktury i wyłączenie ze składki na tym wpisie."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Samochód",
        kst="741",
        data_przyjecia=date(2026, 3, 10),
        wartosc_poczatkowa=Decimal(netto),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    # Zbycie odmawia, dopóki odpisy za otwarte miesiące do miesiąca zbycia włącznie nie są w KPiR
    # (`kpir.zbycie_niemozliwe`). Księguje je program z planu odpisów, tak jak w pozostałych testach.
    for pozycja in srodki_trwale.plan_odpisow(conn, srodek_id):
        if pozycja.miesiac <= data[:7] and not pozycja.zaksiegowany:
            srodki_trwale.zaksieguj_odpis(conn, srodek_id, pozycja.miesiac)
    kpir_id = kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac=data[:7],
        data_zdarzenia=date.fromisoformat(data),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Klient sp. z o.o.",
        opis=f"Faktura {faktura_id}",
        kwota_netto=Decimal(netto),
        nip_pracodawcow=[],
        zrodlo_id=faktura_id,
    )
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek_id,
        data_zbycia=date.fromisoformat(data),
        przyczyna="S",
        dokument=f"Faktura {faktura_id}",
        przychod_z_kpir_wpisu_id=kpir_id,
    )


def test_korekta_zerujaca_zbycie_auta_nie_obniza_zuzycia_limitu(conn):
    # Ręcznie: sprzedaż 150 000,00 zł (FV/2026/1, 23 %) i zbycie auta 100 000,00 zł (FV/2026/2, jedna pozycja,
    # zaksięgowane z faktury). Korekta FK/2026/1 zeruje fakturę zbycia (−100 000,00 zł). Zużycie limitu 2026 to
    # 150 000,00 zł, bez zmian po korekcie. Bez poprawki korekta wchodzi jako −100 000,00 zł i zużycie spada do 50 000,00 zł.
    rv.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", pozycje=(("23", "150000.00", "34500.00"),), data="2026-03-10")
    )
    zbycie = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("23", "100000.00", "23000.00"),), data="2026-09-10"
    )
    rv.zasilanie_sprzedaz(conn, zbycie)
    _zbycie_auta_z_faktury(conn, zbycie, "2026-09-10", "100000.00")
    korekta = _dodaj_fakture_sprzedazy(
        conn,
        numer="FK/2026/1",
        seria="FK",
        koryguje_fakture_id=zbycie,
        typ_korekty=1,
        data="2026-09-15",
        pozycje=(("23", "100000.00", "23000.00"), ("23", "0.00", "0.00")),
    )
    conn.execute("UPDATE pozycja_faktury_sprzedazy SET stan_przed = 1 WHERE faktura_id = ? AND lp = 1", (korekta,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, korekta)

    assert zwolnienie_vat.sprzedaz_okresow(conn, tuple(f"2026-{m:02d}" for m in range(1, 13))) == Decimal("150000.00")

"""Testy `uslugi.zwolnienie_vat` — licznik limitu zwolnienia z VAT
(art. 113 ustawy o VAT) i jego pozycja w Skrzynce pracy.

Rachunek ręczny: limit 2026 to 240 000,00 zł (rejestr reguł). Proporcja
z art. 113 ust. 9 dla rozpoczęcia 1.07.2026: 184 dni działalności
(lipiec 31 + sierpień 31 + wrzesień 30 + październik 31 + listopad 30 +
grudzień 31) z 365 dni roku, czyli 240 000 × 184/365 = 120 986,3013…
→ 120 986,30 zł (grosze, HALF_UP). Progi: ostrzeżenie od 192 000,00 zł
(80%), alarm od 228 000,00 zł (95%). Dane faktur są fikcyjne; kwoty
wchodzą do rejestru VAT przez ten sam kod co produkcja
(`rejestr_vat.model.zasilanie_sprzedaz`)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import stawki
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import raport_kasy
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zwolnienie_vat
from tests.conftest import NIP_TESTOWY
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

DZISIAJ = date(2026, 8, 29)
ROK = 2026
LIMIT_2026 = Decimal("240000.00")
LIMIT_2027 = Decimal("240000.00")
DZISIAJ_2027 = date(2027, 3, 15)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(
    tmp_path: Path,
    *,
    data_rozpoczecia: date = date(2026, 1, 1),
    status_vat: str = "niezarejestrowany",
    forma_prawna: str = "jdg",
) -> core_config.Konfiguracja:
    """Konfiguracja JDG: status VAT w `config.toml` zna tylko
    „niezarejestrowany" i „czynny" — „zwolniony" przychodzi wyłącznie
    z profilu podatkowego (`podatki.profil.STATUSY_VAT`), więc testy
    zwolnienia zakładają profil w bazie."""
    return core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": forma_prawna},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {
                "data_rozpoczecia": data_rozpoczecia,
                "status_vat": status_vat,
            },
            "podatki": {"kod_urzedu_skarbowego": "2213"},
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


def _profil_zwolniony(
    conn: sqlite3.Connection, od: date = date(2026, 1, 1), do: date | None = None
) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        forma_opodatkowania="skala",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )


def _sprzedaz(
    conn: sqlite3.Connection,
    stawka: str,
    netto: str,
    *,
    numer: str = "FV/2026/1",
    data: str = "2026-09-05",
) -> None:
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=data, pozycje=((stawka, netto, "0.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)


def _zw_113(conn: sqlite3.Connection, *, numer: str, data: str, netto: str) -> int:
    """Sprzedaż stawką zw na fakturze z trybem zwolnienia z art. 113, zasilona do rejestru jak w produkcji."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer=numer, data=data, pozycje=(("zw", netto, "0.00"),))
    conn.execute("UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113' WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    return faktura_id


def _korekta_do_zera(
    conn: sqlite3.Connection, *, korygowana_id: int, numer: str, data: str, netto: str
) -> None:
    """Korekta FK (typ 1) faktury zw: wiersz przed na `netto` i po na zero, jak zapisuje `faktury`."""
    kor_id = _dodaj_fakture_sprzedazy(
        conn,
        numer=numer,
        seria="FK",
        koryguje_fakture_id=korygowana_id,
        typ_korekty=1,
        data=data,
        pozycje=(("zw", netto, "0.00"), ("zw", "0.00", "0.00")),
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET stan_przed = 1 WHERE faktura_id = ? AND lp = 1", (kor_id,)
    )
    conn.execute("UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113' WHERE id = ?", (kor_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, kor_id)


def test_zw_po_utracie_w_dniu_przekroczenia_nie_bierze_sprzedazy_zarejestrowanej_wczesniej(
    conn, tmp_path: Path
):
    # Ręcznie: 239 000,00 zł (FV/2026/1, 23 %, 1.09) + 500,00 zł zw (FV/2026/2, 5.09) = 239 500,00 zł <= 240 000,00 zł,
    # bez przekroczenia. + 5 000,00 zł zw (FV/2026/3, 5.09) = 244 500,00 zł > 240 000,00 zł: przekroczenie na FV/2026/3.
    # FV/2026/2 tego samego dnia zarejestrowano przed przekraczającą czynnością, więc zwolnienie na niej zostaje.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "239000.00", numer="FV/2026/1", data="2026-09-01")
    _zw_113(conn, numer="FV/2026/2", data="2026-09-05", netto="500.00")
    _zw_113(conn, numer="FV/2026/3", data="2026-09-05", netto="5000.00")

    wynik = zwolnienie_vat.zw_po_utracie(_cfg(tmp_path), conn, ROK)

    assert [(z.numer, z.netto) for z in wynik] == [("FV/2026/3", Decimal("5000.00"))]


def test_zw_po_utracie_liczy_oryginal_z_korektami_i_pomija_grupe_zerowa(conn, tmp_path: Path):
    # Ręcznie: 239 000,00 zł (FV/2026/1, 23 %, 1.09) + 5 000,00 zł zw (FV/2026/2, 5.09) = 244 500,00 zł > 240 000,00 zł:
    # przekroczenie na FV/2026/2, dzień 5.09. FV/2026/3 zw 3 000,00 zł (10.09, po utracie) skorygowana przez FK/2026/1
    # do zera: różnica -3 000,00 zł. Grupa FV/2026/3 to 3 000,00 - 3 000,00 = 0 zł, więc nie trafia na listę.
    # Sama korekta FK/2026/1 nie jest osobną pozycją (przed poprawką była z -3 000,00 zł i datowana 10.09).
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "239000.00", numer="FV/2026/1", data="2026-09-01")
    _zw_113(conn, numer="FV/2026/2", data="2026-09-05", netto="5000.00")
    faktura_3 = _zw_113(conn, numer="FV/2026/3", data="2026-09-10", netto="3000.00")
    _korekta_do_zera(conn, korygowana_id=faktura_3, numer="FK/2026/1", data="2026-09-10", netto="3000.00")

    wynik = zwolnienie_vat.zw_po_utracie(_cfg(tmp_path), conn, ROK)

    assert [(z.numer, z.netto) for z in wynik] == [("FV/2026/2", Decimal("5000.00"))]


def test_ostrzezenie_status_nieustalony_bez_profilu_przy_czynnym_w_konfiguracji(conn, tmp_path: Path):
    # Sprzedaż zw 241 000,00 zł z 1.09.2026 przekracza limit 240 000,00 zł, a żaden profil nie obejmuje tej daty.
    # Konfiguracja „czynny” nie mówi, czym firma była 5.09.2026, więc status jest nieustalony i faktura zw z 5.09
    # dostaje ostrzeżenie. Ta sama data z VAT nie dostaje ostrzeżeń z tej funkcji.
    _zw_113(conn, numer="FV/2026/1", data="2026-09-01", netto="241000.00")
    cfg = _cfg(tmp_path, status_vat="czynny")
    zw = _faktura_do_ostrzezenia(date(2026, 9, 5), "100.00")
    ostrzezenia = zwolnienie_vat.ostrzezenia_dla_faktury(cfg, conn, zw)
    assert len(ostrzezenia) == 1
    assert ostrzezenia[0].startswith("Nie wiadomo, czym firma była w dniu 2026-09-05")
    vat = _faktura_do_ostrzezenia(date(2026, 9, 5), "100.00", tryb="vat")
    assert zwolnienie_vat.ostrzezenia_dla_faktury(cfg, conn, vat) == ()


def test_ostrzezenie_brak_limitu_roku_zamiast_ciszy(conn, tmp_path: Path):
    # Rok 2025 nie ma limitu w rejestrze reguł (test_limit_roku_nieogloszonego_to_odmowa): faktura zw z 2025 r.
    # dostaje ostrzeżenie, a nie pustą listę.
    zw = _faktura_do_ostrzezenia(date(2025, 9, 5), "100.00")
    assert zwolnienie_vat.ostrzezenia_dla_faktury(_cfg(tmp_path), conn, zw) == (
        "Nie policzono limitu zwolnienia z VAT na 2025 r. (brak stawek roku). "
        "Sprawdź limit, zanim wystawisz fakturę bez VAT.",
    )


def test_ostrzezenie_nieustalone_po_utracie_z_roku_poprzedniego(conn, tmp_path: Path):
    # Suma 2025 = 250 000,00 zł > próg przejściowy 2025 (240 000,00 zł): utrata z roku poprzedniego. Bez profilu
    # obejmującego 1.01.2026 i ze statusem „czynny” w konfiguracji status 1.01.2026 jest nieustalony.
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-06-01")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2025, 1, 1), status_vat="czynny")
    zw = _faktura_do_ostrzezenia(date(2026, 3, 5), "100.00")
    assert zwolnienie_vat.ostrzezenia_dla_faktury(cfg, conn, zw) == (
        "Nie wiadomo, czym firma była 1 stycznia 2026 r.: suma 2025 r. przekroczyła limit, a żaden profil nie "
        "obejmuje tego dnia. Sprawdź profil, zanim uznasz fakturę bez VAT za poprawną.",
    )


def test_ostrzezenie_nieustalone_po_utracie_spolka_wskazuje_kartoteke(conn, tmp_path: Path):
    # Ten sam przypadek co wyżej dla spółki: spółka nie ma profilu podatkowego, więc zdanie mówi o wpisie kartoteki
    # statusu VAT spółki i nie wspomina o profilu.
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-06-01")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2025, 1, 1), status_vat="czynny", forma_prawna="sp_zoo")
    zw = _faktura_do_ostrzezenia(date(2026, 3, 5), "100.00")
    ostrzezenia = zwolnienie_vat.ostrzezenia_dla_faktury(cfg, conn, zw)
    assert ostrzezenia == (
        "Nie wiadomo, czym firma była 1 stycznia 2026 r.: suma 2025 r. przekroczyła limit, a żaden wpis kartoteki "
        "statusu VAT spółki nie obejmuje tego dnia. Sprawdź „Kartotekę statusu VAT spółki”, zanim uznasz fakturę "
        "bez VAT za poprawną.",
    )
    assert "profil" not in ostrzezenia[0]


def test_ostrzezenie_nieustalony_w_dniu_spolka_wskazuje_kartoteke(conn, tmp_path: Path):
    # Spółka bez wpisu kartoteki na 5.09.2026. Zbycie 241 000,00 zł z 1.09 przekracza limit, więc status jest nieustalony.
    _zw_113(conn, numer="FV/2026/1", data="2026-09-01", netto="241000.00")
    cfg = _cfg(tmp_path, status_vat="czynny", forma_prawna="sp_zoo")
    zw = _faktura_do_ostrzezenia(date(2026, 9, 5), "100.00")
    assert zwolnienie_vat.ostrzezenia_dla_faktury(cfg, conn, zw) == (
        "Nie wiadomo, czym firma była w dniu 2026-09-05: wpis kartoteki statusu VAT spółki tego dnia nie obejmuje, "
        "a w konfiguracji jest status „czynny”. Sprawdź „Kartotekę statusu VAT spółki” przed wystawieniem faktury bez VAT.",
    )


# --- licznik -----------------------------------------------------------------


def test_limit_roku_z_rejestru():
    assert zwolnienie_vat.limit_roku(ROK) == LIMIT_2026


def test_limit_roku_nieogloszonego_to_odmowa():
    with pytest.raises(
        RuntimeError, match=r"Brak limitu zwolnienia z VAT na 2025 r\."
    ) as wyjatek:
        zwolnienie_vat.limit_roku(2025)
    assert wyjatek.value.kod == "podatki.brak_stawek_dla_roku"


def test_czynny_podatnik_nie_ma_licznika(conn, tmp_path: Path):
    cfg = _cfg(tmp_path, status_vat="czynny")
    assert zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ) is None


def test_licznik_sumuje_wszystkie_stawki_netto(conn, tmp_path: Path):
    # Ręcznie: 5 000 (zw) + 2 000 (0%) + 3 000 (5%) + 4 000 (8%) + 10 000 (23%)
    # = 24 000,00 zł, czyli 10% limitu — poziom cisza.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "5000.00", numer="FV/2026/1")
    _sprzedaz(conn, "0", "2000.00", numer="FV/2026/2")
    _sprzedaz(conn, "5", "3000.00", numer="FV/2026/3")
    _sprzedaz(conn, "8", "4000.00", numer="FV/2026/4")
    _sprzedaz(conn, "23", "10000.00", numer="FV/2026/5")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.uzycie == Decimal("24000.00")
    assert licznik.limit == LIMIT_2026
    assert licznik.procent == Decimal("10")
    assert licznik.poziom == "cisza"


def test_prog_ostrzezenia_80_procent(conn, tmp_path: Path):
    # 200 000,00 zł = 83% limitu (200 000 ≥ 192 000), poniżej 228 000.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.poziom == "ostrzezenie"
    assert licznik.procent == Decimal("83")
    assert "83% limitu zwolnienia z VAT (200000,00 z 240000,00 zł)" in (
        licznik.zdanie_naruszenia()
    )


def test_prog_alarmu_95_procent(conn, tmp_path: Path):
    # 230 000,00 zł = 95,8% limitu (≥ 228 000), poniżej limitu.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "230000.00")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.poziom == "alarm"
    assert licznik.procent == Decimal("95")  # w dół: 95,83 → 95
    assert licznik.zdanie_naruszenia().startswith("Sprzedaż narastająco w 2026 r.")


def test_przekroczony_limit(conn, tmp_path: Path):
    # 240 000,00 zł dokładnie to już przekroczenie progu ust. 5? Nie:
    # art. 113 ust. 1 zwalnia, gdy sprzedaż NIE przekroczyła limitu,
    # więc równość z limitem jest ostatnim bezpiecznym złotóworem;
    # poziom „przekroczony" zaczyna się od uzycie >= limit, bo od
    # sprzedaży nad 240 000,00 zł zwolnienie traci moc.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "240000.00")
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.poziom == "przekroczony"


def test_korekta_zmniejsza_zuzycie(conn, tmp_path: Path):
    # Sprzedaż 250 000,00 zł i ujemny składnik −10 000,00 zł dają razem
    # 240 000,00 zł. W produkcji ujemny wiersz rejestru pochodzi z korekty
    # (znak − z `stan_przed`, `rejestr_vat.model.zasilanie_sprzedaz`); tu
    # liczy się samo to, że ujemne kolumny K_ zmniejszają sumę licznika.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00", numer="FV/2026/1")
    _sprzedaz(
        conn,
        "23",
        "-10000.00",
        numer="FV/2026/2",
    )
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.uzycie == Decimal("240000.00")
    assert licznik.poziom == "przekroczony"


def test_proporcja_od_rozpoczecia_w_trakcie_roku(conn, tmp_path: Path):
    # Start w połowie roku: 184 dni od 1 lipca do końca roku, 240 000 × 184/365 = 120 986,30 zł.
    _profil_zwolniony(conn)
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1)),
        conn,
        rok=ROK,
        dzisiaj=DZISIAJ,
    )
    assert licznik is not None
    assert licznik.limit == Decimal("120986.30")
    # 80% tej proporcji to 96 789,04 zł: sprzedaż 96 789,04 właśnie
    # wchodzi na poziom ostrzeżenia (ułamek grosza po granicy w dół).
    _sprzedaz(conn, "23", "96789.04")
    licznik_po_sprzedazy = zwolnienie_vat.licznik(
        _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1)),
        conn,
        rok=ROK,
        dzisiaj=DZISIAJ,
    )
    assert licznik_po_sprzedazy is not None
    assert licznik_po_sprzedazy.poziom == "ostrzezenie"


def test_proporcja_w_roku_przestepnym_wlicza_366_dni():
    # 2028: 366 dni; start 1.07.2028 = 184 dni działalności;
    # 240 000 × 184/366 = 120 655,7377… → 120 655,74 zł. Liczone
    # wprost na funkcji proporcji, bo modułu stawek 2028 jeszcze nie ma
    # i `licznik` słusznie by odmówił.
    assert zwolnienie_vat._limit_w_proporcji(
        Decimal("240000.00"), date(2028, 7, 1), 2028
    ) == Decimal("120655.74")


def test_status_profilu_wygrywa_z_config_toml(conn, tmp_path: Path):
    # config.toml mówi „czynny", profil „zwolniony": licznik istnieje —
    # pierwszeństwo profilu, tak jak w `podatki.profil.status_vat_biezacy`.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, status_vat="czynny")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None


def test_fakty_z_rejestru_poza_rokiem_nie_wliczaja_sie(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz(
        conn, "23", "100000.00", numer="FV/2025/1", data="2025-12-15"
    )
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.uzycie == Decimal("0.00")
    assert licznik.poziom == "cisza"


# --- pozycja w Skrzynce pracy ------------------------------------------------


def test_skrzynka_pokazuje_pozycje_limitu_dla_zwolnionego(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ
    )
    pozycje = [p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026"]
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "VAT"
    assert pozycja.cel_nawigacji == "VAT i JPK"
    assert "art. 113 ust. 5" in pozycja.zdanie
    assert "art. 96 ust. 5 pkt 2" in pozycja.zdanie
    assert "Program nie wyłącza sprzedaży zwolnionej z art. 43 ust. 1" in pozycja.zdanie
    assert "VAT-R" in pozycja.naprawa
    assert pozycja.termin is None


def test_skrzynka_nie_pokazuje_limitu_cynnemu_i_pod_progiem(conn, tmp_path: Path):
    _sprzedaz(conn, "23", "1000.00")  # niezarejestrowany (config), cisza
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path, status_vat="czynny"), conn, dzisiaj=DZISIAJ
    )
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("vat-limit")]
    wynik_zwolniony = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ
    )
    assert not [
        p for p in wynik_zwolniony.pozycje if p.identyfikator.startswith("vat-limit")
    ]
    assert wynik_zwolniony.bledy_zrodel == ()


def test_skrzynka_ostrzezenie_ma_wage_srednia(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.waga == "Średni"
    assert "Próg ostrzeżenia 80%." in pozycja.zdanie


def test_brak_stawek_roku_to_blad_zrodla_nie_awaria_skrzynki(
    conn, tmp_path: Path
):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-11-20")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ, rok=2025
    )
    bledy_limitu = [b for b in wynik.bledy_zrodel if b[0] == "Limit zwolnienia VAT"]
    assert len(bledy_limitu) == 1
    assert "Brak limitu zwolnienia z VAT na 2025 r." in bledy_limitu[0][1]
    # Reszta skrzynki liczy się dalej.
    assert wynik.pozycje or wynik.bledy_zrodel

# --- limit na każdy rok ze stawkami -------------------------------------


def test_limit_2027_z_rejestru_regul():
    """Rejestr reguł zna limit zwolnienia z VAT na 2027 r. (ta sama kwota
    i ten sam akt co w 2026: art. 113 ust. 1 ustawy o VAT, t.j. Dz.U.
    2026 poz. 1263), więc `limit_roku(2027)` nie odmawia i licznik roku
    2027 policzy się."""
    assert zwolnienie_vat.limit_roku(2027) == LIMIT_2027


def test_kazdy_rok_ze_stawkami_ma_limit_w_rejestrze():
    """Rok, dla którego program ma moduł stawek, ma też limit zwolnienia z VAT
    w rejestrze, inaczej licznik tego roku odmówi dopiero w dniu użycia.
    Limit nie jest polem modułu (sprzedaż spółki nie zależy od stawek PIT),
    więc test pyta o odczyt limitu, a nie o atrybut modułu. MUTACJA-DOWOD:
    usunięcie reguły limitu na 2026 r. z rejestru czerwieni asercję na 2026."""
    for rok in range(2026, 2036):
        if not stawki.czy_dostepne(rok):
            continue
        limit = zwolnienie_vat.limit_roku(rok)
        assert isinstance(limit, Decimal), (
            f"rok {rok}: limit zwolnienia z VAT z rejestru nie jest kwotą"
        )


def test_rejestr_ma_okna_limitu_na_2027_a_nie_na_2028():
    """Grudniowa karta gotowości roku: 2027 ma cztery braki (stawki FP i FS
    oraz FGŚ — wszystkie z ustaw budżetowych za 2026 r.; FGŚ idzie z art. 27
    budżetowej na podstawie art. 29 ust. 2 ustawy o ochronie roszczeń
    pracowniczych; kwota świadczenia rodzicielskiego z art. 17c ust. 5 ustawy o
    świadczeniach rodzinnych jest bezterminowa, więc jej brakiem nie jest; przeciętne
    wynagrodzenie GUS do składki ryczałtu za IV kwartał 2026 r. ogłasza się w styczniu 2027 r.),
    2028 ma brak limitu VAT — więc w grudniu 2027 skrzynka każe sprawdzić Dziennik Ustaw,
    zanim program wciągnie starą kwotę w nowy rok."""
    assert rejestr_regul.brakujace(date(2027, 7, 1)) == (
        rejestr_regul.FGSP_STAWKA,
        rejestr_regul.FP_STAWKA,
        rejestr_regul.FS_STAWKA,
        rejestr_regul.RYCZALT_ZDROWOTNA_PRZECIETNE_IV_KW,
    )
    assert rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113 in set(
        rejestr_regul.brakujace(date(2028, 7, 1))
    )


def test_licznik_na_rok_2027_liczy_sie_z_rejestru(conn, tmp_path: Path):
    # Limit 2027 = 240 000,00 zł z rejestru; sprzedaż 250 000,00 zł
    # przekracza limit jeszcze w 2027 r. Sprzedaż roku poprzedniego (2026)
    # jest pusta, więc zwolnienie w 2027 na ten moment obowiązuje.
    _profil_zwolniony(conn, od=date(2027, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2027/1", data="2027-09-05")
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path), conn, rok=2027, dzisiaj=DZISIAJ_2027
    )
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    assert licznik.limit == LIMIT_2027
    assert licznik.uzycie == Decimal("250000.00")
    assert licznik.poziom == "przekroczony"


# --- rok poprzedni: utrata prawa ----------------------------------------------


def _sprzedaz_2026_nad_limit(conn: sqlite3.Connection, netto: str, numer: str) -> None:
    _sprzedaz(conn, "23", netto, numer=numer, data="2026-09-05")


def test_utrata_prawa_z_roku_poprzedniego_zabiera_zwolnienie(
    conn, tmp_path: Path
):
    # 2026: sprzedaż 250 000,00 zł > limit 240 000,00 zł — prawo utracone
    # w 2026 r. (art. 113 ust. 5). 2027: zwolnienie nie przysługuje od
    # 1 stycznia, bo art. 113 ust. 1 liczy sprzedaż w poprzednim ani
    # bieżącym roku; licznik zwraca odmowę, nie „zużycie".
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "250000.00", "FV/2026/1")
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path), conn, rok=2027, dzisiaj=DZISIAJ_2027
    )
    assert isinstance(licznik, zwolnienie_vat.UtrataPrawaWRoku)
    assert licznik.rok == 2027
    assert licznik.rok_utraty == 2026
    assert licznik.suma == Decimal("250000.00")
    assert licznik.limit == Decimal("240000.00")
    # Ręcznie: 250 000 / 240 000 = 104,16% → w dół 104%.
    assert licznik.procent == Decimal("104")
    # Powrót: koniec 2026 + rok = koniec 2027, więc najwcześniej 1.01.2028.
    assert licznik.najwczesniejszy_powrot == 2028
    assert licznik.zdanie_naruszenia() == (
        "Sprzedaż narastająco w 2026 r. doszła 104% limitu zwolnienia "
        "z VAT (250000,00 z 240000,00 zł)"
    )


def test_suma_rowna_limitowi_poprzedniego_roku_zachowuje_zwolnienie(
    conn, tmp_path: Path
):
    # Art. 113 ust. 1 zwalnia, gdy sprzedaż limitu NIE przekroczyła:
    # równość 240 000,00 zł z limitem prawa nie odbiera (granica
    # prawna, ostrzejsza niż próg poziomu „przekroczony").
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "240000.00", "FV/2026/1")
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path), conn, rok=2027, dzisiaj=DZISIAJ_2027
    )
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)


def test_utrata_liczona_z_proporcja_roku_rozpoczecia(conn, tmp_path: Path):
    # Start w połowie roku (jak w testach proporcji wyżej): limit 2026
    # w proporcji 184/365 = 120 986,30 zł. Sprzedaż 125 000,00 zł
    # przekracza ten zredukowany limit, choć pełne 240 000 zł nie zostało
    # osiągnięte — i to wystarcza do utraty prawa na 2027 r.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1))
    _sprzedaz_2026_nad_limit(conn, "125000.00", "FV/2026/1")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=2027, dzisiaj=DZISIAJ_2027)
    assert isinstance(licznik, zwolnienie_vat.UtrataPrawaWRoku)
    assert licznik.limit == Decimal("120986.30")
    assert licznik.suma == Decimal("125000.00")
    assert licznik.procent == Decimal("103")  # 103,3% → w dół


def test_dzialalnosc_rozpoczeta_w_roku_nie_ocenia_roku_poprzedniego(
    conn, tmp_path: Path
):
    # Firma ruszyła 1.07.2027. W bazie został jednak wiersz sprzedaży z
    # 2026 r. (skutek błędu importu albo korekty sprzed rozpoczęcia):
    # strażnik `data_rozpoczecia.year <= rok - 1` ma taką danę pominąć —
    # w roku poprzednim firmy nie było, więc limit proporcji byłby zerem
    # i każda suma „przekraczała" zero.
    _profil_zwolniony(conn, od=date(2027, 1, 1))
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2027, 7, 1))
    _sprzedaz_2026_nad_limit(conn, "1000.00", "FV/2026/0")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=2027, dzisiaj=DZISIAJ_2027)
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)


def test_rok_poprzedni_bez_stawek_nie_wywala_licznika(conn, tmp_path: Path):
    # Działalność od 1.06.2025, rok licznika 2026: rok poprzedni (2025)
    # nie ma modułu stawek, więc nie da się go ocenić — program pomija go
    # bez zgadywania i liczy 2026, zamiast odmówić albo wymyślić limit.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2025, 6, 1))
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ)
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    assert licznik.uzycie == Decimal("0.00")


# --- pozycje skrzynki: rok następny i utrata prawa ---------------------------


def test_skrzynka_przekroczony_mowi_o_skutku_na_rok_nastepny(
    conn, tmp_path: Path
):
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert "Skutek sięga roku następnego" in pozycja.zdanie
    assert "osobno w poprzednim i osobno w bieżącym roku podatkowym" in (
        pozycja.zdanie
    )
    assert "łącznie" not in pozycja.zdanie
    assert "w 2027 r. zwolnienie nie przysługuje" in pozycja.zdanie
    assert "najwcześniej od 1 stycznia 2028 r." in pozycja.zdanie
    assert "art. 113 ust. 11" in pozycja.zdanie


def test_skrzynka_utrata_prawa_pozycja(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "250000.00", "FV/2026/1")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ_2027
    )
    pozycje = [p for p in wynik.pozycje if p.identyfikator == "vat-utrata:2027"]
    assert len(pozycje) == 1
    pozycja = pozycje[0]
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "VAT"
    assert pozycja.cel_nawigacji == "VAT i JPK"
    assert pozycja.tytul == "W 2027 r. zwolnienie z VAT nie przysługuje"
    assert "104% limitu zwolnienia z VAT (250000,00 z 240000,00 zł)" in (
        pozycja.zdanie
    )
    assert "utracono w 2026 r." in pozycja.zdanie
    assert "w 2027 r. zwolnienie nie przysługuje" in pozycja.zdanie
    assert "najwcześniej od 1 stycznia 2028 r." in pozycja.zdanie
    assert "art. 113 ust. 11" in pozycja.zdanie
    assert "VAT-R" in pozycja.naprawa
    assert pozycja.termin is None
    # Pozycji licznika roku 2027 przy utraconym prawie nie ma: jedno
    # zdanie o stanie prawa zamiast pozornego „zużycia".
    assert not [p for p in wynik.pozycje if p.identyfikator == "vat-limit:2027"]


# --- poprawki po kontroli liczb -----------------------------------------------


def test_zrodlo_limitu_2027_wskazuje_nowelizacje_poz_1270():
    """Źródło limitu 2027 w rejestrze reguł wskazuje Dz.U. 2026 poz. 1270
    (art. 1 pkt 29: nowy art. 113 ust. 1a — od 2027 r. w limicie są też
    czynności z art. 13 ust. 3, czyli przemieszczenie własnych towarów
    do innego państwa UE; art. 5: za 2026 r. stara treść) i wiąże
    „bez zmiany" tylko z kwotą."""
    regula = rejestr_regul.obowiazujaca(
        rejestr_regul.LIMIT_ZWOLNIENIA_VAT_ART113, date(2027, 7, 1)
    )
    assert regula.wartosc == Decimal("240000.00")
    assert "poz. 1270" in regula.zrodlo
    assert "113 ust. 1a" in regula.zrodlo
    assert "art. 13 ust. 3" in regula.zrodlo
    assert "art. 5 poz. 1270" in regula.zrodlo


def test_skrzynka_przekroczony_zaczyna_od_warunku_rejestru(
    conn, tmp_path: Path
):
    # Suma 250 000,00 zł > limit 240 000,00 zł. Program liczy z rejestru, raportów kasy i KPiR: pozycja
    # zaczyna się od warunku „suma to sprzedaż z rejestru” z nazwanym brakiem wyłączenia z art. 43 ust. 1,
    # a polecenie rejestracji jest warunkowe.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.zdanie.startswith(
        "Suma to sprzedaż z rejestru VAT, raportów kasy oraz przychodu bez faktury z KPiR albo z ewidencji ryczałtu"
    )
    assert "art. 43 ust. 1" in pozycja.zdanie
    assert "ani środków trwałych z art. 113 ust. 2" in pozycja.zdanie
    assert pozycja.naprawa.startswith("Jeżeli po wyłączeniach z art. 113 ust. 2")
    assert "Skutek sięga roku następnego" in pozycja.zdanie


def test_skrzynka_utrata_zaczyna_od_warunku_rejestru(conn, tmp_path: Path):
    # Ta sama zasada dla pozycji utraty prawa z roku poprzedniego: warunek
    # na początku, polecenie „zgłaszaj jako czynny podatnik" warunkowe.
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "250000.00", "FV/2026/1")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ_2027
    )
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator == "vat-utrata:2027"
    )
    assert pozycja.zdanie.startswith(
        "Suma to sprzedaż z rejestru VAT, raportów kasy oraz przychodu bez faktury z KPiR albo z ewidencji ryczałtu"
    )
    assert "art. 43 ust. 1" in pozycja.zdanie
    assert "ani środków trwałych z art. 113 ust. 2" in pozycja.zdanie
    assert pozycja.naprawa.startswith("Jeżeli po wyłączeniach z art. 113 ust. 2")
    assert "czynny podatnik" in pozycja.naprawa


def test_skrzynka_rowne_limitowi_doszlo_do_limitu(conn, tmp_path: Path):
    # Sprzedaż 240 000,00 zł = limit: zwolnienie trwa (ust. 1 zwalnia, gdy
    # sprzedaż limitu NIE przekroczyła), więc pozycja mówi „doszła do
    # limitu", bez orzekania o utracie prawa i o roku następnym i bez
    # polecenia VAT-R.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "240000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul == (
        "Sprzedaż roku 2026 doszła do limitu zwolnienia z VAT"
    )
    assert pozycja.zdanie.startswith(
        "Suma to sprzedaż z rejestru VAT, raportów kasy oraz przychodu bez faktury z KPiR albo z ewidencji ryczałtu"
    )
    assert "Równość z limitem prawa jeszcze nie odbiera" in pozycja.zdanie
    assert "Skutek sięga roku następnego" not in pozycja.zdanie
    assert "nie przysługuje" not in pozycja.zdanie
    assert "utracono" not in pozycja.zdanie
    assert "VAT-R" not in pozycja.naprawa
    assert pozycja.waga == "Wysoki"


def test_skrzynka_utrata_limit_osobno_w_kazdym_roku(conn, tmp_path: Path):
    # Art. 113 ust. 1 ocenia limit OSOBNO w każdym roku (tak też czyta
    # poradnik MF „Zwolnienie podmiotowe od podatku VAT"): napis
    # „łącznie" sugerowałby sumę sprzedaży dwóch lat.
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "250000.00", "FV/2026/1")
    wynik = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ_2027
    )
    utrata = next(
        p for p in wynik.pozycje if p.identyfikator == "vat-utrata:2027"
    )
    assert "osobno w poprzednim i osobno w bieżącym roku podatkowym" in (
        utrata.zdanie
    )
    assert "łącznie" not in utrata.zdanie


def test_przejscie_2025_bez_startu_w_2025_ma_pelny_prog_240(conn, tmp_path: Path):
    # Art. 2 ust. 1 Dz.U. 2025 poz. 896: podatnik rozpoczęty przed 2025 r. ma
    # pełny próg 240 000,00 zł. Suma 2025 r. 220 000,00 zł (powyżej starego
    # limitu 200 000 zł, do 240 000 zł) zachowuje zwolnienie w 2026 r. Modułu
    # stawek 2025 nie ma: próg przejściowy to stała z ustawy.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    _sprzedaz(conn, "23", "220000.00", numer="FV/2025/1", data="2025-09-05")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=2026, dzisiaj=DZISIAJ)
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    # Nad 240 000 zł przejście już nie ratuje: utrata z progiem 240 000 zł,
    # nie ze zredukowanego limitu modułu 2025.
    _sprzedaz(conn, "23", "30000.00", numer="FV/2025/2", data="2025-10-05")
    licznik_po = zwolnienie_vat.licznik(cfg, conn, rok=2026, dzisiaj=DZISIAJ)
    assert isinstance(licznik_po, zwolnienie_vat.UtrataPrawaWRoku)
    assert licznik_po.limit == Decimal("240000.00")
    assert licznik_po.suma == Decimal("250000.00")
    assert licznik_po.najwczesniejszy_powrot == 2027


def test_przejscie_2025_start_1_lipca_proporcja_120986_30(conn, tmp_path: Path):
    # Art. 2 ust. 2 Dz.U. 2025 poz. 896: podatnik, który rozpoczął działalność
    # 1.07.2025, ma próg 240 000 zł w proporcji 184/365 = 120 986,30 zł
    # (HALF_UP). Sprzedaż narastająco w tej kwocie zachowuje zwolnienie w 2026 r.,
    # grosz ponad nią je odbiera. Stary kod dawał pełne 240 000 zł, więc
    # 120 986,31 zł nie dałoby utraty.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2025, 7, 1))
    _sprzedaz(conn, "23", "120986.30", numer="FV/2025/1", data="2025-09-05")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ)
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    _sprzedaz(conn, "23", "0.01", numer="FV/2025/2", data="2025-10-05")
    licznik_po = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ)
    assert isinstance(licznik_po, zwolnienie_vat.UtrataPrawaWRoku)
    assert licznik_po.rok_utraty == 2025
    assert licznik_po.limit == Decimal("120986.30")
    assert licznik_po.suma == Decimal("120986.31")
    assert licznik_po.najwczesniejszy_powrot == 2027


def test_przejscie_2025_start_1_czerwca_220000_traci_prawo(conn, tmp_path: Path):
    # Ta sama suma 220 000,00 zł co wyżej, ale działalność od 1.06.2025 (214 dni).
    # Próg 240 000 × 214/365 = 140 712,33 zł. Sprzedaż w proporcji to
    # 220 000 × 365/214 = 375 233,64 zł > 240 000 zł, więc zwolnienie nie przechodzi
    # na 2026 r. (art. 2 ust. 2 wymaga, by wartość w proporcji nie przekroczyła 240 000 zł).
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2025, 6, 1))
    _sprzedaz(conn, "23", "220000.00", numer="FV/2025/1", data="2025-09-05")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=DZISIAJ)
    assert isinstance(licznik, zwolnienie_vat.UtrataPrawaWRoku)
    assert licznik.limit == Decimal("140712.33")
    assert licznik.suma == Decimal("220000.00")


def test_skrzynka_bez_zdania_o_przemieszczeniu_w_2026(conn, tmp_path: Path):
    # Rok sumowany 2026: art. 5 poz. 1270 daje starą treść, więc zdanie
    # o przemieszczeniu własnych towarów w pozycjach licznika i utraty
    # nie może się pojawić.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "250000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert "przemieszczenie" not in pozycja.zdanie


def test_skrzynka_przemieszczenie_w_zdaniu_od_2027(conn, tmp_path: Path):
    # Rok sumowany 2027: art. 113 ust. 1a (Dz.U. 2026 poz. 1270) wlicza
    # do limitu przemieszczenie własnych towarów, którego rejestr nie
    # prowadzi — pozycja każe doliczyć je ręcznie.
    _profil_zwolniony(conn, od=date(2027, 1, 1))
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2027, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2027/9", data="2027-09-05")
    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ_2027)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2027")
    assert (
        "Od 2027 r. do limitu wlicza się też przemieszczenie własnych "
        "towarów do innego państwa UE (art. 113 ust. 1a ustawy o VAT)"
        in pozycja.zdanie
    )
    assert "dolicz je do sumy ręcznie" in pozycja.zdanie


def test_skrzynka_przemieszczenie_przy_utracie_wg_roku_utraty(
    conn, tmp_path: Path
):
    # Warunek patrzy na rok SUMOWANY (rok utraty): utrata za 2026 r.
    # (rok licznika 2027) zdania nie dostaje, utrata za 2027 r. (rok
    # licznika 2028) już tak, zgodnie z art. 5 poz. 1270.
    _profil_zwolniony(conn)
    _sprzedaz_2026_nad_limit(conn, "250000.00", "FV/2026/1")
    wynik_2027 = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=DZISIAJ_2027
    )
    utrata_2026 = next(
        p for p in wynik_2027.pozycje if p.identyfikator == "vat-utrata:2027"
    )
    assert "przemieszczenie" not in utrata_2026.zdanie
    _sprzedaz(conn, "23", "250000.00", numer="FV/2027/1", data="2027-09-05")
    wynik_2028 = uslugi_skrzynka.skrzynka_pracy(
        _cfg(tmp_path), conn, dzisiaj=date(2028, 3, 15)
    )
    utrata_2027 = next(
        p for p in wynik_2028.pozycje if p.identyfikator == "vat-utrata:2028"
    )
    assert (
        "Od 2027 r. do limitu wlicza się też przemieszczenie własnych "
        "towarów do innego państwa UE (art. 113 ust. 1a ustawy o VAT)"
        in utrata_2027.zdanie
    )
# --- granice progów licznika grosz po groszu ----------------------------------


@pytest.mark.parametrize(
    ("netto", "poziom", "procent"),
    (
        ("191999.99", "cisza", Decimal("79")),
        ("192000.00", "ostrzezenie", Decimal("80")),
        ("192000.01", "ostrzezenie", Decimal("80")),
        ("227999.99", "ostrzezenie", Decimal("94")),
        ("228000.00", "alarm", Decimal("95")),
        ("228000.01", "alarm", Decimal("95")),
        ("239999.99", "alarm", Decimal("99")),
        ("240000.00", "przekroczony", Decimal("100")),
        ("240000.01", "przekroczony", Decimal("100")),
    ),
)
def test_granice_poziomow_przy_pelnym_limicie(
    conn, tmp_path: Path, netto: str, poziom: str, procent: Decimal
):
    """Progi licznika przy pełnym limicie 240 000,00 zł, grosz po groszu:
    192 000,00 zł (80% limitu) to pierwsza kwota „ostrzeżenia", 228 000,00
    zł (95%) pierwsza „alarmu", 240 000,00 zł (limit) pierwsza
    „przekroczonego". Równość z progiem wchodzi na poziom (porównanie
    `>=`), grosz mniej zostaje pod poziomem, a grosz więcej nie podnosi
    poziomu dalej; przy samym limicie równość to tylko klasyfikacja
    poziomu, bo utrata prawa (art. 113 ust. 5) zaczyna się od KOLEJNEJ
    sprzedaży."""
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", netto)
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)
    assert licznik is not None
    assert licznik.limit == LIMIT_2026
    assert licznik.uzycie == Decimal(netto)
    assert licznik.poziom == poziom
    assert licznik.procent == procent


@pytest.mark.parametrize(
    ("netto", "poziom", "procent"),
    (
        ("96789.03", "cisza", Decimal("79")),
        ("96789.04", "ostrzezenie", Decimal("80")),
        ("96789.05", "ostrzezenie", Decimal("80")),
        ("114936.98", "ostrzezenie", Decimal("94")),
        ("114936.99", "alarm", Decimal("95")),
        ("120986.30", "przekroczony", Decimal("100")),
        ("120986.31", "przekroczony", Decimal("100")),
    ),
)
def test_granice_poziomow_przy_limicie_z_proporcji(
    conn, tmp_path: Path, netto: str, poziom: str, procent: Decimal
):
    """Te same granice przy limicie PO proporcji z art. 113 ust. 9:
    start w połowie roku (ta sama data co w testach proporcji wyżej)
    daje 184/365 × 240 000 = 120 986,30 zł, więc próg
    ostrzeżenia to 96 789,04 zł (80%), a próg alarmu 120 986,30 × 95%
    = 114 936,985 zł — kwota MIĘDZY groszami, więc granica w siatce
    groszy jest ustalona: 114 936,98 zł zostaje „ostrzeżeniem" (94%),
    a pierwszą kwotą alarmu jest 114 936,99 zł (95%). Równość
    z zredukowanym limitem to poziom „przekroczony", grosz nad nim
    — to samo."""
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", netto)
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1)),
        conn,
        rok=ROK,
        dzisiaj=DZISIAJ,
    )
    assert licznik is not None
    assert licznik.limit == Decimal("120986.30")
    assert licznik.uzycie == Decimal(netto)
    assert licznik.poziom == poziom
    assert licznik.procent == procent


def test_skrzynka_ostrzezenie_dokladnie_na_progu_80(conn, tmp_path: Path):
    # Sprzedaż 192 000,00 zł = dokładnie 80% limitu: pierwsza kwota z
    # pozycją „ostrzeżenie" (waga Średnia, próg w zdaniu); grosz mniej
    # pozycji nie daje (cisza w testach granic powyżej).
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "192000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.waga == "Średni"
    assert "Próg ostrzeżenia 80%." in pozycja.zdanie
    assert "(192000,00 z 240000,00 zł)" in pozycja.zdanie


def test_skrzynka_alarm_dokladnie_na_progu_95(conn, tmp_path: Path):
    # Sprzedaż 228 000,00 zł = dokładnie 95% limitu: pozycja „alarm" z
    # progiem w zdaniu, jeszcze BEZ orzekania o roku następnym — to ma
    # tylko poziom „przekroczony".
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "228000.00")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.waga == "Wysoki"
    assert "Próg alarmu 95%." in pozycja.zdanie
    assert "Skutek sięga roku następnego" not in pozycja.zdanie


def test_skrzynka_grosz_nad_limitem_przekroczony(conn, tmp_path: Path):
    # Sprzedaż 240 000,01 zł — grosz nad limitem: poziom „przekroczony"
    # z pełnymi skutkami (skutek na rok następny, warunkowa aktualizacja
    # VAT-R); sama równość 240 000,00 zł tych skutków nie ma.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "240000.01")
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul == (
        "Sprzedaż roku 2026 przekroczył limit zwolnienia z VAT"
    )
    assert pozycja.zdanie.startswith(
        "Suma to sprzedaż z rejestru VAT, raportów kasy oraz przychodu bez faktury z KPiR albo z ewidencji ryczałtu"
    )
    assert "Skutek sięga roku następnego" in pozycja.zdanie
    assert pozycja.naprawa.startswith("Jeżeli po wyłączeniach z art. 113 ust. 2")
    assert pozycja.waga == "Wysoki"


def test_skrzynka_rowne_limitowi_proporcji_doszlo_do_limitu(
    conn, tmp_path: Path
):
    # Równość „doszła do limitu" przy limicie PO proporcji: start
    # w połowie roku daje limit 120 986,30 zł i sprzedaż dokładnie tyle.
    # Zaokrąglenie zredukowanego limitu (184/365, grosze HALF_UP) nie
    # wyprowadza z gałęzi równości: bez orzekania o utracie prawa,
    # o roku następnym i bez polecenia VAT-R, jak przy pełnym limicie.
    _profil_zwolniony(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 1))
    _sprzedaz(conn, "23", "120986.30")
    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul == (
        "Sprzedaż roku 2026 doszła do limitu zwolnienia z VAT"
    )
    assert "(120986,30 z 120986,30 zł)" in pozycja.zdanie
    assert "Równość z limitem prawa jeszcze nie odbiera" in pozycja.zdanie
    assert "Skutek sięga roku następnego" not in pozycja.zdanie
    assert "VAT-R" not in pozycja.naprawa
    assert pozycja.waga == "Wysoki"


# --- utrata w roku: przekroczenie 15 września --------------------------------
#
# Ręcznie: limit 2026 to 240 000,00 zł. Sprzedaż 20.08 200 000,00, 1.09 +30 000,00
# (suma 230 000,00, poniżej limitu), 15.09 +20 000,00 (suma 250 000,00, przekroczenie).
# Zwolnienie traci moc od 15.09 (art. 113 ust. 5), sierpień i wrzesień do 14.09 są zwolnione.


def _zwolniony_do_14_wrzesnia_czynny_od_15(conn: sqlite3.Connection) -> None:
    _profil_zwolniony(conn)
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 9, 15),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )


def _sprzedaz_przed_i_po_15_wrzesnia(conn: sqlite3.Connection) -> None:
    _sprzedaz(conn, "23", "200000.00", numer="FV/2026/1", data="2026-08-20")
    _sprzedaz(conn, "23", "30000.00", numer="FV/2026/2", data="2026-09-01")
    _sprzedaz(conn, "23", "20000.00", numer="FV/2026/3", data="2026-09-15")


_SPRZEDAWCA_ATRAPY = Podmiot(
    nip=NIP_TESTOWY,
    nazwa="Testowa firma",
    adres_l1="ul. Testowa 1",
    adres_l2="00-001 Testowo",
)


def _faktura_do_ostrzezenia(
    dzien: date,
    netto: str,
    tryb: str = "zwolniony_113",
    *,
    dostawa_srodka_trwalego: bool | None = None,
    liczba_pozycji: int = 1,
) -> DaneFaktury:
    """Prawdziwy `DaneFaktury` dla ostrzeżeń i odmowy zw: krajowy nabywca z NIP, bez usługi z art. 19a ust. 5 pkt 4
    i bez terminu płatności, tak jak domyślne wartości `DaneFaktury`. Kwota `netto` dzieli się równo między
    `liczba_pozycji` pozycji, więc suma pozycji to zawsze `netto`: 30 000,00 zł na dwie pozycje to 15 000,00 zł na
    pozycję. Tryb `zwolniony_113` niesie stawkę zw, a tryb `vat` stawkę 23 %, bo tryb `vat` nie niesie zw."""
    kwota = Decimal(netto)
    udzial = kwota / liczba_pozycji
    if udzial * liczba_pozycji != kwota:
        raise ValueError(f"Kwota {netto} nie dzieli się równo na {liczba_pozycji} pozycje.")
    stawka = "zw" if tryb == "zwolniony_113" else "23"
    return DaneFaktury(
        numer="FV/2026/ATRAPA",
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Testowo",
        sprzedawca=_SPRZEDAWCA_ATRAPY,
        nabywca=Podmiot(
            nip="1111111111",
            nazwa="Nabywca testowy",
            adres_l1="ul. Testowa 2",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat=tryb,
        pozycje=tuple(
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=udzial,
                stawka_vat=stawka,
            )
            for _ in range(liczba_pozycji)
        ),
        dostawa_srodka_trwalego=dostawa_srodka_trwalego,
    )


def test_status_zwolniony_do_dnia_utraty_i_czynny_od_niego(conn, tmp_path: Path):
    _zwolniony_do_14_wrzesnia_czynny_od_15(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    cfg = _cfg(tmp_path)
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 8, 31)) == "zwolniony"
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 14)) == "zwolniony"
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 15)) == "czynny"


def test_brak_vat_r_przed_dniem_utraty_daje_status_utrata(conn, tmp_path: Path):
    # Profil bez rejestracji jako czynny: zwolnienie utracone 15.09, VAT-R nie
    # była zgłoszona przed tym dniem, więc od 15.09 status to `utrata`, nie czynny.
    _profil_zwolniony(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    cfg = _cfg(tmp_path)
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 14)) == "zwolniony"
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 15)) == "utrata"
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 30)) == "utrata"


def test_licznik_w_roku_utraty_wskazuje_czynnosc_i_dzien(conn, tmp_path: Path):
    _zwolniony_do_14_wrzesnia_czynny_od_15(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 9, 20))
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    assert licznik.uzycie == Decimal("250000.00")
    assert licznik.utrata is not None
    assert licznik.utrata.przekroczenie.numer == "FV/2026/3"
    assert licznik.utrata.przekroczenie.data == date(2026, 9, 15)
    assert licznik.utrata.zadeklarowany_od == date(2026, 9, 15)
    assert licznik.utrata.spozniona is False


def test_skrzynka_wskazuje_fakture_ktora_przekroczyla_limit(conn, tmp_path: Path):
    _zwolniony_do_14_wrzesnia_czynny_od_15(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=date(2026, 9, 20))
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul == "Sprzedaż roku 2026 przekroczył limit zwolnienia z VAT"
    assert "FV/2026/3 z dnia 2026-09-15" in pozycja.zdanie
    assert pozycja.zdanie.startswith("Suma to sprzedaż z rejestru VAT, raportów kasy")
    assert pozycja.naprawa.startswith("Jeżeli po wyłączeniach z art. 113 ust. 2")


def test_skrzynka_utrata_bez_vat_r_mowi_o_spoznieniu(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=date(2026, 9, 20))
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert "nie zawiera VAT od tego dnia" in pozycja.zdanie
    assert "spóźnienie nie cofa utraty" in pozycja.naprawa


def _pozycja_utraty_spolki(conn, tmp_path: Path, *, czynny_od: date | None):
    """Pozycja `vat-limit:2026` spółki z utratą 15.09.2026 i kartoteką czynną od `czynny_od` (albo bez kartoteki czynnej)."""
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2026, 1, 1), status_vat="zwolniony", podstawa="zwolnienie z art. 113"
    )
    if czynny_od is not None:
        podatki_status_vat.ustal_spolki(
            conn, obowiazuje_od=czynny_od, status_vat="czynny", podstawa="VAT-R przed utratą"
        )
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    cfg = _cfg(tmp_path, status_vat="czynny", forma_prawna="sp_zoo")
    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 9, 20))
    return next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")


def test_skrzynka_utrata_spolki_bez_vat_r_wskazuje_kartoteke(conn, tmp_path: Path):
    # Odmiana: utrata bez VAT w kartotece spółki od dnia utraty (zadeklarowany_od None).
    pozycja = _pozycja_utraty_spolki(conn, tmp_path, czynny_od=None)
    assert "Kartoteka statusu VAT spółki nie zawiera VAT od tego dnia" in pozycja.zdanie
    assert "profil" not in pozycja.zdanie
    assert "profilu" not in pozycja.naprawa
    assert "spóźnienie nie cofa utraty" in pozycja.naprawa


def test_skrzynka_utrata_spolki_z_kartoteka_po_dniu_utraty_mowi_o_spoznieniu(conn, tmp_path: Path):
    # Odmiana: kartoteka spółki czynna dopiero dzień po utracie z 15.09.2026, więc zgłoszenie było spóźnione.
    pozycja = _pozycja_utraty_spolki(conn, tmp_path, czynny_od=date(2026, 9, 16))
    assert "Kartoteka statusu VAT spółki zaczyna VAT dopiero od 2026-09-16" in pozycja.zdanie
    assert "profil" not in pozycja.zdanie
    assert "spóźnienie nie cofa utraty" in pozycja.naprawa


def test_skrzynka_utrata_spolki_z_kartoteka_od_dnia_utraty_mowi_o_vat_od_dnia(conn, tmp_path: Path):
    # Odmiana: kartoteka spółki czynna od dnia utraty, zgłoszenie VAT-R do sprawdzenia. Spółka czynna wcześniej
    # nie korzystałaby już ze zwolnienia, więc nie miałaby czego utracić.
    pozycja = _pozycja_utraty_spolki(conn, tmp_path, czynny_od=date(2026, 9, 15))
    assert "Kartoteka statusu VAT spółki ma VAT od 2026-09-15" in pozycja.zdanie
    assert "profil" not in pozycja.zdanie
    assert "profilu" not in pozycja.naprawa


def test_nieustalona_utrata_bez_profilu_nie_zgaduje_czynny_od_stycznia(conn, tmp_path: Path):
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    cfg = _cfg(tmp_path, status_vat="czynny")
    licznik = zwolnienie_vat.licznik(cfg, conn, rok=ROK, dzisiaj=date(2026, 9, 20))
    assert isinstance(licznik, zwolnienie_vat.NieustalonaUtrata)
    assert licznik.przekroczenie.numer == "FV/2026/3"
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 15)) == "nieustalony"
    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 9, 20))
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul == "Nie wiadomo, od kiedy firma jest czynnym podatnikiem VAT"


def test_nieustalona_utrata_spolki_radzi_kartoteke_a_nie_profil(conn, tmp_path: Path):
    # Spółka nie ma profilu podatkowego (`zapisz_profil_podatkowy` odmawia), więc rada i zdanie wskazują
    # kartotekę statusu VAT spółki. Rada firmy (profil) zostaje w teście wyżej.
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    cfg = _cfg(tmp_path, status_vat="czynny", forma_prawna="sp_zoo")
    wynik = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 9, 20))
    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "vat-limit:2026")
    assert pozycja.tytul == "Nie wiadomo, od kiedy firma jest czynnym podatnikiem VAT"
    # Kartoteka jest pusta: program zna dzień przekroczenia, ale nie dzień, od którego spółka ma status, więc go nie wpisuje.
    assert "vat-spolki ustal --od <RRRR-MM-DD> --status-vat <" in pozycja.naprawa
    assert "nie później niż 2026-09-15" in pozycja.naprawa
    assert "profil" not in pozycja.naprawa
    assert "Żaden wpis kartoteki statusu VAT spółki nie obejmuje dnia 2026-09-15" in pozycja.zdanie
    assert "profil" not in pozycja.zdanie


def test_odmowa_sprzedaz_ponad_limit_przed_numerem(conn, tmp_path: Path):
    # Sprzedaż zwolniona, która sama przekracza limit (art. 113 ust. 5), ma VAT: program
    # odmawia jej jako zwolnionej, zanim powstanie numer. Ostrzeżenia tu nie ma.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00", numer="FV/2026/1", data="2026-08-20")
    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        _cfg(tmp_path), conn, _faktura_do_ostrzezenia(date(2026, 9, 15), "40001.00")
    )
    assert odmowa is not None
    assert "przekroczyłaby limit" in odmowa
    assert "240000,00 zł" in odmowa
    assert "podlega VAT" in odmowa
    assert (
        zwolnienie_vat.ostrzezenia_dla_faktury(
            _cfg(tmp_path), conn, _faktura_do_ostrzezenia(date(2026, 9, 15), "40001.00")
        )
        == ()
    )


def test_ostrzezenie_nie_pada_przy_rowno_limitowi(conn, tmp_path: Path):
    # Równość z limitem nie przekracza go (art. 113 ust. 1): grosz pod limitem nie ostrzega.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00", numer="FV/2026/1", data="2026-08-20")
    assert (
        zwolnienie_vat.ostrzezenia_dla_faktury(
            _cfg(tmp_path), conn, _faktura_do_ostrzezenia(date(2026, 9, 15), "40000.00")
        )
        == ()
    )


def test_faktura_sme_nie_podlega_odmowie_z_art_113(conn, tmp_path: Path):
    # Ręcznie: sprzedaż krajowa 200 000,00 zł + 40 001,00 zł = 240 001,00 zł > 240 000,00 zł, czyli to samo
    # co odmowa w teście wyżej. Faktura SME (art. 113b ust. 1) nie ma limitu z art. 113: jedyny próg to
    # 100 000 euro, który pilnuje `uslugi.sme`, więc krajowa odmowa i ostrzeżenia się nie pojawiają.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "200000.00", numer="FV/2026/1", data="2026-08-20")
    sme = replace(_faktura_do_ostrzezenia(date(2026, 9, 15), "40001.00"), zwolnienie_sme_kraj="DE")
    cfg = _cfg(tmp_path)

    assert zwolnienie_vat.odmowa_zw_po_przekroczeniu(cfg, conn, sme) is None
    assert zwolnienie_vat.ostrzezenia_dla_faktury(cfg, conn, sme) == ()


def test_faktura_zwolniona_po_utracie_bez_vat_r_jest_odmowana(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        _cfg(tmp_path), conn, _faktura_do_ostrzezenia(date(2026, 9, 20), "1000.00")
    )
    assert odmowa is not None
    assert "2026-09-15" in odmowa
    assert "podlega VAT" in odmowa


def test_faktura_w_dniu_utraty_z_profil_czynny_od_tego_dnia_ma_ostrzezenie_o_vat_r(
    conn, tmp_path: Path
):
    # Profil czynny od 15.09, czyli dokładnie od dnia utraty (art. 113 ust. 5):
    # art. 96 ust. 5 pkt 2 (Dz.U. 2026 poz. 1263) każe zgłosić VAT-R PRZED tym
    # dniem — dosłownie: aktualizacja zgłoszenia „w terminach: […] 2) przed
    # dniem, w którym podatnik traci prawo do zwolnienia, o którym mowa w
    # art. 113 ust. 1 i 9, w przypadku utraty tego prawa" — więc ostrzeżenie
    # każe sprawdzić termin złożenia, zamiast pokazywać zwykłe „czynny".
    _zwolniony_do_14_wrzesnia_czynny_od_15(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        _cfg(tmp_path), conn, _faktura_do_ostrzezenia(date(2026, 9, 15), "1000.00")
    )
    assert odmowa is not None
    assert "zaczyna VAT od tego samego dnia" in odmowa
    assert "PRZED dniem utraty" in odmowa


def test_odmowa_zw_spolki_w_dniu_utraty_wskazuje_kartoteke_a_nie_profil(conn, tmp_path: Path):
    # Kartoteka spółki: zwolniona do 14.09.2026, czynna od 15.09 (dzień utraty). Odmowa mówi o wpisie kartoteki.
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2026, 1, 1), status_vat="zwolniony", podstawa="zwolnienie z art. 113"
    )
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2026, 9, 15), status_vat="czynny", podstawa="VAT-R przed utratą"
    )
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        _cfg(tmp_path, forma_prawna="sp_zoo"), conn, _faktura_do_ostrzezenia(date(2026, 9, 15), "1000.00")
    )
    assert odmowa is not None
    assert "wpis kartoteki statusu VAT spółki zaczyna VAT od tego samego dnia" in odmowa
    assert "profil" not in odmowa


def test_utrata_bez_profilu_na_dzien_przekroczenia_czyta_pozniejsza_rejestracje(
    conn, tmp_path: Path
):
    # Config „niezarejestrowany", przekroczenie 5.09 bez profilu obejmującego
    # ten dzień, ale profil zaczyna VAT 1.10: `zadeklarowany_od` pokazuje tę
    # rejestrację tak samo jak gałąź z profilem obejmującym dzień przekroczenia,
    # więc skrzynka mówi „profil zaczyna VAT od…", a nie „rejestracji nie ma".
    _profil_czynny_od(conn, date(2026, 10, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2026/1", data="2026-09-05")
    licznik = zwolnienie_vat.licznik(
        _cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 10, 5)
    )
    assert isinstance(licznik, zwolnienie_vat.LicznikZwolnienia)
    assert licznik.utrata is not None
    assert licznik.utrata.spozniona is True
    assert licznik.utrata.zadeklarowany_od == date(2026, 10, 1)


def test_faktura_z_vat_nie_dostaje_ostrzezen_limitu(conn, tmp_path: Path):
    _profil_zwolniony(conn)
    _sprzedaz_przed_i_po_15_wrzesnia(conn)
    assert (
        zwolnienie_vat.ostrzezenia_dla_faktury(
            _cfg(tmp_path), conn, _faktura_do_ostrzezenia(date(2026, 9, 20), "1000.00", tryb="vat")
        )
        == ()
    )


def test_z_ostrzezeniami_limitu_odmawia_przed_numerem(conn, tmp_path: Path):
    # Okno, web i CLI wystawiają fakturę tym samym owijaczem: odmowa limitu zapada przy
    # budowie danych, czyli przed rezerwacją numeru i wysyłką do KSeF.
    # Suma 239 000,00 zł + 2 000,00 zł = 241 000,00 zł > 240 000,00 zł.
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "239000.00", numer="FV/2026/1", data="2026-08-05")
    zbuduj, ostrzezenia = zwolnienie_vat.z_ostrzezeniami_limitu(
        _cfg(tmp_path), conn, lambda numer: _faktura_do_ostrzezenia(DZISIAJ, "2000.00")
    )
    assert ostrzezenia == []
    with pytest.raises(FakturyError, match="241000,00 z 240000,00 zł"):
        zbuduj("FV/2026/2")
    assert ostrzezenia == []


# --- utrata z roku poprzedniego (art. 113 ust. 1 i 11) ----------------------


def _profil_czynny_od(conn: sqlite3.Connection, od: date) -> None:
    # Profil zwolniony z tym samym startem musi się skończyć dzień przed `od`
    # (`profil.zapisz` odrzuca nakładanie okresów), więc domykamy go tutaj.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )


def test_przejscie_roku_status_utrata_od_1_stycznia(conn, tmp_path: Path):
    # Suma 2025 r. 250 000,00 zł > 240 000,00 zł: zwolnienie nie przysługuje od
    # 1.01.2026 (art. 113 ust. 1 i 11). Profil zwolniony, VAT-R nie zgłoszona:
    # status na 2.01.2026 to `utrata`, nie `zwolniony` z profilu. Przepis
    # (Dz.U. 2026 poz. 1263, jednolity tekst): art. 113 ust. 5 — „Jeżeli
    # wartość sprzedaży zwolnionej od podatku na podstawie ust. 1 przekroczy
    # kwotę, o której mowa w ust. 1, zwolnienie traci moc począwszy od
    # czynności, którą przekroczono tę kwotę."; art. 113 ust. 11 — podatnik
    # może ponownie skorzystać ze zwolnienia „nie wcześniej niż po upływie
    # roku, licząc od końca roku, w którym utracił prawo do zwolnienia".
    _profil_zwolniony(conn, od=date(2025, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-09-05")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 1, 2)) == "utrata"


def test_przejscie_roku_faktura_zwolniona_2_stycznia_odmowa(conn, tmp_path: Path):
    # Ta sama sytuacja co wyżej: faktura zwolniona z dnia 2.01.2026 podlega VAT,
    # więc program odmawia wystawienia jej bez VAT.
    _profil_zwolniony(conn, od=date(2025, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-09-05")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        cfg, conn, _faktura_do_ostrzezenia(date(2026, 1, 2), "1000.00")
    )
    assert odmowa is not None
    assert "nie przysługuje w 2026 r." in odmowa
    assert "250000,00" in odmowa
    assert "podlega VAT" in odmowa


def test_przejscie_roku_bez_utraty_nie_ostrzega_2_stycznia(conn, tmp_path: Path):
    # Suma 2025 r. 200 000,00 zł <= 240 000,00 zł: zwolnienie działa w 2026 r.,
    # więc faktura zwolniona 2.01.2026 bez ostrzeżenia o utracie.
    _profil_zwolniony(conn, od=date(2025, 1, 1))
    _sprzedaz(conn, "23", "200000.00", numer="FV/2025/1", data="2025-09-05")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 1, 2)) == "zwolniony"
    assert zwolnienie_vat.ostrzezenia_dla_faktury(
        cfg, conn, _faktura_do_ostrzezenia(date(2026, 1, 2), "1000.00")
    ) == ()


def test_przejscie_roku_czynny_od_1_stycznia_status_czynny(conn, tmp_path: Path):
    # Suma 2025 r. ponad progiem, ale profil VAT obowiązuje od 1.01.2026: status
    # na 2.01.2026 to `czynny` (zgłoszenie przed dniem utraty), nie `utrata`.
    _profil_zwolniony(conn, od=date(2025, 1, 1), do=date(2025, 12, 31))
    _profil_czynny_od(conn, date(2026, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-09-05")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 1, 2)) == "czynny"


def test_przejscie_roku_suma_2026_daje_utrate_od_2027(conn, tmp_path: Path):
    # Suma 2026 r. 250 000,00 zł przekracza limit 5.09.2026 (art. 113 ust. 5): od
    # tej dnia faktura z VAT, a zwolnienie nie działa w 2027 r. (ust. 11 i ust. 1).
    # Faktura zwolniona 2.01.2027 dostaje ostrzeżenie o utracie z roku poprzedniego.
    _profil_zwolniony(conn, od=date(2026, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2026/1", data="2026-09-05")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2025, 1, 1))
    odmowa_2026 = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        cfg, conn, _faktura_do_ostrzezenia(date(2026, 12, 31), "1000.00")
    )
    assert odmowa_2026 is not None
    assert "nie przysługuje w 2027 r." not in odmowa_2026
    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        cfg, conn, _faktura_do_ostrzezenia(date(2027, 1, 2), "1000.00")
    )
    assert odmowa is not None
    assert "nie przysługuje w 2027 r." in odmowa


def test_utrata_z_roku_poprzedniego_status_idzie_za_profilem_dnia(conn, tmp_path: Path):
    # Utrata z 2025 r. (suma 250 000,00 zł). Profil zwolniony do 14.09.2026, potem
    # czynny od 15.09.2026: status to profil dnia, nie stały `utrata` z 1 stycznia.
    _profil_zwolniony(conn, od=date(2025, 1, 1), do=date(2026, 9, 14))
    _profil_czynny_od(conn, date(2026, 9, 15))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-09-05")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    poprzedni = zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2026)
    suma_2025 = zwolnienie_vat._suma(zwolnienie_vat._wiersze_roku(conn, 2025))
    assert poprzedni is not None, f"suma 2025={suma_2025}, profil={podatki_profil.lista(conn)}"
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 8, 31)) == "utrata"
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 15)) == "czynny"


def test_prog_przejsciowy_2025_nie_czyta_rejestru_ni_stawek(monkeypatch, conn, tmp_path: Path):
    # Próg 2025 (240 000 zł, w proporcji dla startu w 2025 r.) pochodzi z art. 2
    # ust. 1 i 2 ustawy Dz.U. 2025 poz. 896 — przepis przejściowy w kodzie, nie
    # z rejestru reguł ani z modułu stawek 2025 (takiego modułu nie ma). Cytat
    # z art. 2 ust. 2 (Dz.U. 2025 poz. 896): „Podatnicy posiadający siedzibę
    # działalności gospodarczej na terytorium kraju, którzy rozpoczęli w 2025 r.
    # wykonywanie czynności określonych w art. 5 ustawy zmienianej w art. 1,
    # u których wartość sprzedaży, w proporcji do okresu prowadzonej działalności
    # gospodarczej, przekroczyła 200 000 zł i nie przekroczyła 240 000 zł, mogą
    # skorzystać ze zwolnienia, o którym mowa w art. 113 ust. 1 ustawy zmienianej
    # w art. 1, w brzmieniu nadanym niniejszą ustawą." (art. 1: w ust. 1 art. 113
    # wyrazy „kwoty 200 000 zł" zastąpione „kwoty 240 000 zł"). Gdyby
    # `limit_roku` był czytany dla 2025, brak okna w rejestrze albo brak modułu
    # po cichu wyłączałby cały test roku poprzedniego.

    def odmowa(rok: int) -> Decimal:
        raise AssertionError(f"limit_roku({rok}) nie powinien być czytany przy sprawdzaniu roku 2025")

    monkeypatch.setattr(zwolnienie_vat, "limit_roku", odmowa)
    _profil_zwolniony(conn, od=date(2025, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2025/1", data="2025-09-05")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2024, 1, 1))
    utrata = zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2026)
    assert isinstance(utrata, zwolnienie_vat.UtrataPrawaWRoku)
    assert utrata.limit == Decimal("240000.00")


def test_czynny_od_lat_nad_limitem_nie_daje_utraty_w_roku(conn, tmp_path: Path):
    # Ręcznie: VAT od 1.01.2020 (czynny cały 2025 r.), sprzedaż 2025 r. 300 000,00 zł netto w K_19.
    # Limit 2025 w pełnej proporcji (start w 2020 r.): 240 000,00 zł, czyli suma go przekracza.
    # Zwolnienia w 2025 r. nie było, więc nie ma czego utracić: w 2026 r. nie ma pozycji o utracie.
    _profil_czynny_od(conn, date(2020, 1, 1))
    _sprzedaz(conn, "23", "300000.00", numer="FV/2025/1", data="2025-06-01")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1), status_vat="czynny")

    assert zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2026) is None
    assert zwolnienie_vat.licznik(cfg, conn, rok=2026, dzisiaj=date(2026, 3, 10)) is None


def _czynny_do_konca_roku(conn: sqlite3.Connection, *, od: date, do: date) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )


def test_korekta_w_tym_samym_roku_ponizej_limitu_nie_odbiera_zwolnienia_od_stycznia(conn, tmp_path: Path):
    # Ręcznie: 250 000,00 zł w czerwcu i −20 000,00 zł we wrześniu 2026 r. dają za rok 230 000,00 zł, czyli mniej niż
    # limit 240 000,00 zł. W ciągu roku suma była wyższa od limitu, ale o roku 2027 decyduje wartość całego roku.
    _czynny_do_konca_roku(conn, od=date(2020, 1, 1), do=date(2026, 12, 31))
    _profil_zwolniony(conn, od=date(2027, 1, 1))
    _sprzedaz(conn, "23", "250000.00", numer="FV/2026/1", data="2026-06-10")
    _sprzedaz(conn, "23", "-20000.00", numer="FV/2026/2", data="2026-09-10")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1))

    assert zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2027) is None


def test_sprzedaz_ponad_limit_w_2026_odbiera_zwolnienie_od_2027_mimo_czynnosci_w_2026(conn, tmp_path: Path):
    # Ręcznie: sprzedaż 2026 r. 900 000,00 zł netto (K_19) > limit 2026 z rejestru 240 000,00 zł. Firma czynna
    # do 31.12.2026, od 1.01.2027 zwolniona. Zwolnienia w 2027 r. nie ma: art. 113 ust. 1 wymaga, by sprzedaż
    # roku poprzedniego nie przekroczyła limitu, niezależnie od tego, czy firma była wtedy czynna.
    _czynny_do_konca_roku(conn, od=date(2020, 1, 1), do=date(2026, 12, 31))
    _profil_zwolniony(conn, od=date(2027, 1, 1))
    _sprzedaz(conn, "23", "900000.00", numer="FV/2026/1", data="2026-06-10")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1))

    utrata = zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2027)

    assert isinstance(utrata, zwolnienie_vat.UtrataPrawaWRoku)
    assert utrata.suma == Decimal("900000.00")
    assert utrata.limit == Decimal("240000.00")
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2027, 1, 5)) == "utrata"
    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(
        cfg, conn, _faktura_do_ostrzezenia(date(2027, 1, 5), "1000.00")
    )
    assert odmowa is not None
    assert "nie przysługuje w 2027 r." in odmowa


def test_firma_czynna_w_obu_latach_nie_dostaje_utraty(conn, tmp_path: Path):
    # Ręcznie: sprzedaż 2026 r. 900 000,00 zł netto, ale firma czynna przez cały 2026 i 2027 r. Zwolnienia nie
    # było, więc nie ma czego utracić: ani pozycji, ani statusu `utrata`, ani odmowy zw.
    _profil_czynny_od(conn, date(2020, 1, 1))
    _sprzedaz(conn, "23", "900000.00", numer="FV/2026/1", data="2026-06-10")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1), status_vat="czynny")

    assert zwolnienie_vat.utrata_z_roku_poprzedniego(cfg, conn, rok=2027) is None
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2027, 1, 5)) == "czynny"
    assert zwolnienie_vat.licznik(cfg, conn, rok=2027, dzisiaj=date(2027, 1, 5)) is None


def test_pusty_status_w_configu_bez_profilu_to_nieustalony_nie_zgadniety(conn, tmp_path: Path):
    # Start firmy zostawia `[dzialalnosc] status_vat = ""` (uslugi/inicjacja.py), a profilu jeszcze nie ma.
    # Status na dzień nie jest ani czynny, ani zwolniony, ani niezarejestrowany: program go nie zgaduje.
    cfg = _cfg(tmp_path, status_vat="")
    assert zwolnienie_vat.status_vat_na_dzien(cfg, conn, date(2026, 9, 5)) == "nieustalony"


def test_najem_art19a_ust5_pkt4_liczy_limit_dniem_wystawienia_a_zwykla_usluga_dniem_wykonania(conn):
    # Najem (art. 19a ust. 5 pkt 4 lit. b) ma obowiązek z wystawieniem faktury. Faktura za grudzień 2026 r.
    # wystawiona w terminie 5.01.2027 r. (termin płatności 20.01.2027 r.) ma obowiązek 5.01.2027 r., więc wchodzi
    # do limitu 2027 r., jak w rejestrze VAT.
    # Zwykła usługa z tymi samymi datami (ust. 1) ma obowiązek w dniu wykonania: 31.12.2026 r.
    najem = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2027/1", data="2027-01-05", pozycje=(("zw", "1000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113', data_sprzedazy = '2026-12-31', "
        "usluga_art19a_5pkt4 = 1, termin_platnosci = '2027-01-20' WHERE id = ?",
        (najem,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, najem)

    zwykla = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2027/2", data="2027-01-05", pozycje=(("zw", "500.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113', data_sprzedazy = '2026-12-31', "
        "termin_platnosci = '2027-01-20' WHERE id = ?",
        (zwykla,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, zwykla)

    assert [(w.numer, w.dzien, w.netto) for w in zwolnienie_vat._wiersze_roku(conn, 2027)] == [
        ("FV/2027/1", date(2027, 1, 5), Decimal("1000.00"))
    ]
    assert [(w.numer, w.dzien, w.netto) for w in zwolnienie_vat._wiersze_roku(conn, 2026)] == [
        ("FV/2027/2", date(2026, 12, 31), Decimal("500.00"))
    ]


def test_korekta_typu_2_liczy_sie_w_dniu_wystawienia_korekty_nie_sprzedazy(conn, tmp_path: Path):
    # Ręcznie: 100 000,00 zł (FV/2026/1, 10.03) + 150 000,00 zł zw (FV/2026/2, 5.11) = 250 000,00 zł > 240 000,00 zł:
    # przekroczenie na FV/2026/2, dzień 5.11. FK/2026/1 typu 2 wystawiona 5.12 zmniejsza FV/2026/1 o 20 000,00 zł.
    # Typ 2 (TypKorekty 2 w FA(3)) ma skutek w dacie wystawienia korekty, więc wchodzi w grudzień, po przekroczeniu.
    # Data sprzedaży korekty to marzec jak u pierwotnej, więc gdyby ją czytać, korekta zeszłaby się w marcu do 80 000,00 zł
    # i przekroczenie by zniknęło (80 000 + 150 000 = 230 000 zł).
    _profil_zwolniony(conn)
    _sprzedaz(conn, "23", "100000.00", numer="FV/2026/1", data="2026-03-10")
    pierwotna = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0]
    _zw_113(conn, numer="FV/2026/2", data="2026-11-05", netto="150000.00")
    kor_id = _dodaj_fakture_sprzedazy(
        conn,
        numer="FK/2026/1",
        seria="FK",
        koryguje_fakture_id=pierwotna,
        typ_korekty=2,
        data="2026-12-05",
        pozycje=(("23", "100000.00", "23000.00"), ("23", "80000.00", "18400.00")),
    )
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET stan_przed = 1 WHERE faktura_id = ? AND lp = 1", (kor_id,)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET data_sprzedazy = '2026-03-10' WHERE id = ?", (kor_id,)
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, kor_id)

    wynik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=date(2026, 12, 28))

    assert isinstance(wynik, zwolnienie_vat.LicznikZwolnienia)
    assert wynik.utrata is not None
    assert (wynik.utrata.przekroczenie.numer, wynik.utrata.przekroczenie.data) == ("FV/2026/2", date(2026, 11, 5))


def test_wpis_kpir_bez_faktury_wlicza_sie_do_limitu_zwolnienia(conn, tmp_path: Path):
    """Ręcznie: 90 000,00 zł zw z faktury (FV/2026/1, 10.03) i 180 000,00 zł przychodu zaksięgowanego w KPiR bez
    faktury (15.06). Suma roku 270 000,00 zł > limit 240 000,00 zł: przekroczenie w dniu 15.06, bo dopiero wtedy
    suma narastająco przechodzi limit (90 000 + 180 000). Bez wpisów KPiR suma byłaby 90 000,00 zł i nic by nie
    przekraczała."""
    _profil_zwolniony(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="90000.00")
    kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK,
        miesiac="2026-06",
        data_zdarzenia=date(2026, 6, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta=NIP_TESTOWY,
        nazwa_kontrahenta="Klient bez faktury",
        opis="Sprzedaż bez faktury",
        kwota_netto=Decimal("180000.00"),
        nip_pracodawcow=[],
    )

    dane = zwolnienie_vat._rok(_cfg(tmp_path), conn, ROK)

    assert dane.suma == Decimal("270000.00")
    assert dane.bez_faktury == Decimal("180000.00")
    assert dane.przekroczenie is not None
    assert dane.przekroczenie.data == date(2026, 6, 15)


def test_dostawa_srodka_jedna_pozycja_nie_wchodzi_do_limitu_zw(conn, tmp_path: Path):
    """Ręcznie: sprzedaż zw 230 000,00 zł (1.03). Zbycie własnego auta 30 000,00 zł, jedna pozycja, flaga dostawy
    środka (art. 113 ust. 2 pkt 3). Po zbyciu suma nadal 230 000,00 zł <= 240 000,00 zł, więc odmowy nie ma.
    Bez wyłączenia jednopozycyjnej dostawy z sumy wyszłoby 260 000,00 zł i odmowa."""
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "230000.00", numer="FV/2026/1", data="2026-03-10")
    dane = _faktura_do_ostrzezenia(date(2026, 9, 5), "30000.00", dostawa_srodka_trwalego=True, liczba_pozycji=1)

    assert zwolnienie_vat.odmowa_zw_po_przekroczeniu(_cfg(tmp_path), conn, dane) is None


def test_dostawa_srodka_kilka_pozycji_odmawia_z_podpowiedzia(conn, tmp_path: Path):
    """Ręcznie: 230 000,00 zł zw (1.03) plus dostawa środka za 30 000,00 zł z dwiema pozycjami (5.09). Faktura z kilkoma
    pozycjami zostaje w sumie w całości, bo program nie zna kwoty samego składnika: 260 000,00 zł > 240 000,00 zł.
    Odmowa mówi, że przyczyną są kilka pozycji, żeby użytkownik wiedział, co rozdzielić."""
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "230000.00", numer="FV/2026/1", data="2026-03-10")
    dane = _faktura_do_ostrzezenia(date(2026, 9, 5), "30000.00", dostawa_srodka_trwalego=True, liczba_pozycji=2)

    odmowa = zwolnienie_vat.odmowa_zw_po_przekroczeniu(_cfg(tmp_path), conn, dane)

    assert odmowa is not None
    assert "kilkoma pozycjami" in odmowa


def test_licznik_pokazuje_czesc_bez_faktury_osobno(conn, tmp_path: Path):
    """Ręcznie: 90 000,00 zł zw z faktury (FV/2026/1, 10.03) i 60 000,00 zł przychodu KPiR bez faktury (15.06).
    Suma 150 000,00 zł z limitu 240 000,00 zł, a w tym 60 000,00 zł bez faktury. Licznik pokazuje obie wartości,
    a zdanie o części bez faktury mówi, skąd jest ta kwota."""
    _profil_zwolniony(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="90000.00")
    kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK,
        miesiac="2026-06",
        data_zdarzenia=date(2026, 6, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta=NIP_TESTOWY,
        nazwa_kontrahenta="Klient bez faktury",
        opis="Sprzedaż bez faktury",
        kwota_netto=Decimal("60000.00"),
        nip_pracodawcow=[],
    )

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("150000.00")
    assert licznik.w_tym_bez_faktury == Decimal("60000.00")
    assert "60000,00" in licznik.zdanie_bez_faktury()


def test_ryczalt_przychod_bez_faktury_wchodzi_do_limitu_zwolnienia(conn, tmp_path: Path):
    """Ręcznie: zwolniony ryczałtowiec. Przychód 90 000,00 zł z faktury FV/2026/1 (10.03) i wpis ewidencji ryczałtu
    60 000,00 zł bez faktury (numer PAR/2026/7, data uzyskania 15.06). Razem 150 000,00 zł z limitu 240 000,00 zł.
    Wpis ryczałtu nie zasila rejestru VAT, więc bez poprawki suma byłaby 90 000,00 zł."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="90000.00")
    conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent) "
        "VALUES ('2026-06-15', '2026-06-15', 'PAR/2026/7', '60000.00', '2', '17')"
    )
    conn.commit()

    dane = zwolnienie_vat._rok(_cfg(tmp_path), conn, ROK)

    assert dane.suma == Decimal("150000.00")
    assert dane.bez_faktury == Decimal("60000.00")


def test_raport_kasy_zw_i_23_procent_wchodza_do_limitu(conn, tmp_path: Path):
    """Ręcznie: raport RO zw 200 000,00 zł brutto (zw nie ma VAT, netto to brutto) z 5.09.2026 i raport RO 23 %
    61 500,00 zł brutto z 10.09.2026, netto 61 500,00 / 1,23 = 50 000,00 zł. Suma roku 250 000,00 zł > limit
    240 000,00 zł: przekroczenie w dniu 10.09.2026, bo 200 000 zł samo jeszcze limitu nie przekracza.
    Stary kod nie czytał `rejestr_vat_raport_kasy`: suma wynosiła 0 zł, a przekroczenia nie było."""
    _profil_zwolniony(conn)
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 9, 5), stawka="zw", brutto=Decimal("200000.00"))
    )
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 9, 10), stawka="23", brutto=Decimal("61500.00"))
    )

    dane = zwolnienie_vat._rok(_cfg(tmp_path), conn, ROK)

    assert dane.suma == Decimal("250000.00")
    assert dane.przekroczenie is not None
    assert dane.przekroczenie.data == date(2026, 9, 10)
    assert zwolnienie_vat.sprzedaz_okresow(conn, ("2026-09",)) == Decimal("250000.00")


def test_storno_raportu_kasy_nie_zostawia_sprzedazy_w_limicie(conn, tmp_path: Path):
    """Ręcznie: raport RO zw 200 000,00 zł z 5.09.2026 zostaje stornowany tego samego dnia, więc para (raport + storno)
    daje 0 zł. Raport RO 23 % 61 500,00 zł brutto z 10.09.2026 to 50 000,00 zł netto. Suma roku 50 000,00 zł, bez
    przekroczenia. Gdyby storno odejmowało się bez oryginału, suma wyszłaby ujemna; gdyby oryginał liczył się bez storna,
    przekroczenie padłoby 10.09.2026."""
    _profil_zwolniony(conn)
    _id, dowod = raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 9, 5), stawka="zw", brutto=Decimal("200000.00"))
    )
    raport_kasy.storno(conn, dowod, date(2026, 9, 5))
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 9, 10), stawka="23", brutto=Decimal("61500.00"))
    )

    dane = zwolnienie_vat._rok(_cfg(tmp_path), conn, ROK)

    assert dane.suma == Decimal("50000.00")
    assert dane.przekroczenie is None


def test_faktura_do_paragonu_nie_liczy_sie_drugi_raz_obok_raportu_kasy(conn, tmp_path: Path):
    """Ręcznie: faktura do paragonu (FP) zw 100 000,00 zł z 3.09.2026 to sprzedaż już ujęta w raporcie kasy RO
    150 000,00 zł zw z 5.09.2026 (art. 109 ust. 3d ustawy o VAT). Suma roku to 150 000,00 zł, a 100 000,00 zł FP
    jest pokazane osobno jako `fp_poza_suma`, bo program nie wie, który raport obejmuje który paragon.
    Stary kod liczył FP (100 000 zł) i nie liczył raportu: suma 100 000 zł, a pola `fp_poza_suma` nie było."""
    _profil_zwolniony(conn)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/7", data="2026-09-03", pozycje=(("zw", "100000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113', faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,)
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 9, 5), stawka="zw", brutto=Decimal("150000.00"))
    )

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("150000.00")
    assert licznik.fp_poza_suma == Decimal("100000.00")


def test_wpis_kpir_z_numerem_raportu_kasy_nie_liczy_sie_drugi_raz(conn, tmp_path: Path):
    """Ręcznie: raport RO zw 150 000,00 zł z 10.06.2026 (numer RO/2026/0001) i ten sam przychód zaksięgowany w KPiR
    z numerem dowodu RO/2026/0001. Sprzedaż jest jedna, więc suma roku to 150 000,00 zł, a przychód bez faktury 0 zł.
    Program nie zna przychodu bez faktury z raportu kasy, bo raport już wchodzi do sumy."""
    _profil_zwolniony(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _id, dowod = raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 6, 10), stawka="zw", brutto=Decimal("150000.00"))
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK,
        miesiac="2026-06",
        data_zdarzenia=date(2026, 6, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta=NIP_TESTOWY,
        nazwa_kontrahenta="Kasa",
        opis="Raport kasy",
        kwota_netto=Decimal("150000.00"),
        nip_pracodawcow=[],
        nr_dowodu=dowod,
    )

    dane = zwolnienie_vat._rok(_cfg(tmp_path), conn, ROK)

    assert dane.suma == Decimal("150000.00")
    assert dane.bez_faktury == Decimal("0")


def test_faktura_do_paragonu_bez_raportu_liczy_sie_do_sumy(conn, tmp_path: Path):
    """Ręcznie: faktura do paragonu zw 100 000,00 zł z 3.09.2026, a w tym miesiącu nie ma raportu RO. Sprzedaż nie jest
    ujęta w raporcie kasy, więc wchodzi do sumy: 100 000,00 zł, a `fp_poza_suma` to 0. Stary kod wyłączał FP zawsze,
    więc suma wychodziła 0 zł."""
    _profil_zwolniony(conn)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/7", data="2026-09-03", pozycje=(("zw", "100000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113', faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,)
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("100000.00")
    assert licznik.fp_poza_suma == Decimal("0")


def test_faktura_do_paragonu_nie_wychodzi_z_sumy_przez_raport_z_innego_miesiaca(conn, tmp_path: Path):
    """Ręcznie: FP zw 50 000,00 zł z 3.09.2026 i raport RO zw 150 000,00 zł z 5.10.2026. We wrześniu nie ma raportu,
    więc FP wchodzi do sumy: 50 000 + 150 000 = 200 000,00 zł, a `fp_poza_suma` to 0. Raport z października nie obejmuje
    paragonu z września. Stary kod wyłączał FP i sumował 150 000 zł."""
    _profil_zwolniony(conn)
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/7", data="2026-09-03", pozycje=(("zw", "50000.00", "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113', faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,)
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 10, 5), stawka="zw", brutto=Decimal("150000.00"))
    )

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("200000.00")
    assert licznik.fp_poza_suma == Decimal("0")


def test_raport_z_bledem_i_jego_storno_nie_przekraczaja_limitu(conn, tmp_path: Path):
    """Ręcznie: faktury zw 100 000,00 zł (10.03). Raport RO zw 200 000,00 zł z 10.06 wpisany omyłkowo, jego storno
    i poprawny raport zw 20 000,00 zł z 10.06. Suma: 100 000 + (200 000 − 200 000) + 20 000 = 120 000,00 zł z limitu
    240 000,00 zł, bez utraty. Stary kod liczył raport i storno narastająco: 300 000 zł przekracza limit, więc
    fałszywa utrata."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="100000.00")
    _, bledny = raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 6, 10), stawka="zw", brutto=Decimal("200000.00"))
    )
    raport_kasy.storno(conn, bledny, date(2026, 6, 10))
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 6, 10), stawka="zw", brutto=Decimal("20000.00"))
    )

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("120000.00")
    assert licznik.utrata is None


def test_korekta_ryczaltu_laczy_sie_z_wpisem_pierwotnym(conn, tmp_path: Path):
    """Ręcznie: faktury zw 150 000,00 zł (10.03). Wpis ewidencji ryczałtu bez faktury 100 000,00 zł (15.06, PAR/2026/8)
    i jego korekta −90 000,00 zł z tym samym dowodem. Netto wpisu to 10 000,00 zł, suma 150 000 + 10 000 = 160 000,00 zł,
    bez utraty (limit 240 000,00 zł). Stary kod odrzucał korektę, więc wpis liczył się w pełnej kwocie: 250 000 zł i utrata."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="150000.00")
    wpis = conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent) "
        "VALUES ('2026-06-15', '2026-06-15', 'PAR/2026/8', '100000.00', '2', '17')"
    )
    conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, korygowany_id) "
        "VALUES ('2026-06-20', '2026-06-15', 'PAR/2026/8', '-90000.00', '2', '17', ?)",
        (wpis.lastrowid,),
    )
    conn.commit()

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("160000.00")
    assert licznik.utrata is None
    assert licznik.w_tym_bez_faktury == Decimal("10000.00")


def test_korekta_ujemna_wpisu_kpir_laczy_sie_z_wpisem_pierwotnym(conn, tmp_path: Path):
    """Ręcznie: faktury zw 150 000,00 zł (10.03). Przychód KPiR bez faktury 100 000,00 zł (15.06, PAR/2026/9) i jego
    korekta −90 000,00 zł z tym samym numerem dowodu. Netto to 10 000,00 zł, suma 160 000,00 zł, bez utraty.
    Stary kod liczył wpis dodatni i pomijał korektę: 250 000 zł, utrata."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="150000.00")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    for kwota in (Decimal("100000.00"), Decimal("-90000.00")):
        kpir_model.zaksieguj_przychod(
            conn,
            rok=ROK,
            miesiac="2026-06",
            data_zdarzenia=date(2026, 6, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta=NIP_TESTOWY,
            nazwa_kontrahenta="Klient bez faktury",
            opis="Sprzedaż bez faktury",
            kwota_netto=kwota,
            nip_pracodawcow=[],
            nr_dowodu="PAR/2026/9",
        )

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("160000.00")
    assert licznik.utrata is None
    assert licznik.w_tym_bez_faktury == Decimal("10000.00")


def test_zbycie_auta_z_wpisu_kpir_bez_faktury_nie_liczy_sie_do_limitu(conn, tmp_path: Path):
    """Ręcznie: faktury zw 150 000,00 zł (10.03). Auto sprzedane bez faktury za 30 000,00 zł: wpis KPiR bez faktury
    (PAR/2026/5, 20.09) zbyty na składniku. Zbycie nie jest obrotem (art. 113 ust. 2 pkt 3), więc suma to 150 000,00 zł.
    Stary kod liczył wpis i dawał 180 000 zł."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="150000.00")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))
    wpis = kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK,
        miesiac="2026-09",
        data_zdarzenia=date(2026, 9, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta=NIP_TESTOWY,
        nazwa_kontrahenta="Kupiec auta",
        opis="Sprzedaż auta bez faktury",
        kwota_netto=Decimal("30000.00"),
        nip_pracodawcow=[],
        nr_dowodu="PAR/2026/5",
    )
    srodek = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Samochód",
        kst="741",
        data_przyjecia=date(2026, 3, 10),
        wartosc_poczatkowa=Decimal("30000.00"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    # Zbycie odmawia, dopóki odpisy za otwarte miesiące do miesiąca zbycia włącznie nie są w KPiR.
    for pozycja in srodki_trwale.plan_odpisow(conn, srodek):
        if pozycja.miesiac <= "2026-09" and not pozycja.zaksiegowany:
            srodki_trwale.zaksieguj_odpis(conn, srodek, pozycja.miesiac)
    srodki_trwale.zbadz_skladnik(
        conn,
        srodek,
        data_zbycia=date(2026, 9, 20),
        przyczyna="S",
        dokument="PAR/2026/5",
        przychod_z_kpir_wpisu_id=wpis,
    )

    licznik = zwolnienie_vat.licznik(_cfg(tmp_path), conn, rok=ROK, dzisiaj=DZISIAJ)

    assert licznik.uzycie == Decimal("150000.00")


def test_ostatni_miesiac_liczy_wpisy_bez_faktury(conn):
    """Ręcznie: wpis ewidencji ryczałtu bez faktury 30 000,00 zł z 15.09.2026 (PAR/2026/3). To jedyny wiersz roku,
    więc ostatni miesiąc to 9. Stary kod patrzył tylko na rejestr sprzedaży i raporty i zwracał 0."""
    conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent) "
        "VALUES ('2026-09-15', '2026-09-15', 'PAR/2026/3', '30000.00', '2', '17')"
    )
    conn.commit()

    assert zwolnienie_vat.ostatni_miesiac_sprzedazy(conn, ROK) == 9


def test_wpisy_bez_faktury_maja_rozne_id(conn):
    """Ręcznie: dwa wpisy ewidencji ryczałtu bez faktury, 10.01 (10 000,00 zł) i 20.06 (30 000,00 zł). Każdy ma własne
    id, a oba są przed fakturami tego dnia. Stary kod dawał im id 0, a pętla o niepewnej sprzedaży kończyła się na
    pierwszym z nich, więc pomijała zbycie składnika."""
    conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent) "
        "VALUES ('2026-01-10', '2026-01-10', 'PAR/2026/1', '10000.00', '2', '17'), "
        "('2026-06-20', '2026-06-20', 'PAR/2026/2', '30000.00', '2', '17')"
    )
    conn.commit()

    wiersze = zwolnienie_vat._wiersze_bez_faktury(conn, ROK)

    assert len(wiersze) == 2
    assert wiersze[0].id != wiersze[1].id


def test_raport_zw_po_utracie_jest_odmowany_i_trafia_do_listy(conn, tmp_path: Path):
    """Ręcznie: profil zwolniony od 1.01.2026. Faktury zw 239 000,00 zł (1.09). Raport zw 5 000,00 zł z 10.10 daje
    244 000,00 zł, więc zwolnienie traci moc od 10.10. Raport zw 3 000,00 zł z 11.10 jest po utracie: odmowa z datą
    10.10, a raport z 10.10 trafia do listy `zw_po_utracie` z kwotą 5 000,00 zł."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-09-01", netto="239000.00")
    _, dowod = raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 10, 10), stawka="zw", brutto=Decimal("5000.00"))
    )
    cfg = _cfg(tmp_path)

    odmowa = zwolnienie_vat.odmowa_zw_raportu(cfg, conn, date(2026, 10, 11), Decimal("3000.00"))
    listy = zwolnienie_vat.zw_po_utracie(cfg, conn, ROK)

    assert odmowa is not None and "2026-10-10" in odmowa
    assert [(z.numer, z.netto) for z in listy] == [(dowod, Decimal("5000.00"))]


def test_pozycja_zw_po_utracie_dla_raportu_kasy_mowi_o_stornie_i_nowym_raporcie(conn, tmp_path: Path):
    """Ręcznie: faktury zw 239 000,00 zł (1.09.2026) i raport zw 5 000,00 zł z 10.10.2026 po utracie. Pozycja skrzynki
    ma tytuł o raporcie kasy (nie o fakturze), a naprawa każe storno raportu (`rejestr-vat raport-kasy-storno`) i nowy
    raport ze stawką VAT (`rejestr-vat raport-kasy`), bo to nie korekta faktury. Tekst o korekcie faktury z VAT zostaje
    tylko przy fakturze, której pozycja obejmuje faktury."""
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "239000.00", numer="FV/2026/1", data="2026-09-01")
    raport_kasy.zapisz(conn, raport_kasy.przygotuj(data_raportu=date(2026, 10, 10), stawka="zw", brutto=Decimal("5000.00")))

    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=date(2026, 10, 12))
    pozycje = [p for p in wynik.pozycje if p.identyfikator == f"vat-zw-po-utracie:{ROK}"]

    assert len(pozycje) == 1
    assert pozycje[0].tytul == f"1 raportów kasy zw po utracie zwolnienia z VAT w {ROK} r."
    assert "rejestr-vat raport-kasy-storno" in pozycje[0].naprawa
    assert "rejestr-vat raport-kasy" in pozycje[0].naprawa
    assert "korekty faktury" not in pozycje[0].naprawa


def test_pozycja_zw_po_utracie_dla_faktury_dalej_mowi_o_korekcie_z_vat(conn, tmp_path: Path):
    """Ręcznie: faktury zw 239 000,00 zł (1.09.2026) i faktura zw 5 000,00 zł z 10.10.2026 po utracie. Tytuł mówi o fakturach,
    a naprawa o korekcie z VAT poza programem (art. 106j ust. 1 pkt 1), bez raportu kasy."""
    _profil_zwolniony(conn)
    _sprzedaz(conn, "zw", "239000.00", numer="FV/2026/1", data="2026-09-01")
    _sprzedaz(conn, "zw", "5000.00", numer="FV/2026/2", data="2026-10-10")

    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=date(2026, 10, 12))
    pozycje = [p for p in wynik.pozycje if p.identyfikator == f"vat-zw-po-utracie:{ROK}"]

    assert len(pozycje) == 1
    assert pozycje[0].tytul == f"1 faktur zw po utracie zwolnienia z VAT w {ROK} r."
    assert "106j ust. 1 pkt 1" in pozycje[0].naprawa
    assert "raport-kasy" not in pozycje[0].naprawa


def test_zdanie_bez_faktury_wymienia_ryczalt(conn):
    """Ręcznie: 5 000,00 zł przychodu bez faktury, bez FP poza sumą. Zdanie mówi o KPiR albo o ewidencji ryczałtu,
    bo ryczałtowiec KPiR nie prowadzi. Stary tekst mówił tylko o KPiR."""
    licznik = zwolnienie_vat.LicznikZwolnienia(
        rok=ROK, limit=Decimal("240000.00"), uzycie=Decimal("100000.00"), w_tym_bez_faktury=Decimal("5000.00")
    )

    assert "w KPiR albo w ewidencji ryczałtu bez faktury" in licznik.zdanie_bez_faktury()


def test_podatki_profil_licznik_stoi_poza_brama_kpir():
    """Ręcznie: spółka zwolniona z VAT pyta o `podatki profil licznik`. Limit art. 113 dotyczy też spółek, więc
    polecenie nie może być odrzucane bramą KPiR. Stary kod przepuszczał z grupy `profil` tylko `status`."""
    import argparse

    from eliczydlo.__main__ import _podatki_poza_brama

    args = argparse.Namespace(podatki_polecenie="profil", profil_polecenie="licznik")

    assert _podatki_poza_brama(args) is True


def _fp_zw_w_miesiacu_z_raportem(conn, *, netto_fp: str, netto_raportu: str) -> None:
    """Faktura do paragonu zw z 3.09.2026 i raport RO zw z 5.09.2026 w tym samym miesiącu: FP jest poza sumą (art. 109
    ust. 3d ustawy o VAT), a raport kasy ją obejmuje."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/8", data="2026-09-03", pozycje=(("zw", netto_fp, "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET tryb_vat = 'zwolniony_113', faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,)
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    raport_kasy.zapisz(
        conn, raport_kasy.przygotuj(data_raportu=date(2026, 9, 5), stawka="zw", brutto=Decimal(netto_raportu))
    )


def test_fp_poza_suma_przesuwa_cisze_ponad_prog_ostrzezenia_i_daje_pozycje(conn, tmp_path: Path):
    """Ręcznie: faktury zw 150 000,00 zł (10.03) i raport RO zw 1 000,00 zł (5.09). Faktura do paragonu zw 50 000,00 zł
    (3.09) jest w tym samym miesiącu co raport, więc poza sumą. Suma 151 000,00 zł to 62,9 % limitu 240 000,00 zł, czyli
    cisza. Z fakturą do paragonu 201 000,00 zł, czyli 83,8 %, suma przekracza próg ostrzeżenia 80 % (192 000,00 zł),
    więc skrzynka ma pozycję z tą fakturą. Stary kod nie miał pozycji przy ciszy."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="150000.00")
    _fp_zw_w_miesiacu_z_raportem(conn, netto_fp="50000.00", netto_raportu="1000.00")

    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)

    pozycje = [p for p in wynik.pozycje if p.identyfikator == "vat-limit-fp-poza-suma:2026"]
    assert len(pozycje) == 1
    assert f"Faktury do paragonu na {formatuj_kwote(Decimal('50000.00'))} zł" in pozycje[0].zdanie
    assert f"{formatuj_kwote(Decimal('201000.00'))} zł" in pozycje[0].zdanie
    poziom = f"{formatuj_kwote(Decimal('151000.00'))} zł z {formatuj_kwote(Decimal('240000.00'))} zł, czyli poniżej progu ostrzeżenia 80%."
    ponad = f"ponad próg ostrzeżenia 80% ({formatuj_kwote(Decimal('192000.00'))} zł)."
    assert poziom in pozycje[0].zdanie
    assert ponad in pozycje[0].zdanie


def test_fp_poza_suma_pod_progiem_nie_daje_pozycji(conn, tmp_path: Path):
    """Ręcznie: faktury zw 150 000,00 zł (10.03) i raport RO zw 1 000,00 zł (5.09). Faktura do paragonu zw 10 000,00 zł
    (3.09) poza sumą. Suma 151 000,00 zł to 62,9 % limitu, a z fakturą do paragonu 161 000,00 zł to 67,1 %. Obie kwoty
    są pod progiem 80 %, więc skrzynka nie pokazuje pozycji limitu z tą fakturą."""
    _profil_zwolniony(conn)
    _zw_113(conn, numer="FV/2026/1", data="2026-03-10", netto="150000.00")
    _fp_zw_w_miesiacu_z_raportem(conn, netto_fp="10000.00", netto_raportu="1000.00")

    wynik = uslugi_skrzynka.skrzynka_pracy(_cfg(tmp_path), conn, dzisiaj=DZISIAJ)

    assert not [p for p in wynik.pozycje if p.identyfikator == "vat-limit-fp-poza-suma:2026"]

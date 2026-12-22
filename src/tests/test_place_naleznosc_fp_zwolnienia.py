"""Ryczałt 12 % z należności umowy (art. 30 ust. 1 pkt 5a ustawy o PIT) i zwolnienia z FP i FGŚP
(art. 263 ustawy o rynku pracy, art. 262 ust. 1 i 2, art. 9a, 9b ust. 1, 9c ustawy o ochronie roszczeń
pracowniczych).

Rachunki ręczne (rok 2026, stawki z rejestru: FP 1,0 % + FS 1,45 %, FGŚP 0,10 %, minimalne wynagrodzenie
4806 zł, próg ryczałtu 200 zł):
- umowa o pracę, brutto 6000 zł, zwolnienie nieaktywne w listopadzie 2026: FP+FS 6000 × 2,45 % = 147,00 zł,
  FGŚP 6000 × 0,10 % = 6,00 zł; aktywne: obie składki zero.
- zwolnienie po powrocie z urlopu 15.10.2023: pierwszy miesiąc 1.11.2023, 36 miesięcy kończy się przed
  1.11.2026, więc listopad 2026 nie jest zwolniony.

Dane fikcyjne, PESEL z poprawną sumą kontrolną.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.place import kartoteka, obliczenia
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_ZLECENIE = "85010100029"  # 1985-01-01, z poprawną sumą kontrolną
MIESIAC = date(2026, 11, 1)
STAWKI = obliczenia.Stawki.z_rejestru(MIESIAC)
ZAKRES_ETAT = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
PROG = Decimal("200.00")


def _wylicz(**zmiany):
    argumenty = {
        "brutto": Decimal("6000.00"),
        "zakres": ZAKRES_ETAT,
        "kup": "podstawowe",
        "pit2": True,
        "stopa_wypadkowa": Decimal("0.0167"),
        "plec": "mezczyzna",
        "urodzenie": date(1990, 1, 1),
        "pierwszy_dzien": MIESIAC,
        "stawki": STAWKI,
        "wynagrodzenie_chorobowe": Decimal("0"),
        "zasilek_platnika": Decimal("0"),
        "ppk_uczestniczy": False,
        "ppk_przychod": Decimal("0"),
    }
    argumenty.update(zmiany)
    return obliczenia.wylicz(**argumenty)


def test_ryczalt_bierze_prog_z_naleznosci_umowy_a_nie_z_pozycji():
    # Umowa 1200 zł płacona w ratach po 150 zł: każda rata to skala, bo należność przekracza 200 zł.
    assert not obliczenia.czy_ryczalt_zlecenia(
        "umowa_zlecenia", Decimal("150"), Decimal("1200"), PROG, pracownik_platnika=False
    )
    # Umowa 150 zł, wypłacona w całości: ryczałt 12 %.
    assert obliczenia.czy_ryczalt_zlecenia(
        "umowa_zlecenia", Decimal("150"), Decimal("150"), PROG, pracownik_platnika=False
    )
    # Powołanie (art. 13 pkt 7) wchodzi do ryczałtu tak samo jak zlecenie i dzieło.
    assert obliczenia.czy_ryczalt_zlecenia("powolanie", Decimal("150"), Decimal("150"), PROG, pracownik_platnika=False)
    assert obliczenia.czy_ryczalt_zlecenia("umowa_o_dzielo", Decimal("154.20"), Decimal("154.20"), PROG, pracownik_platnika=False)


def test_ryczalt_nie_dotyczy_pracownika_zera_ani_braku_naleznosci():
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("150"), Decimal("150"), PROG, pracownik_platnika=True)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("0"), Decimal("150"), PROG, pracownik_platnika=False)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_zlecenia", Decimal("150"), None, PROG, pracownik_platnika=False)
    assert not obliczenia.czy_ryczalt_zlecenia("umowa_o_prace", Decimal("150"), Decimal("150"), PROG, pracownik_platnika=False)


def test_zwolnienie_powrot_z_urlopu_trwa_36_miesiecy_od_nastepnego_miesiaca():
    # Powrót 15.10.2023: okres od 1.11.2023 do 31.10.2026.
    assert obliczenia.zwolnienie_fp_w_miesiacu(
        "powrot_z_urlopu", date(2023, 10, 15), date(1990, 1, 1), date(2026, 10, 1)
    )
    assert not obliczenia.zwolnienie_fp_w_miesiacu(
        "powrot_z_urlopu", date(2023, 10, 15), date(1990, 1, 1), date(2026, 11, 1)
    )


def test_zwolnienie_bezrobotny_50_trwa_12_miesiecy_i_wymaga_wieku():
    # Zawarcie umowy 31.12.2026 w wieku 56 lat: zwolnienie od 1.01.2027 przez 12 miesięcy.
    assert obliczenia.zwolnienie_fp_w_miesiacu("bezrobotny_50", date(2026, 12, 31), date(1970, 1, 1), date(2027, 12, 1))
    assert not obliczenia.zwolnienie_fp_w_miesiacu(
        "bezrobotny_50", date(2026, 12, 31), date(1970, 1, 1), date(2028, 1, 1)
    )
    with pytest.raises(ValueError, match="50 lat"):
        obliczenia.zwolnienie_fp_w_miesiacu("bezrobotny_50", date(2026, 12, 31), date(1990, 1, 1), date(2027, 1, 1))


def test_zwolnienie_bez_rodzaju_albo_z_nieznanym_rodzajem_nie_jest_ciche():
    with pytest.raises(ValueError, match="Nieznane zwolnienie"):
        _wylicz(zwolnienie_fp="bezrobotny_70", zwolnienie_fp_data=date(2026, 10, 1))
    with pytest.raises(ValueError, match="daty"):
        _wylicz(zwolnienie_fp="powrot_z_urlopu")


def test_zwolnienie_w_miesiacu_zeruje_fp_i_fgsp():
    # Listopad 2026 w okresie 36 miesięcy po powrocie z 10.09.2026: obie składki zero.
    w = _wylicz(zwolnienie_fp="powrot_z_urlopu", zwolnienie_fp_data=date(2026, 9, 10))
    assert w.fp_fs == Decimal("0")
    assert w.fgsp == Decimal("0")


def test_po_zakonczeniu_okresu_skladki_wracaja_same():
    # Ten sam zapis z 15.10.2023 kończy okres przed listopadem 2026: FP+FS 147,00 zł, FGŚP 6,00 zł.
    w = _wylicz(zwolnienie_fp="powrot_z_urlopu", zwolnienie_fp_data=date(2023, 10, 15))
    assert w.fp_fs == Decimal("147.00")
    assert w.fgsp == Decimal("6.00")


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa JDG", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )
    conn = db.polacz(tmp_path / "jdg.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    yield cfg, conn
    conn.close()


def _zlecenie(cfg, conn, kwota: str | None) -> int:
    umowa = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy("umowa"),
        imie="Ewa",
        nazwisko="Testowa",
        pesel=PESEL_ZLECENIE,
        rodzaj="umowa_zlecenia",
        obowiazuje_od_tekst="2027-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="041100",
        kup="procent20",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        kwota_naleznosci=kwota,
    )
    return umowa


def test_pozycja_w_progu_bez_naleznosci_umowy_odmawia(jdg):
    cfg, conn = jdg
    umowa = _zlecenie(cfg, conn, kwota=None)
    osoba = int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa,)).fetchone()[0])
    with pytest.raises(NieprawidloweDaneError) as blad:
        kartoteka.pozycja_idzie_ryczaltem(
            conn, ubezpieczony_id=osoba, rodzaj="umowa_zlecenia", miesiac_naleznosci="2027-03", przychod=Decimal("150")
        )
    assert blad.value.kod == "place.naleznosc"
    # Pozycja powyżej progu nie wymaga kwoty: należność musi być większa niż wypłata.
    assert not kartoteka.pozycja_idzie_ryczaltem(
        conn, ubezpieczony_id=osoba, rodzaj="umowa_zlecenia", miesiac_naleznosci="2027-03", przychod=Decimal("1000")
    )


def test_naleznosc_z_umowy_decyduje_o_ryczalcie_w_listach(jdg):
    cfg, conn = jdg
    umowa = _zlecenie(cfg, conn, kwota="1200,00")
    osoba = int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa,)).fetchone()[0])
    # Rata 150 zł z umowy 1200 zł: skala, mimo że wypłata mieści się w progu.
    assert not kartoteka.pozycja_idzie_ryczaltem(
        conn, ubezpieczony_id=osoba, rodzaj="umowa_zlecenia", miesiac_naleznosci="2027-03", przychod=Decimal("150")
    )
    assert kartoteka.pobierz_umowe(conn, umowa).kwota_naleznosci == Decimal("1200.00")

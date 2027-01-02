"""Zmniejszenia przychodu w okresach rozliczeniowych ryczałtu, przykłady A15 do A39 bez stawek.

Oczekiwane kwoty są przepisane z przykładów kroku N02-1-27. Wpisy są po zmniejszeniach od stycznia do końca okresu,
więc grudzień zwraca też wpis z listopada, a „brak części” z przykładu znaczy brak wpisu z tego miesiąca.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ryczalt import usluga_zmniejszenia
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu
from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.moduly.ryczalt.dane_zmniejszenia import PoZmniejszeniach
from eliczydlo.moduly.ryczalt.usluga_zmniejszenia import wpisy_po_zmniejszeniach
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)

DZIALALNOSC = ZrodloPrzychodu.DZIALALNOSC


def _firma(cechy: Cechy) -> Firma:
    return Firma(
        id="firma-ryczaltu",
        nazwa="Firma ryczałtowa",
        okresy=(OkresCech(okno=Okno(date(2025, 1, 1), None), cechy=cechy),),
    )


@pytest.fixture
def kontekst(tmp_path: Path) -> Kontekst:
    conn = baza_testowa(tmp_path / "ewidencja.sqlite")
    return replace(kontekst_testowy(conn), firma=_firma(JDG_RYCZALT), przepisy=PRZEPISY)


def _ustaw_sposob(monkeypatch: pytest.MonkeyPatch, sposob: SposobWplat | None) -> None:
    monkeypatch.setattr(usluga_zmniejszenia, "sposob_wplat", lambda k, rok, wspolnik_id: sposob)


def _wpis(
    k: Kontekst,
    data: str,
    rodzaj: str,
    punkt: str,
    kwota: str,
    *,
    zrodlo: str = "dzialalnosc",
    dotyczy_id: int | None = None,
    punkt_reszty: str | None = None,
    stawka: str | None = None,
    koryguje_id: int | None = None,
    rodzaj_zapisu: str = "pierwotny",
) -> int:
    korekta = rodzaj_zapisu != "pierwotny"
    kursor = k.conn.execute(
        "INSERT INTO ryczalt_przychod (data_wpisu, data_uzyskania, numer_dowodu, rodzaj_wpisu, zrodlo, punkt, "
        "kwota_gr, podmiot_powiazany, dotyczy_id, punkt_reszty, stawka_przeniesiona, rodzaj_zapisu, koryguje_id, "
        "powod_korekty, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?)",
        (
            data,
            data,
            f"DOK/{data}/{rodzaj}/{punkt}/{kwota}",
            rodzaj,
            zrodlo,
            punkt,
            int(Decimal(kwota) * 100),
            dotyczy_id,
            punkt_reszty,
            stawka,
            rodzaj_zapisu,
            koryguje_id,
            "Korekta testowa." if korekta else None,
            "2027-01-01T00:00:00",
        ),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _wynik(k: Kontekst, okres: Okres) -> PoZmniejszeniach:
    return wpisy_po_zmniejszeniach(k, okres, None)


def _kwoty(wynik: PoZmniejszeniach) -> dict[int, Decimal]:
    return {w.wpis.id: w.przychod for w in wynik.wpisy}


def _reszty(wynik: PoZmniejszeniach) -> tuple[tuple[Punkt, ZrodloPrzychodu, RodzajWpisu, Decimal], ...]:
    return tuple((r.punkt, r.zrodlo, r.rodzaj, r.kwota) for r in wynik.reszty)


def test_a15_miesiecznie_listopad_600_grudzien_rabat_300(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    listopad = _wpis(kontekst, "2026-11-10", "przychod", "5", "600")
    _wpis(kontekst, "2026-12-05", "zmniejszenie", "5", "-300")
    assert _kwoty(_wynik(kontekst, Okres.miesiac(2026, 11))) == {listopad: Decimal("600")}
    # Grudzień nie ma własnego wpisu, a rabat nie ma w nim przychodu, więc zostaje cała kwota.
    grudzien = _wynik(kontekst, Okres.miesiac(2026, 12))
    assert _kwoty(grudzien) == {listopad: Decimal("600")}
    assert _reszty(grudzien) == ((Punkt.P5, DZIALALNOSC, RodzajWpisu.ZMNIEJSZENIE, Decimal("300")),)
    rok = _wynik(kontekst, Okres.rok(2026))
    assert _kwoty(rok) == {listopad: Decimal("600")}
    assert _reszty(rok) == ((Punkt.P5, DZIALALNOSC, RodzajWpisu.ZMNIEJSZENIE, Decimal("300")),)


def test_a16_kwartalnie_czwarty_kwartal_rabat_z_grudnia_obniza_listopad(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.KWARTALNE)
    listopad = _wpis(kontekst, "2026-11-10", "przychod", "5", "600")
    _wpis(kontekst, "2026-12-05", "zmniejszenie", "5", "-300")
    wynik = _wynik(kontekst, Okres.kwartal(2026, 4))
    assert _kwoty(wynik) == {listopad: Decimal("300")}
    assert _reszty(wynik) == ()


def test_a17_bez_sposobu_wplat_reszta_z_grudnia_odmawia(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, None)
    _wpis(kontekst, "2026-11-10", "przychod", "5", "600")
    _wpis(kontekst, "2026-12-05", "zmniejszenie", "5", "-300")
    with pytest.raises(Odmowa) as blad:
        _wynik(kontekst, Okres.rok(2026))
    assert blad.value.kod == "ryczalt.brak_sposobu_wplat"
    assert blad.value.pole == "sposob"


def test_a18_styczen_nastepnego_roku_dostaje_reszte_z_grudnia(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    _wpis(kontekst, "2026-11-10", "przychod", "5", "600")
    _wpis(kontekst, "2026-12-05", "zmniejszenie", "5", "-300")
    styczen = _wpis(kontekst, "2027-01-10", "przychod", "5", "500")
    assert _kwoty(_wynik(kontekst, Okres.miesiac(2027, 1))) == {styczen: Decimal("200")}


def test_a19_zmniejszenie_wieksze_niz_punkt_bez_punktu_reszty_odmawia(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    _wpis(kontekst, "2027-03-03", "przychod", "5", "200")
    _wpis(kontekst, "2027-03-04", "przychod", "7", "800")
    _wpis(kontekst, "2027-03-20", "zmniejszenie", "5", "-300")
    with pytest.raises(Odmowa) as blad:
        _wynik(kontekst, Okres.miesiac(2027, 3))
    assert blad.value.kod == "ryczalt.zmniejszenie_inna_stawka"


def test_a19_reszta_odejmowana_od_wskazanego_punktu_7(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    _wpis(kontekst, "2027-03-03", "przychod", "5", "200")
    p7 = _wpis(kontekst, "2027-03-04", "przychod", "7", "800")
    _wpis(kontekst, "2027-03-20", "zmniejszenie", "5", "-300", punkt_reszty="7")
    wynik = _wynik(kontekst, Okres.miesiac(2027, 3))
    assert _kwoty(wynik) == {p7: Decimal("700")}
    assert _reszty(wynik) == ()


def test_a21_rabat_do_towarow_w_tym_samym_miesiacu_nie_rusza_zbycia(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    towary = _wpis(kontekst, "2027-03-03", "przychod", "7", "1000")
    zbycie = _wpis(kontekst, "2027-03-04", "zbycie", "7", "40000")
    _wpis(kontekst, "2027-03-20", "zmniejszenie", "7", "-100", dotyczy_id=towary)
    wynik = _wynik(kontekst, Okres.miesiac(2027, 3))
    assert _kwoty(wynik) == {towary: Decimal("900"), zbycie: Decimal("40000")}
    assert sum(_kwoty(wynik).values(), Decimal(0)) == Decimal("40900")


def test_a22_ujemna_roznica_w_tym_samym_miesiacu_obniza_przychod(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    przychod = _wpis(kontekst, "2027-03-03", "przychod", "5", "1000")
    _wpis(kontekst, "2027-03-20", "roznica_kursowa", "5", "-50")
    assert _kwoty(_wynik(kontekst, Okres.miesiac(2027, 3))) == {przychod: Decimal("950")}


def test_a23_roznica_bez_przychodu_roku_przepada_z_uwaga(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    _wpis(kontekst, "2026-12-15", "roznica_kursowa", "5", "-50")
    wynik = _wynik(kontekst, Okres.rok(2026))
    assert _kwoty(wynik) == {}
    assert _reszty(wynik) == ()
    assert wynik.uwagi == ("Ujemna różnica kursowa 50,00 zł jest większa niż przychód roku.",)


def test_a23_roznica_nie_przechodzi_na_nastepny_rok(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    _wpis(kontekst, "2026-12-15", "roznica_kursowa", "5", "-50")
    styczen = _wpis(kontekst, "2027-01-10", "przychod", "5", "1000")
    assert _kwoty(_wynik(kontekst, Okres.miesiac(2027, 1))) == {styczen: Decimal("1000")}


def test_a32_roznica_z_grudnia_obniza_listopad_dopiero_w_roku(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    listopad = _wpis(kontekst, "2026-11-10", "przychod", "5", "10000")
    _wpis(kontekst, "2026-12-15", "roznica_kursowa", "5", "-500")
    assert _kwoty(_wynik(kontekst, Okres.miesiac(2026, 11))) == {listopad: Decimal("10000")}
    grudzien = _wynik(kontekst, Okres.miesiac(2026, 12))
    # Grudzień nie obniża wpisu z listopada, bo to rozliczenie roczne, a różnica zostaje z uwagą.
    assert _kwoty(grudzien) == {listopad: Decimal("10000")}
    assert grudzien.uwagi == ("Ujemną różnicę kursową 500,00 zł uwzględni rozliczenie roczne.",)
    assert _kwoty(_wynik(kontekst, Okres.rok(2026))) == {listopad: Decimal("9500")}


def test_a37_dwa_rabaty_po_200_zmieszcza_sie_w_miesiacu_bez_sposobu(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, None)
    _wpis(kontekst, "2027-03-03", "przychod", "5", "400")
    _wpis(kontekst, "2027-03-10", "zmniejszenie", "5", "-200")
    _wpis(kontekst, "2027-03-20", "zmniejszenie", "5", "-200")
    wynik = _wynik(kontekst, Okres.miesiac(2027, 3))
    assert _kwoty(wynik) == {}
    assert _reszty(wynik) == ()


def test_a37_dwa_rabaty_po_300_bez_sposobu_odmawia(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, None)
    _wpis(kontekst, "2027-03-03", "przychod", "5", "400")
    _wpis(kontekst, "2027-03-10", "zmniejszenie", "5", "-300")
    _wpis(kontekst, "2027-03-20", "zmniejszenie", "5", "-300")
    with pytest.raises(Odmowa) as blad:
        _wynik(kontekst, Okres.miesiac(2027, 3))
    assert blad.value.kod == "ryczalt.brak_sposobu_wplat"


def test_a38_kwartalnie_roznica_z_grudnia_obniza_listopad_bez_reszty(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.KWARTALNE)
    listopad = _wpis(kontekst, "2026-11-10", "przychod", "5", "10000")
    _wpis(kontekst, "2026-12-15", "roznica_kursowa", "5", "-500")
    wynik = _wynik(kontekst, Okres.kwartal(2026, 4))
    assert _kwoty(wynik) == {listopad: Decimal("9500")}
    assert _reszty(wynik) == ()


def test_a39_roznica_z_listopada_przechodzi_na_grudzien(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    _wpis(kontekst, "2026-10-10", "przychod", "5", "10000")
    _wpis(kontekst, "2026-11-15", "roznica_kursowa", "5", "-500")
    grudzien = _wpis(kontekst, "2026-12-03", "przychod", "5", "1000")
    wynik = _wynik(kontekst, Okres.miesiac(2026, 12))
    assert _kwoty(wynik)[grudzien] == Decimal("500")
    assert _reszty(wynik) == ()


def test_a35_najem_przeniesiona_korekta_w_miesiacu_z_uwaga(kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    k = replace(kontekst, firma=_firma(JDG_KPIR_SKALA))
    najem = _wpis(k, "2027-03-03", "przychod", "4", "1000", zrodlo="najem_prywatny")
    _wpis(k, "2027-03-20", "zmniejszenie", "4", "-400", zrodlo="najem_prywatny", stawka="0.085")
    wynik = _wynik(k, Okres.miesiac(2027, 3))
    assert _kwoty(wynik) == {najem: Decimal("600")}
    assert wynik.uwagi == ("Zmniejszenie najmu przeniesiono ze starego programu.",)


def test_storno_z_wierszem_ktory_koryguje_znika_a_poprawka_zostaje(
    kontekst: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ustaw_sposob(monkeypatch, SposobWplat.MIESIECZNE)
    pierwotny = _wpis(kontekst, "2027-03-03", "przychod", "5", "1000")
    _wpis(kontekst, "2027-03-03", "przychod", "5", "-1000", koryguje_id=pierwotny, rodzaj_zapisu="storno")
    poprawka = _wpis(kontekst, "2027-03-03", "przychod", "5", "900", koryguje_id=pierwotny, rodzaj_zapisu="poprawka")
    assert _kwoty(_wynik(kontekst, Okres.miesiac(2027, 3))) == {poprawka: Decimal("900")}

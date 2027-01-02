"""Usługa rozliczeń w czasie na prawdziwej bazie: przykład 11.7 z progiem dnia dekretu oraz odmowy z tabeli.

Wartości oczekiwane są przepisane z tabeli przykładów i z kodów odmów, a nie z usługi. Dane są fikcyjne.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ksiegi import baza_dekret, usluga
from eliczydlo.moduly.ksiegi.dane_dekret import PozycjaDekretu, RodzajDowodu, StornujDekret, Strona, ZapiszDekret
from eliczydlo.moduly.ksiegi.dane_konto import WczytajPlanWzorcowy
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.moduly.ksiegi.dane_polityka import MetodaZapasow, UstalPolityke, WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_rozliczenie import RodzajRozliczenia, ZapiszRate, ZapiszRezerweKosztu
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
_ZEGAR = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)

# Koszt z 10.12.2026 rozkłada się na dwanaście miesięcy: od grudnia 2026 do listopada 2027.
OKRES_OD = Okres(date(2026, 12, 1), date(2026, 12, 31))
OKRES_DO = Okres(date(2027, 11, 1), date(2027, 11, 30))
STYCZEN_2027 = Okres(date(2027, 1, 1), date(2027, 1, 31))


def _firma(cechy: Cechy) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(date(2026, 1, 1), None), cechy=cechy),),
    )


def _ustal_polityke(k: Kontekst, od: date, prog: str) -> None:
    # Dane fikcyjne. Próg RMK to jedyne pole, które czytają te testy.
    usluga.ustal_polityke(
        k,
        UstalPolityke(
            od=od,
            uchwala_data=date(od.year - 1, 12, 15),
            uchwala_oznaczenie=f"Uchwała testowa {od.year}",
            zalacznik_sprawozdania=ZalacznikSprawozdania.ZAL_1,
            wariant_rzis=WariantRzis.POROWNAWCZY,
            odroczony_podatek=False,
            amortyzacja_podatkowa=False,
            prog_rmk=Decimal(prog),
            leasing_podatkowy=False,
            rachunek_przeplywow=False,
            bez_sprawozdania_z_dzialalnosci=False,
            konto_emerytalne=None,
            metoda_wyceny="Wycena według wartości godziwej",
            metoda_zapasow=MetodaZapasow.WARTOSCIOWA,
            rezygnacja_z_ostroznosci=False,
            eksploatacja_od=date(2026, 7, 14),
            ochrona_danych="Dane chronione zgodnie z zasadami testowymi",
        ),
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        kontekst = dataclasses.replace(
            kontekst_testowy(conn), firma=_firma(SPOLKA_ZOO), przepisy=PRZEPISY, zegar=Zegar(_ZEGAR)
        )
        usluga.wczytaj_plan_wzorcowy(kontekst, WczytajPlanWzorcowy())
        for rok in (2026, 2027):
            usluga.otworz_okres(
                kontekst,
                OtworzOkres(str(rok), date(rok, 1, 1), date(rok, 12, 31), RodzajOkresu.ZWYKLY, None, None),
            )
        # Próg 500 obowiązuje w 2026, a 1000 w 2027. Dekrety źródłowe są z 2026, więc liczy się próg 500.
        _ustal_polityke(kontekst, date(2026, 1, 1), "500.00")
        _ustal_polityke(kontekst, date(2027, 1, 1), "1000.00")
        yield kontekst
    finally:
        conn.close()


def _dekret(k: Kontekst, numer: str, pozycje: tuple[PozycjaDekretu, ...]) -> int:
    wynik = usluga.zapisz_dekret(
        k,
        ZapiszDekret(
            data_operacji=date(2026, 12, 10),
            data_ujecia=date(2026, 12, 10),
            rodzaj_dowodu=RodzajDowodu.ZEWNETRZNY_OBCY,
            numer_dowodu=numer,
            data_dowodu=None,
            opis="Koszt opłacony z góry",
            osoba_odpowiedzialna="Anna",
            pozycje=pozycje,
        ),
    )
    return wynik.id


def _koszt(k: Kontekst, kwota: str, numer: str = "FV 1") -> int:
    # Dekret źródłowy: Wn 640 na kwotę, Ma 210 na tę samą kwotę.
    return _dekret(
        k,
        numer,
        (
            PozycjaDekretu(konto="640", strona=Strona.WN, kwota=Decimal(kwota)),
            PozycjaDekretu(konto="210", strona=Strona.MA, kwota=Decimal(kwota)),
        ),
    )


def _rata(
    dekret_id: int,
    *,
    miesiac: Okres = STYCZEN_2027,
    okres_do: Okres = OKRES_DO,
    rodzaj: RodzajRozliczenia = RodzajRozliczenia.KOSZT_PRZYSZLY,
    konto: str = "402",
) -> ZapiszRate:
    return ZapiszRate(
        dekret_id=dekret_id,
        rodzaj=rodzaj,
        okres_od=OKRES_OD,
        okres_do=okres_do,
        miesiac=miesiac,
        konto_wynikowe=konto,
        osoba_odpowiedzialna="Anna",
    )


def _zapisy(k: Kontekst, dekret_id: int) -> set[tuple[str, Strona, int]]:
    return {(zapis.konto_numer, zapis.strona, zapis.kwota_gr) for zapis in baza_dekret.zapisy(k.conn, dekret_id)}


def _kod(wykonaj: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        wykonaj()
    return blad.value.kod


def test_11_7_rata_liczy_prog_z_dnia_dekretu_zrodlowego(k: Kontekst) -> None:
    # Koszt 600 z 10.12.2026 przy progu 500 tego dnia: rata za styczeń 2027 jako druga z dwunastu to 50,00.
    dekret = _koszt(k, "600.00")
    wynik = usluga.zapisz_rate(k, _rata(dekret))
    assert _zapisy(k, wynik.id) == {("402", Strona.WN, 5000), ("640", Strona.MA, 5000)}
    dekret_raty = baza_dekret.wczytaj(k.conn, wynik.id)
    assert dekret_raty is not None
    assert dekret_raty.data_ujecia == date(2027, 1, 31)
    assert dekret_raty.numer_dowodu == f"RMK/{dekret}/2027-01"


def test_kwota_ponizej_progu_odmawia_rozliczenia(k: Kontekst) -> None:
    # Próg 500 z dnia dekretu, a kwota 499,99 jest niższa, więc koszt ujmuje się jednorazowo.
    dekret = _koszt(k, "499.99")
    assert _kod(lambda: usluga.zapisz_rate(k, _rata(dekret))) == "ksiegi.ponizej_progu_rmk"


def test_ta_sama_rata_drugi_raz_odmawia_a_po_stornie_zapisuje_sie_ponownie(k: Kontekst) -> None:
    dekret = _koszt(k, "600.00")
    pierwsza = usluga.zapisz_rate(k, _rata(dekret))
    assert _kod(lambda: usluga.zapisz_rate(k, _rata(dekret))) == "ksiegi.rata_juz_zapisana"
    usluga.stornuj_dekret(
        k,
        StornujDekret(dekret_id=pierwsza.id, data_ujecia=date(2027, 1, 31), powod="Błędna kwota raty"),
    )
    ponowna = usluga.zapisz_rate(k, _rata(dekret))
    assert ponowna.id != pierwsza.id


def test_miesiac_poza_okresem_odmawia(k: Kontekst) -> None:
    # Okres rozliczenia kończy się w listopadzie 2027, więc styczeń 2028 nie należy do niego.
    dekret = _koszt(k, "600.00")
    poza = Okres(date(2028, 1, 1), date(2028, 1, 31))
    assert _kod(lambda: usluga.zapisz_rate(k, _rata(dekret, miesiac=poza))) == "ksiegi.rata_poza_okresem"


def test_dekret_bez_konta_640_nie_ma_kwoty_rozliczenia(k: Kontekst) -> None:
    dekret = _dekret(
        k,
        "FV 2",
        (
            PozycjaDekretu(konto="402", strona=Strona.WN, kwota=Decimal("500.00")),
            PozycjaDekretu(konto="210", strona=Strona.MA, kwota=Decimal("500.00")),
        ),
    )
    assert _kod(lambda: usluga.zapisz_rate(k, _rata(dekret))) == "ksiegi.brak_kwoty_rmk"


def test_koszt_nieponiesiony_idzie_do_rezerwy(k: Kontekst) -> None:
    dekret = _koszt(k, "600.00")
    odmowa = _kod(
        lambda: usluga.zapisz_rate(k, _rata(dekret, rodzaj=RodzajRozliczenia.KOSZT_NIEPONIESIONY))
    )
    assert odmowa == "ksiegi.uzyj_rezerwy_kosztu"


def test_przychod_przyszly_wn_840_ma_przychod(k: Kontekst) -> None:
    # Przychód 1200 z Ma 840, rata za styczeń 2027 jako druga z dwunastu: 1200 / 12 = 100,00.
    dekret = _dekret(
        k,
        "FV 3",
        (
            PozycjaDekretu(konto="210", strona=Strona.WN, kwota=Decimal("1200.00")),
            PozycjaDekretu(konto="840", strona=Strona.MA, kwota=Decimal("1200.00")),
        ),
    )
    wynik = usluga.zapisz_rate(k, _rata(dekret, rodzaj=RodzajRozliczenia.PRZYCHOD_PRZYSZLY, konto="700"))
    assert _zapisy(k, wynik.id) == {("840", Strona.WN, 10000), ("700", Strona.MA, 10000)}


def test_rezerwa_kosztu_zapisuje_konto_645(k: Kontekst) -> None:
    wynik = usluga.zapisz_rezerwe_kosztu(
        k,
        ZapiszRezerweKosztu(
            numer="1",
            kwota=Decimal("250.00"),
            miesiac=STYCZEN_2027,
            konto_wynikowe="402",
            osoba_odpowiedzialna="Anna",
        ),
    )
    assert _zapisy(k, wynik.id) == {("402", Strona.WN, 25000), ("645", Strona.MA, 25000)}
    dekret = baza_dekret.wczytaj(k.conn, wynik.id)
    assert dekret is not None
    assert dekret.numer_dowodu == "RMB/1/2027-01"


def test_firma_bez_ksiag_odmawia_rozliczenia(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "kpir.sqlite")
    try:
        kontekst = dataclasses.replace(
            kontekst_testowy(conn), firma=_firma(KPIR), przepisy=PRZEPISY, zegar=Zegar(_ZEGAR)
        )
        assert _kod(lambda: usluga.zapisz_rate(kontekst, _rata(1))) == "ksiegi.nie_prowadzi_ksiag"
    finally:
        conn.close()

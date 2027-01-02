"""Przykłady dokumentacji cen transferowych (N09-3-4). Oczekiwane wyniki są z przykładów kroku, nie z tej reguły.

Atrapa przepisów zwraca tylko progi, terminy i wartości z przykładów. Nie czyta TOML, więc klucze z `cit.toml`
sprawdza osobny test przepisów.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_dokumentacja_tp import (
    DaneDokumentacjiTp,
    RodzajTransakcji,
    StronaTransakcji,
    TransakcjaTp,
)
from eliczydlo.moduly.cit.operacje_dokumentacja_tp import OPERACJE_DOKUMENTACJI_TP
from eliczydlo.moduly.cit.reguly_dokumentacja_tp import WYBOR_DOKUMENTACJI
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Stosowanie, Tabela, Termin, Wartosc, WierszTabeli
from eliczydlo.operacje.deklaracja import WynikKarta
from eliczydlo.silnik.slad import Obliczenie

SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_ZOO_ESTONSKI = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)

KONIEC_2026 = date(2026, 12, 31)
_OKNO = Okno(date(2026, 4, 1), None)

# Progi z przykładów kroku: art. 11k ust. 2 i 2a oraz art. 23w ust. 2 i 2a. Kody kolumny to rodzaje transakcji.
_PROGI: dict[str, dict[str, Decimal]] = {
    "cit.tp_progi": {
        "towarowa": Decimal(10_000_000),
        "finansowa": Decimal(10_000_000),
        "uslugowa": Decimal(2_000_000),
        "inna": Decimal(2_000_000),
    },
    "cit.tp_progi_pit": {
        "towarowa": Decimal(10_000_000),
        "finansowa": Decimal(10_000_000),
        "uslugowa": Decimal(2_000_000),
        "inna": Decimal(2_000_000),
    },
    "cit.tp_progi_raj": {"finansowa": Decimal(2_500_000), "inna_niz_finansowa": Decimal(500_000)},
    "cit.tp_progi_raj_pit": {"finansowa": Decimal(2_500_000), "inna_niz_finansowa": Decimal(500_000)},
}
_WARTOSCI: dict[str, tuple[Decimal, Jednostka]] = {
    "cit.tp_prog_grupy": (Decimal(200_000_000), Jednostka.ZL),
    "cit.tp_prog_grupy_pit": (Decimal(200_000_000), Jednostka.ZL),
    "cit.tp_aktualizacja": (Decimal(3), Jednostka.LATA),
    "cit.tp_aktualizacja_pit": (Decimal(3), Jednostka.LATA),
}


def _wartosc(klucz: str, wartosc: Decimal, jednostka: Jednostka) -> Wartosc:
    return Wartosc(klucz, klucz, wartosc, jednostka, _OKNO, ())


class PrzepisyTp:
    """Przepisy dokumentacji TP, spełniające protokół `Przepisy` dla kluczy z tego kroku."""

    stan_prawny = date(2027, 12, 31)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        progi = _PROGI[klucz]
        wiersze = tuple(
            WierszTabeli(
                kod=kod,
                nazwa=kod,
                ponad=None,
                do=None,
                do_wlacznie=False,
                wartosci=(_wartosc("prog", prog, Jednostka.ZL),),
            )
            for kod, prog in progi.items()
        )
        return Tabela(klucz, klucz, None, wiersze, _OKNO, ())

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc, jednostka = _WARTOSCI[klucz]
        return _wartosc(klucz, wartosc, jednostka)

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Dokumentacja TP nie sprawdza obowiązywania przepisów.")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Dokumentacja TP nie czyta kolejnych okien wartości.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        # Terminy z TOML: lokalna 10 miesięcy do końca miesiąca, grupowa 12, żądanie 14 dni. Daty są z przykładów.
        if klucz in ("cit.tp_lokalna_termin", "cit.tp_lokalna_termin_pit"):
            dzien = date(zdarzenie.year + 1, 10, 31)
        elif klucz in ("cit.tp_grupowa_termin", "cit.tp_grupowa_termin_pit"):
            dzien = date(zdarzenie.year + 1, 12, 31)
        elif klucz in ("cit.tp_zadanie_termin", "cit.tp_zadanie_termin_pit"):
            dzien = zdarzenie + timedelta(days=14)
        else:
            raise KeyError(klucz)
        return Termin(klucz, klucz, None, dzien, dzien, ())


def _transakcja(
    i: int,
    rodzaj: RodzajTransakcji = RodzajTransakcji.TOWAROWA,
    wartosc: str = "10000001",
    *,
    powiazany: bool = True,
    raj: bool | None = False,
    zwolnienie: bool = False,
    nazwa: str | None = None,
    strona: StronaTransakcji = StronaTransakcji.KOSZTOWA,
) -> TransakcjaTp:
    # Bez nazwy każdy wiersz jest osobną transakcją jednorodną, więc testy pojedynczych wierszy nie sumują się.
    return TransakcjaTp(
        id=i,
        nazwa=nazwa or f"transakcja {i}",
        rodzaj=rodzaj,
        strona=strona,
        wartosc=Decimal(wartosc),
        powiazany=powiazany,
        raj=raj,
        zwolnienie=zwolnienie,
    )


def _dane(
    *transakcje: TransakcjaTp,
    mikro: bool | None = False,
    konsolidacja: bool = False,
    sprawozdanie: bool = False,
    przychody: Decimal | None = None,
    analiza: date | None = None,
    zadanie: date | None = None,
) -> DaneDokumentacjiTp:
    return DaneDokumentacjiTp(
        koniec_roku=KONIEC_2026,
        transakcje=transakcje,
        mikro_lub_maly=mikro,
        konsolidacja=konsolidacja,
        skonsolidowane_sprawozdanie=sprawozdanie,
        przychody_grupy=przychody,
        dzien_ostatniej_analizy=analiza,
        dzien_zadania=zadanie,
    )


def _licz(dane: DaneDokumentacjiTp, cechy: Cechy = SPOLKA_ZOO, na_dzien: date = KONIEC_2026) -> Obliczenie:
    return policz(WYBOR_DOKUMENTACJI, dane, cechy=cechy, na_dzien=na_dzien, przepisy=PrzepisyTp())


def _wymagana(obliczenie: Obliczenie, i: int) -> bool:
    wartosc = obliczenie.ustalenie(f"wymagana.{i}").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _zdanie(klucz: str, obliczenie: Obliczenie) -> str:
    operacja = next(op for op in OPERACJE_DOKUMENTACJI_TP if op.klucz == klucz)
    assert isinstance(operacja.wynik, WynikKarta)
    return operacja.wynik.zdanie(obliczenie)


# Progi CIT, po obu stronach: dokładnie próg nie przekracza, o grosz więcej przekracza.
@pytest.mark.parametrize(
    ("rodzaj", "na_progu", "ponad_prog"),
    [
        (RodzajTransakcji.TOWAROWA, "10000000", "10000001"),
        (RodzajTransakcji.FINANSOWA, "10000000", "10000001"),
        (RodzajTransakcji.USLUGOWA, "2000000", "2000001"),
        (RodzajTransakcji.INNA, "2000000", "2000001"),
    ],
)
def test_prog_cit_po_obu_stronach(rodzaj: RodzajTransakcji, na_progu: str, ponad_prog: str) -> None:
    nie = _licz(_dane(_transakcja(1, rodzaj, na_progu)))
    tak = _licz(_dane(_transakcja(1, rodzaj, ponad_prog)))
    assert _wymagana(nie, 0) is False
    assert _wymagana(tak, 0) is True


# Progi raj: finansowa 2 500 000 i pozostałe 500 000, przy podmiocie powiązanym i niepowiązanym.
@pytest.mark.parametrize("powiazany", [True, False])
@pytest.mark.parametrize(
    ("rodzaj", "na_progu", "ponad_prog"),
    [
        (RodzajTransakcji.FINANSOWA, "2500000", "2500001"),
        (RodzajTransakcji.USLUGOWA, "500000", "500001"),
    ],
)
def test_prog_raj_po_obu_stronach(rodzaj: RodzajTransakcji, na_progu: str, ponad_prog: str, powiazany: bool) -> None:
    nie = _licz(_dane(_transakcja(1, rodzaj, na_progu, raj=True, powiazany=powiazany)))
    tak = _licz(_dane(_transakcja(1, rodzaj, ponad_prog, raj=True, powiazany=powiazany)))
    assert _wymagana(nie, 0) is False
    assert _wymagana(tak, 0) is True


def test_przyklad_001_towarowa_powyzej_progu_ma_termin_lokalny() -> None:
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000001")))
    assert _wymagana(obliczenie, 0) is True
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is True
    assert obliczenie.termin("termin_lokalnej").dzien == date(2027, 10, 31)
    assert obliczenie.kwota("liczba_wymaganych").wartosc == Decimal(1)


def test_przyklad_002_towarowa_rowna_progowi_nie_jest_wymagana() -> None:
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000000")))
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is False
    assert obliczenie.kwota("liczba_wymaganych").wartosc == Decimal(0)


def test_przyklad_003_dwie_pozycje_liczy_sie_kazda_osobno() -> None:
    obliczenie = _licz(
        _dane(
            _transakcja(1, RodzajTransakcji.FINANSOWA, "10000000"),
            _transakcja(2, RodzajTransakcji.FINANSOWA, "10000001"),
        )
    )
    assert _wymagana(obliczenie, 0) is False
    assert _wymagana(obliczenie, 1) is True


def test_przyklad_008_transakcja_zwolniona_z_powiazanym_nie_jest_wymagana() -> None:
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "20000000", zwolnienie=True)))
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is False


def test_firma_bez_obowiazku_samych_niepowiazanych_spoza_raju() -> None:
    # Podmiot niepowiązany spoza kraju z raju nie rodzi obowiązku, nawet przy wysokiej wartości.
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "20000000", powiazany=False, raj=False)))
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is False


def test_przyklad_009_mikro_ma_obowiazek_bez_analizy() -> None:
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"), mikro=True))
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is True
    assert obliczenie.ustalenie("analiza_wymagana").wartosc is False


def test_duza_firma_z_obowiazkiem_ma_analize() -> None:
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"), mikro=False))
    assert obliczenie.ustalenie("analiza_wymagana").wartosc is True


def test_przyklad_020_spolka_cywilna_raj_niepowiazany_bez_analizy() -> None:
    obliczenie = _licz(
        _dane(_transakcja(1, RodzajTransakcji.USLUGOWA, "500001", powiazany=False, raj=True)),
        cechy=SPOLKA_CYWILNA,
    )
    assert _wymagana(obliczenie, 0) is True
    assert obliczenie.ustalenie("analiza_wymagana").wartosc is False


def test_przyklad_010_grupowa_powyzej_progu_grupy() -> None:
    dane = _dane(
        _transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"),
        konsolidacja=True,
        sprawozdanie=True,
        przychody=Decimal(200_000_001),
    )
    obliczenie = _licz(dane)
    assert obliczenie.ustalenie("grupowa_wymagana").wartosc is True
    assert obliczenie.termin("termin_grupowej").dzien == date(2027, 12, 31)


def test_przyklad_010_grupowa_rowna_progowi_grupy_nie_jest_wymagana() -> None:
    dane = _dane(
        _transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"),
        konsolidacja=True,
        sprawozdanie=True,
        przychody=Decimal(200_000_000),
    )
    assert _licz(dane).ustalenie("grupowa_wymagana").wartosc is False


def test_przyklad_011_zadanie_po_terminie_ma_termin_14_dni() -> None:
    obliczenie = _licz(_dane(_transakcja(1), zadanie=date(2027, 11, 3)))
    assert obliczenie.termin("termin_zadania").dzien == date(2027, 11, 17)


def test_przyklad_012_zadanie_w_dniu_terminu_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(_transakcja(1), zadanie=date(2027, 10, 31)))
    assert blad.value.kod == "cit.tp_zadanie_za_wczesnie"
    assert blad.value.pole == "dzien_zadania"


def test_przyklad_013_analiza_aktualizuje_sie_po_trzech_latach() -> None:
    obliczenie = _licz(_dane(_transakcja(1), analiza=date(2026, 5, 10)))
    assert obliczenie.ustalenie("aktualizacja_do").wartosc == date(2029, 5, 10)


def test_przyklad_014_brak_informacji_o_rajie_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(_transakcja(1, raj=None)))
    assert blad.value.kod == "cit.tp_brak_kraju"
    assert blad.value.pole == "transakcje.0.raj"


def test_przyklad_015_grupa_bez_przychodow_jest_odmowa() -> None:
    dane = _dane(_transakcja(1), konsolidacja=True, sprawozdanie=True, przychody=None)
    with pytest.raises(Odmowa) as blad:
        _licz(dane)
    assert blad.value.kod == "cit.tp_brak_przychodow_grupy"


def test_przyklad_016_brak_wielkosci_przy_obowiazku_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"), mikro=None))
    assert blad.value.kod == "cit.tp_brak_wielkosci"
    assert blad.value.pole == "mikro_lub_maly"


def test_przyklad_018_jdg_towarowa_na_progu_nie_jest_wymagana() -> None:
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000000")), cechy=JDG)
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is False


def test_przyklad_019_jdg_towarowa_powyzej_progu_ma_podstawe_pit() -> None:
    obliczenie = _licz(_dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000001")), cechy=JDG)
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is True
    assert obliczenie.termin("termin_lokalnej").dzien == date(2027, 10, 31)


@pytest.mark.parametrize(
    ("rodzaj", "raj", "na_progu", "ponad_prog"),
    [
        (RodzajTransakcji.FINANSOWA, False, "10000000", "10000001"),
        (RodzajTransakcji.USLUGOWA, False, "2000000", "2000001"),
        (RodzajTransakcji.FINANSOWA, True, "2500000", "2500001"),
    ],
)
def test_progi_jdg_po_obu_stronach(rodzaj: RodzajTransakcji, raj: bool, na_progu: str, ponad_prog: str) -> None:
    nie = _licz(_dane(_transakcja(1, rodzaj, na_progu, raj=raj)), cechy=JDG)
    tak = _licz(_dane(_transakcja(1, rodzaj, ponad_prog, raj=raj)), cechy=JDG)
    assert _wymagana(nie, 0) is False
    assert _wymagana(tak, 0) is True


def test_przyklad_025_jdg_rok_2025_poza_tabela_jest_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(_transakcja(1)), cechy=JDG, na_dzien=date(2025, 12, 31))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_przyklad_026_estonski_jak_spolka_zoo() -> None:
    dane = _dane(_transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"))
    obliczenie = _licz(dane, cechy=SPOLKA_ZOO_ESTONSKI)
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is True
    assert obliczenie.termin("termin_lokalnej").dzien == date(2027, 10, 31)


# Suma transakcji jednorodnej przed progiem (art. 11k ust. 2 i 4 CIT). Wiersze o tej samej nazwie to jedna transakcja.
def test_dwanascie_faktur_po_200_000_przekracza_prog_uslug() -> None:
    # 12 x 200 000 zł = 2 400 000 zł, więc przekracza próg usługi 2 000 000 zł, choć każda faktura go nie przekracza.
    dane = _dane(*(_transakcja(i, RodzajTransakcji.USLUGOWA, "200000", nazwa="Doradztwo") for i in range(1, 13)))
    obliczenie = _licz(dane)
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is True
    assert all(_wymagana(obliczenie, i) for i in range(12))
    assert obliczenie.kwota("liczba_wymaganych").wartosc == Decimal(1)


def test_te_same_faktury_bez_wspolnej_nazwy_nie_sumuja_sie() -> None:
    dane = _dane(*(_transakcja(i, RodzajTransakcji.USLUGOWA, "200000") for i in range(1, 13)))
    assert _licz(dane).ustalenie("lokalna_wymagana").wartosc is False


def test_suma_pomija_transakcje_zwolnione_z_art_11n() -> None:
    # Bez zwolnionej 400 000 zł suma 1 800 000 zł nie przekracza progu usług. Art. 11l ust. 3 wyklucza zwolnioną.
    dane = _dane(
        _transakcja(1, RodzajTransakcji.USLUGOWA, "1800000", nazwa="Doradztwo"),
        _transakcja(2, RodzajTransakcji.USLUGOWA, "400000", nazwa="Doradztwo", zwolnienie=True),
    )
    obliczenie = _licz(dane)
    assert _wymagana(obliczenie, 0) is False
    assert _wymagana(obliczenie, 1) is False
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is False


def test_suma_liczy_osobno_strone_kosztowa_i_przychodowa() -> None:
    # Art. 11k ust. 3 pkt 2: kosztowa i przychodowa to osobne progi, więc po 1 200 000 zł żadna nie przekracza progu.
    dane = _dane(
        _transakcja(1, RodzajTransakcji.USLUGOWA, "1200000", nazwa="Doradztwo"),
        _transakcja(
            2, RodzajTransakcji.USLUGOWA, "1200000", nazwa="Doradztwo", strona=StronaTransakcji.PRZYCHODOWA
        ),
    )
    assert _licz(dane).ustalenie("lokalna_wymagana").wartosc is False


def test_suma_jdg_przekracza_prog_i_ma_podstawe_pit() -> None:
    dane = _dane(
        _transakcja(1, RodzajTransakcji.USLUGOWA, "1200000", nazwa="Doradztwo"),
        _transakcja(2, RodzajTransakcji.USLUGOWA, "1200000", nazwa="Doradztwo"),
    )
    obliczenie = _licz(dane, cechy=JDG)
    assert obliczenie.ustalenie("lokalna_wymagana").wartosc is True
    assert obliczenie.termin("termin_lokalnej").dzien == date(2027, 10, 31)


def test_zdanie_dokumentacji_pokazuje_terminy_analize_i_grupowa() -> None:
    dane = _dane(
        _transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"),
        konsolidacja=True,
        sprawozdanie=True,
        przychody=Decimal(200_000_001),
    )
    assert _zdanie("cit.dokumentacja_tp_dane", _licz(dane)) == (
        "Lokalna dokumentacja cen transferowych jest obowiązkowa, termin sporządzenia: 31.10.2027. "
        "Lokalna dokumentacja zawiera analizę porównawczą i analizę zgodności. "
        "Grupowa dokumentacja cen transferowych jest obowiązkowa, termin sporządzenia: 31.12.2027."
    )


# Żądanie organu: przed terminem grupowej obejmuje tylko lokalną, po nim obie (art. 11s ust. 3 CIT).
def test_zadanie_przed_terminem_grupowej_obejmuje_tylko_lokalna() -> None:
    dane = _dane(
        _transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"),
        konsolidacja=True,
        sprawozdanie=True,
        przychody=Decimal(200_000_001),
        zadanie=date(2027, 11, 15),
    )
    obliczenie = _licz(dane)
    assert obliczenie.ustalenie("zadanie_po_terminie_grupowej").wartosc is False
    assert obliczenie.termin("termin_zadania").dzien == date(2027, 11, 29)
    assert _zdanie("cit.dokumentacja_tp_zadanie", obliczenie).endswith(
        "Żądanie organu obejmuje tylko lokalną dokumentację, przedłożyć ją do 29.11.2027."
    )


def test_zadanie_po_terminie_grupowej_obejmuje_obie_dokumentacje() -> None:
    dane = _dane(
        _transakcja(1, RodzajTransakcji.TOWAROWA, "10000001"),
        konsolidacja=True,
        sprawozdanie=True,
        przychody=Decimal(200_000_001),
        zadanie=date(2028, 1, 10),
    )
    obliczenie = _licz(dane)
    assert obliczenie.ustalenie("zadanie_po_terminie_grupowej").wartosc is True
    assert _zdanie("cit.dokumentacja_tp_zadanie", obliczenie).endswith(
        "Żądanie organu obejmuje lokalną i grupową dokumentację, przedłożyć ją do 24.01.2028."
    )

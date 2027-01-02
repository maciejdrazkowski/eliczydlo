"""Reguły informacji o grupie podmiotów (CbCR) i schematu podatkowego (MDR). Wartości oczekiwane są z opisu kroku.

Atrapa przepisów zwraca tylko progi i terminy, a ich wartości są z tekstów DU/2025/1379 i DU/2026/622.
Sprawdzenie, że klucze są w `cit.toml`, robi osobny test przepisów.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_raportowanie import (
    DaneCbcr,
    DaneMdr,
    InformacjaPromotora,
    RolaMdr,
    WalutaSprawozdania,
)
from eliczydlo.moduly.cit.reguly_raportowanie import (
    KLUCZ_OBOWIAZKU,
    KLUCZ_TERMINU_CBCR,
    KLUCZ_TERMINU_MDR,
    WYBOR_CBCR,
    WYBOR_SCHEMATU,
)
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

SPOLKA_ZOO = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)

KONIEC_2026 = date(2026, 12, 31)
_OKNO = Okno(date(2025, 9, 23), None)


class PrzepisyRaportowanie:
    """Przepisy CbCR i MDR dla kluczy z tego kroku. Terminy liczą dni i miesiące jak w przepisach, bez przesunięcia."""

    stan_prawny = date(2027, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        if klucz == "cit.cbcr_prog_zl":
            return Wartosc(klucz, klucz, Decimal("3250000000"), Jednostka.ZL, _OKNO, ())
        if klucz == "cit.cbcr_prog_euro":
            return Wartosc(klucz, klucz, Decimal("750000000"), Jednostka.EUR, _OKNO, ())
        raise KeyError(klucz)

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        if klucz == "cit.cbcr_termin":
            dzien = date(zdarzenie.year + 1, zdarzenie.month, zdarzenie.day)
        elif klucz in ("cit.mdr_promotor", "cit.mdr_korzystajacy"):
            dzien = zdarzenie + timedelta(days=30)
        elif klucz == "cit.mdr_po_informacji":
            dzien = zdarzenie + timedelta(days=14)
        else:
            raise KeyError(klucz)
        return Termin(klucz, klucz, None, dzien, dzien, ())

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("CbCR i MDR nie czytają tabel.")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("CbCR i MDR nie czytają kolejnych okien wartości.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("CbCR i MDR nie sprawdzają obowiązywania przepisów.")


def _cbcr(
    *,
    jednostka_dominujaca_w_polsce: bool = True,
    jednostki_w_roznych_panstwach: bool | None = True,
    waluta: WalutaSprawozdania = WalutaSprawozdania.ZLOTY,
    przychody_zl: Decimal | None = Decimal("3250000001"),
    przychody_euro: Decimal | None = None,
    rozpoczete_miesiace: int = 12,
    koniec_roku_sprawozdawczego: date = KONIEC_2026,
) -> DaneCbcr:
    return DaneCbcr(
        jednostka_dominujaca_w_polsce=jednostka_dominujaca_w_polsce,
        jednostki_w_roznych_panstwach=jednostki_w_roznych_panstwach,
        waluta=waluta,
        przychody_zl=przychody_zl,
        przychody_euro=przychody_euro,
        rozpoczete_miesiace=rozpoczete_miesiace,
        koniec_roku_sprawozdawczego=koniec_roku_sprawozdawczego,
    )


def _mdr(
    *,
    rola: RolaMdr = RolaMdr.PROMOTOR,
    informacja_promotora: InformacjaPromotora = InformacjaPromotora.BRAK,
    dzien_informacji: date | None = None,
    udostepniono: date | None = date(2027, 1, 4),
    przygotowano: date | None = None,
    pierwsza_czynnosc: date | None = None,
) -> DaneMdr:
    return DaneMdr(
        rola=rola,
        informacja_promotora=informacja_promotora,
        dzien_informacji=dzien_informacji,
        udostepniono=udostepniono,
        przygotowano=przygotowano,
        pierwsza_czynnosc=pierwsza_czynnosc,
    )


def _cbcr_policz(dane: DaneCbcr, cechy: Cechy = SPOLKA_ZOO) -> Obliczenie:
    return policz(
        WYBOR_CBCR,
        dane,
        cechy=cechy,
        na_dzien=dane.koniec_roku_sprawozdawczego,
        przepisy=PrzepisyRaportowanie(),
    )


def _mdr_policz(dane: DaneMdr, na_dzien: date = date(2027, 1, 2)) -> Obliczenie:
    return policz(WYBOR_SCHEMATU, dane, cechy=SPOLKA_ZOO, na_dzien=na_dzien, przepisy=PrzepisyRaportowanie())


def test_przychody_zl_ponad_prog_daja_obowiazek_i_termin_12_miesiecy() -> None:
    wynik = _cbcr_policz(_cbcr(przychody_zl=Decimal("3250000001")))
    assert wynik.ustalenie(KLUCZ_OBOWIAZKU).wartosc is True
    termin = wynik.termin(KLUCZ_TERMINU_CBCR)
    assert termin is not None
    assert termin.dzien == date(2027, 12, 31)


def test_przychody_zl_rowne_progowi_nie_daja_obowiazku() -> None:
    wynik = _cbcr_policz(_cbcr(przychody_zl=Decimal("3250000000")))
    assert wynik.ustalenie(KLUCZ_OBOWIAZKU).wartosc is False
    assert wynik.termin(KLUCZ_TERMINU_CBCR) is None


def test_przychody_euro_ponad_progiem_daja_obowiazek() -> None:
    wynik = _cbcr_policz(
        _cbcr(
            waluta=WalutaSprawozdania.INNA,
            przychody_zl=None,
            przychody_euro=Decimal("750000001"),
        )
    )
    assert wynik.ustalenie(KLUCZ_OBOWIAZKU).wartosc is True


def test_przychody_euro_rowne_progowi_nie_daja_obowiazku() -> None:
    wynik = _cbcr_policz(
        _cbcr(
            waluta=WalutaSprawozdania.INNA,
            przychody_zl=None,
            przychody_euro=Decimal("750000000"),
        )
    )
    assert wynik.ustalenie(KLUCZ_OBOWIAZKU).wartosc is False


def test_rok_8_miesiecy_dzieli_prog_przez_12_a_termin_liczy_sie_od_konca_roku() -> None:
    # Prog za 8 z 12 miesięcy to 2 166 666 666,67 zł. Granica leży między tymi dwiema kwotami.
    koniec = date(2026, 8, 31)
    nad_progiem = _cbcr_policz(
        _cbcr(przychody_zl=Decimal("2166666667"), rozpoczete_miesiace=8, koniec_roku_sprawozdawczego=koniec)
    )
    pod_progiem = _cbcr_policz(
        _cbcr(przychody_zl=Decimal("2166666666"), rozpoczete_miesiace=8, koniec_roku_sprawozdawczego=koniec)
    )
    assert nad_progiem.ustalenie(KLUCZ_OBOWIAZKU).wartosc is True
    assert pod_progiem.ustalenie(KLUCZ_OBOWIAZKU).wartosc is False
    termin = nad_progiem.termin(KLUCZ_TERMINU_CBCR)
    assert termin is not None
    assert termin.dzien == date(2027, 8, 31)


def test_zagraniczna_jednostka_dominujaca_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _cbcr_policz(_cbcr(jednostka_dominujaca_w_polsce=False))
    assert blad.value.kod == "cit.cbcr_dominujaca_zagraniczna"
    assert blad.value.pole == "jednostka_dominujaca_w_polsce"


def test_brak_odpowiedzi_o_roznych_panstwach_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _cbcr_policz(_cbcr(jednostki_w_roznych_panstwach=None))
    assert blad.value.kod == "cit.cbcr_brak_odpowiedzi"
    assert blad.value.pole == "jednostki_w_roznych_panstwach"


def test_jednostki_w_jednym_panstwie_wylaczaja_obowiazek_bez_terminu() -> None:
    wynik = _cbcr_policz(_cbcr(jednostki_w_roznych_panstwach=False, przychody_zl=Decimal("9999999999999")))
    assert wynik.ustalenie(KLUCZ_OBOWIAZKU).wartosc is False
    assert wynik.termin(KLUCZ_TERMINU_CBCR) is None


def test_brak_przychodow_zl_odmawia_polem_przychody_zl() -> None:
    with pytest.raises(Odmowa) as blad:
        _cbcr_policz(_cbcr(przychody_zl=None))
    assert blad.value.kod == "cit.cbcr_brak_przychodow"
    assert blad.value.pole == "przychody_zl"


def test_brak_przychodow_euro_odmawia_polem_przychody_euro() -> None:
    with pytest.raises(Odmowa) as blad:
        _cbcr_policz(_cbcr(waluta=WalutaSprawozdania.INNA, przychody_zl=None, przychody_euro=None))
    assert blad.value.kod == "cit.cbcr_brak_przychodow"
    assert blad.value.pole == "przychody_euro"


def test_jdg_nie_liczy_informacji_o_grupie() -> None:
    with pytest.raises(Odmowa) as blad:
        _cbcr_policz(_cbcr(), cechy=JDG)
    assert blad.value.kod == "cit.nie_podatnik"


def test_mdr_promotor_ma_30_dni_od_najwczesniejszego_zdarzenia() -> None:
    # Najwcześniejsze zdarzenie to 2.01.2027, a 30 dni od niego kończy się 1.02.2027.
    wynik = _mdr_policz(
        _mdr(
            udostepniono=date(2027, 1, 4),
            przygotowano=date(2027, 1, 2),
            pierwsza_czynnosc=date(2027, 1, 3),
        )
    )
    assert wynik.ustalenie(KLUCZ_OBOWIAZKU).wartosc is True
    termin = wynik.termin(KLUCZ_TERMINU_MDR)
    assert termin is not None
    assert termin.dzien == date(2027, 2, 1)


def test_mdr_korzystajacy_z_nsp_albo_dowodem_nie_sklada_informacji() -> None:
    wynik = _mdr_policz(
        _mdr(rola=RolaMdr.KORZYSTAJACY, informacja_promotora=InformacjaPromotora.NSP_ALBO_DOWOD_ZGLOSZENIA)
    )
    assert wynik.ustalenie(KLUCZ_OBOWIAZKU).wartosc is False
    assert wynik.termin(KLUCZ_TERMINU_MDR) is None


def test_mdr_korzystajacy_poinformowany_po_terminie_ma_14_dni_od_informacji() -> None:
    # Termin od zdarzenia to 4.02.2027, informacja 10.03.2027 jest po nim, więc 14 dni od niej to 24.03.2027.
    wynik = _mdr_policz(
        _mdr(
            rola=RolaMdr.KORZYSTAJACY,
            informacja_promotora=InformacjaPromotora.O_OBOWIAZKU,
            dzien_informacji=date(2027, 3, 10),
            udostepniono=date(2027, 1, 5),
        )
    )
    termin = wynik.termin(KLUCZ_TERMINU_MDR)
    assert termin is not None
    assert termin.dzien == date(2027, 3, 24)


def test_mdr_informacja_przed_terminem_nie_przesuwa_terminu() -> None:
    wynik = _mdr_policz(
        _mdr(
            rola=RolaMdr.KORZYSTAJACY,
            informacja_promotora=InformacjaPromotora.O_OBOWIAZKU,
            dzien_informacji=date(2027, 1, 20),
            udostepniono=date(2027, 1, 4),
        )
    )
    termin = wynik.termin(KLUCZ_TERMINU_MDR)
    assert termin is not None
    assert termin.dzien == date(2027, 2, 3)


def test_mdr_o_obowiazku_bez_dnia_informacji_zostaje_termin_od_zdarzenia() -> None:
    wynik = _mdr_policz(
        _mdr(
            rola=RolaMdr.KORZYSTAJACY,
            informacja_promotora=InformacjaPromotora.O_OBOWIAZKU,
            dzien_informacji=None,
            udostepniono=date(2027, 1, 4),
        )
    )
    termin = wynik.termin(KLUCZ_TERMINU_MDR)
    assert termin is not None
    assert termin.dzien == date(2027, 2, 3)


def test_mdr_bez_zadnego_zdarzenia_odmawia_polem_udostepniono() -> None:
    with pytest.raises(Odmowa) as blad:
        _mdr_policz(_mdr(udostepniono=None))
    assert blad.value.kod == "cit.mdr_brak_zdarzenia"
    assert blad.value.pole == "udostepniono"

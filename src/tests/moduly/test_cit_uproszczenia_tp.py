"""Przykłady uproszczeń cen transferowych (usługi art. 11f, pożyczki art. 11g). Oczekiwane wyniki są z przykładów kroku."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.cit.dane_uproszczenia_tp import DanePozyczkiTp, DaneUslugNiskiejWartosci
from eliczydlo.moduly.cit.podstawy import CIT_11F_1_1A, CIT_11G_STOPA
from eliczydlo.moduly.cit.reguly_uproszczenia_tp import WYBOR_POZYCZKI, WYBOR_USLUGI
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
JDG_SKALA = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)

# Progi z tekstu DU/2025/278 (t.j. stan 17.01.2025), stosowane do kroku bez zmian.
_OD = date(2025, 1, 17)
_WARTOSCI: dict[str, Wartosc] = {
    "cit.tp_uslugi_narzut": Wartosc(
        "cit.tp_uslugi_narzut",
        "Najwyższy narzut przy usługach niskiej wartości",
        Decimal("0.05"),
        Jednostka.ULAMEK,
        Okno(_OD, None),
        (CIT_11F_1_1A,),
    ),
    "cit.tp_uslugi_udzial_obcych": Wartosc(
        "cit.tp_uslugi_udzial_obcych",
        "Najwyższy udział usług dla podmiotów niepowiązanych",
        Decimal("0.02"),
        Jednostka.ULAMEK,
        Okno(_OD, None),
        (CIT_11F_1_1A,),
    ),
    "cit.tp_pozyczka_limit": Wartosc(
        "cit.tp_pozyczka_limit",
        "Najwyższy łączny poziom pożyczek",
        Decimal("20000000"),
        Jednostka.ZL,
        Okno(_OD, None),
        (CIT_11F_1_1A,),
    ),
    "cit.tp_pozyczka_lata": Wartosc(
        "cit.tp_pozyczka_lata",
        "Najdłuższy okres pożyczki",
        Decimal("5"),
        Jednostka.LATA,
        Okno(_OD, None),
        (CIT_11F_1_1A,),
    ),
}


class PrzepisyTp:
    """Protokół `Przepisy` tylko dla kluczy uproszczeń. Inne klucze to błąd testu."""

    stan_prawny = date(2027, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wartosc = _WARTOSCI[klucz]
        if not wartosc.okno.zawiera(dzien):
            raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")
        return wartosc

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        if klucz != "cit.tp_pozyczka_stopa_zmienna":
            raise KeyError(klucz)
        # Stopa zmienna obowiązuje od roku podatkowego 2027 (DU/2026/1585 art. 4 ust. 2 pkt 1).
        od = date(2027, 1, 1)
        return Stosowanie(klucz, "Stopa zmienna w pożyczce", dzien >= od, Okno(od, None), (CIT_11G_STOPA,))

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Reguły uproszczeń nie czytają kolejnych okien wartości.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Reguły uproszczeń nie czytają tabel.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Reguły uproszczeń nie liczą terminów.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Reguły uproszczeń nie czytają brzmienia przepisów.")


def _usluga(
    *,
    nabycie: bool = True,
    narzut: str = "0.05",
    raj: bool | None = False,
    wartosc_dla_obcych: str = "0",
    wartosc_lacznie: str = "100000",
    odsprzedaz: bool = False,
) -> DaneUslugNiskiejWartosci:
    # Pola nieopisane w przykładzie spełniają warunki korzystne.
    return DaneUslugNiskiejWartosci(
        nabycie=nabycie,
        narzut=Decimal(narzut),
        metoda_dopuszczalna=True,
        uslugodawca_z_raju=raj,
        kalkulacja=True,
        z_zalacznika_6=True,
        wspomagajace=True,
        glowna_dzialalnosc_grupy=False,
        wartosc_dla_obcych=Decimal(wartosc_dla_obcych),
        wartosc_lacznie=Decimal(wartosc_lacznie),
        odsprzedaz=odsprzedaz,
        rok=2026,
    )


def _pozyczka(
    *,
    poczatek_roku: date = date(2026, 1, 1),
    dzien_umowy: date = date(2026, 6, 1),
    dzien_splaty: date = date(2031, 6, 1),
    stopa: bool | None = True,
    inne_oplaty: bool = False,
    poziom: str = "1000000",
    raj: bool | None = False,
) -> DanePozyczkiTp:
    # Umowa zawarta 1.06.2026 to punkt odniesienia przykładów. Pola nieopisane spełniają warunki korzystne.
    return DanePozyczkiTp(
        poczatek_roku=poczatek_roku,
        dzien_umowy=dzien_umowy,
        dzien_splaty=dzien_splaty,
        oprocentowanie_z_obwieszczenia=True,
        stopa_zmienna_co_3_miesiace=stopa,
        inne_oplaty=inne_oplaty,
        najwyzszy_poziom_w_roku=Decimal(poziom),
        pozyczkodawca_z_raju=raj,
    )


def _licz_usluge(d: DaneUslugNiskiejWartosci) -> Obliczenie:
    return policz(WYBOR_USLUGI, d, cechy=SPOLKA_ZOO, na_dzien=date(d.rok, 12, 31), przepisy=PrzepisyTp())


def _licz_pozyczke(d: DanePozyczkiTp) -> Obliczenie:
    return policz(
        WYBOR_POZYCZKI, d, cechy=SPOLKA_ZOO, na_dzien=date(d.poczatek_roku.year, 12, 31), przepisy=PrzepisyTp()
    )


def _uproszczenie(obliczenie: Obliczenie) -> bool:
    return obliczenie.ustalenie("uproszczenie").wartosc is True


# Usługi, przykłady 001 do 006 i 009 (tak albo nie).
@pytest.mark.parametrize(
    ("nabycie", "narzut", "wartosc_dla_obcych", "wartosc_lacznie", "raj", "odsprzedaz", "oczekiwane"),
    [
        pytest.param(True, "0.05", "0", "100000", False, False, True, id="usluga-001-nabycie-5-procent"),
        pytest.param(True, "0.0501", "0", "100000", False, False, False, id="usluga-002-nabycie-5-01-procent"),
        pytest.param(True, "0.0499", "0", "100000", False, False, True, id="usluga-003-nabycie-4-99-procent"),
        pytest.param(False, "0.05", "0", "100000", False, False, True, id="usluga-004a-swiadczenie-5-procent"),
        pytest.param(False, "0.0499", "0", "100000", False, False, False, id="usluga-004b-swiadczenie-4-99-procent"),
        pytest.param(False, "0.0501", "0", "100000", False, False, True, id="usluga-004c-swiadczenie-5-01-procent"),
        pytest.param(True, "0.05", "2000", "100000", False, False, True, id="usluga-005a-obcy-2-procent-rowno"),
        pytest.param(True, "0.05", "2001", "100000", False, False, False, id="usluga-005b-obcy-ponad-2-procent"),
        pytest.param(True, "0.05", "1999", "100000", False, False, True, id="usluga-005c-obcy-ponizej-2-procent"),
        pytest.param(True, "0.05", "0", "100000", True, False, False, id="usluga-006-raj"),
        pytest.param(True, "0.05", "0", "100000", False, True, False, id="usluga-009-odsprzedaz"),
    ],
)
def test_usluga_warunki_tak_nie(
    nabycie: bool,
    narzut: str,
    wartosc_dla_obcych: str,
    wartosc_lacznie: str,
    raj: bool,
    odsprzedaz: bool,
    oczekiwane: bool,
) -> None:
    dane = _usluga(
        nabycie=nabycie,
        narzut=narzut,
        wartosc_dla_obcych=wartosc_dla_obcych,
        wartosc_lacznie=wartosc_lacznie,
        raj=raj,
        odsprzedaz=odsprzedaz,
    )
    assert _uproszczenie(_licz_usluge(dane)) is oczekiwane


def test_usluga_przyklad_007_brak_kraju_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_usluge(_usluga(raj=None))
    assert blad.value.kod == "cit.tp_brak_kraju"
    assert blad.value.pole == "uslugodawca_z_raju"


def test_usluga_przyklad_008_zero_wartosci_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_usluge(_usluga(wartosc_lacznie="0"))
    assert blad.value.kod == "cit.tp_uslugi_brak_wartosci"
    assert blad.value.pole == "wartosc_lacznie"


# Pożyczki, przykłady 001 do 006 (tak albo nie).
@pytest.mark.parametrize(
    ("poczatek_roku", "dzien_splaty", "stopa", "inne_oplaty", "poziom", "oczekiwane"),
    [
        pytest.param(date(2026, 1, 1), date(2031, 6, 1), True, False, "20000000", True, id="pozyczka-001-limit-rowno"),
        pytest.param(date(2026, 1, 1), date(2031, 6, 1), True, False, "20000001", False, id="pozyczka-002-ponad-limit"),
        pytest.param(date(2026, 1, 1), date(2031, 6, 1), True, False, "19999999", True, id="pozyczka-003-ponizej-limitu"),
        pytest.param(date(2026, 1, 1), date(2031, 6, 2), True, False, "1000000", False, id="pozyczka-004a-splata-po-5-latach"),
        pytest.param(date(2026, 1, 1), date(2031, 5, 31), True, False, "1000000", True, id="pozyczka-004b-splata-przed-5-latami"),
        pytest.param(date(2026, 1, 1), date(2031, 6, 1), True, True, "1000000", False, id="pozyczka-005-prowizja"),
        pytest.param(date(2027, 1, 1), date(2031, 6, 1), False, False, "1000000", False, id="pozyczka-006-2027-stopa-stala"),
        pytest.param(date(2026, 12, 1), date(2031, 6, 1), False, False, "1000000", True, id="pozyczka-007-2026-stopa-stala"),
    ],
)
def test_pozyczka_warunki_tak_nie(
    poczatek_roku: date,
    dzien_splaty: date,
    stopa: bool,
    inne_oplaty: bool,
    poziom: str,
    oczekiwane: bool,
) -> None:
    dane = _pozyczka(
        poczatek_roku=poczatek_roku,
        dzien_splaty=dzien_splaty,
        stopa=stopa,
        inne_oplaty=inne_oplaty,
        poziom=poziom,
    )
    assert _uproszczenie(_licz_pozyczke(dane)) is oczekiwane


def _stopa_w_sladzie(obliczenie: Obliczenie) -> bool:
    return any(u.klucz == "stopa_zmienna" for u in obliczenie.ustalenia)


def test_pozyczka_stopa_zmienna_tylko_od_roku_2027() -> None:
    # Przed 2027 warunku stopy nie ma w śladzie, nawet gdy stopa jest zmienna (DU/2026/1585 art. 4 ust. 2 pkt 1).
    assert not _stopa_w_sladzie(_licz_pozyczke(_pozyczka(poczatek_roku=date(2026, 1, 1), stopa=True)))
    assert _stopa_w_sladzie(_licz_pozyczke(_pozyczka(poczatek_roku=date(2027, 1, 1), stopa=True)))


def test_pozyczka_z_umowa_sprzed_17_01_2025_ma_ocene_warunkow() -> None:
    # Umowa z 1.03.2024 trwa do 1.03.2029, a limit czyta się na koniec roku, więc jest ocena, a nie odmowa przepisu.
    dane = _pozyczka(dzien_umowy=date(2024, 3, 1), dzien_splaty=date(2029, 3, 1))
    assert _uproszczenie(_licz_pozyczke(dane)) is True


def test_pozyczka_z_umowa_sprzed_17_01_2025_po_5_latach_nie_jest_uproszczona() -> None:
    dane = _pozyczka(dzien_umowy=date(2024, 3, 1), dzien_splaty=date(2029, 3, 2))
    assert _uproszczenie(_licz_pozyczke(dane)) is False


def test_pozyczka_przyklad_008_brak_stopy_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_pozyczke(_pozyczka(poczatek_roku=date(2027, 1, 1), stopa=None))
    assert blad.value.kod == "cit.tp_pozyczka_brak_stopy"
    assert blad.value.pole == "stopa_zmienna_co_3_miesiace"


def test_pozyczka_przyklad_009_brak_kraju_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz_pozyczke(_pozyczka(raj=None))
    assert blad.value.kod == "cit.tp_brak_kraju"
    assert blad.value.pole == "pozyczkodawca_z_raju"


# JDG nie płaci CIT. Odmowa obowiązuje od 17.01.2025, a nie od roku podatkowego 2026, więc tabela nie ma dziury.
@pytest.mark.parametrize("dzien", [date(2025, 1, 17), date(2026, 3, 17), date(2026, 3, 18)])
def test_jdg_odmowa_uslugi_i_pozyczki_od_17_01_2025(dzien: date) -> None:
    with pytest.raises(Odmowa) as blad_uslugi:
        policz(WYBOR_USLUGI, _usluga(), cechy=JDG_SKALA, na_dzien=dzien, przepisy=PrzepisyTp())
    assert blad_uslugi.value.kod == "cit.nie_podatnik"
    with pytest.raises(Odmowa) as blad_pozyczki:
        policz(WYBOR_POZYCZKI, _pozyczka(), cechy=JDG_SKALA, na_dzien=dzien, przepisy=PrzepisyTp())
    assert blad_pozyczki.value.kod == "cit.nie_podatnik"

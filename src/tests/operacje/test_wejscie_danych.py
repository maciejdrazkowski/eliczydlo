"""Dane wejściowe operacji: teksty z CLI, JSON i formularza, pliki i pola z `gdy`. Dane fikcyjne."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

import pytest

from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.wejscie_danych import FormyDaty, _klasa, na_teksty, sprawdz_pola, teksty_z_json, z_tekstow
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.wybor import Gdy

IBAN = "PL04000000000000000000000000"
CZYNNY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
ZWOLNIONY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)


class Stawka(Enum):
    PODSTAWOWA = auto()
    ZERO = auto()


class Odliczenie(Enum):
    PELNE = auto()
    BRAK = auto()


@dataclass(frozen=True, slots=True)
class Przelew:
    kwota: Decimal
    iban: str
    waluta: str
    okres: Okres


@dataclass(frozen=True, slots=True)
class Pozycja:
    nazwa: str
    netto: Decimal
    stawka: Stawka


@dataclass(frozen=True, slots=True)
class Zakup:
    nip: str
    okres: Okres
    pozycje: tuple[Pozycja, ...]
    odliczenie: Odliczenie | None


@dataclass(frozen=True, slots=True)
class Wyciag:
    nazwa: str
    plik: Plik


def _operacja(
    klucz: str,
    polecenie: type,
    pola: tuple[PoleWejscia, ...],
    dzien: Callable[[object], date] | None = None,
) -> Operacja:
    return Operacja(
        klucz=klucz,
        nazwa="Operacja testowa",
        opis="Dane wyłącznie testowe.",
        skutek=Skutek.ZAPIS,
        polecenie=polecenie,
        wykonaj=lambda k, d: None,
        pola=pola,
        wynik=WynikKarta(lambda w: "Gotowe."),
        cofniecie="Testowy zapis zostaje w bazie.",
        dzien=dzien,
    )


PRZELEW = _operacja(
    "test.przelew",
    Przelew,
    (
        PoleWejscia("kwota", "Kwota"),
        PoleWejscia("iban", "IBAN"),
        PoleWejscia("waluta", "Waluta"),
        PoleWejscia("okres", "Miesiąc"),
    ),
)

ZAKUP = _operacja(
    "test.zakup",
    Zakup,
    (
        PoleWejscia("nip", "NIP sprzedawcy"),
        PoleWejscia("okres", "Miesiąc ujęcia"),
        PoleWejscia(
            "pozycje",
            "Pozycje",
            pozycje=(
                PoleWejscia("nazwa", "Nazwa"),
                PoleWejscia("netto", "Netto"),
                PoleWejscia(
                    "stawka",
                    "Stawka",
                    nazwy=((Stawka.PODSTAWOWA, "podstawowa"), (Stawka.ZERO, "zerowa")),
                ),
            ),
        ),
        PoleWejscia(
            "odliczenie",
            "Odliczenie VAT",
            nazwy=((Odliczenie.PELNE, "pełne"), (Odliczenie.BRAK, "brak")),
            gdy=Gdy(vat=(StatusVat.CZYNNY,)),
        ),
    ),
    dzien=lambda zakup: zakup.okres.do,
)

WYCIAG = _operacja(
    "test.wyciag",
    Wyciag,
    (PoleWejscia("nazwa", "Nazwa"), PoleWejscia("plik", "Plik wyciągu", limit_bajtow=1024)),
)

PRZELEW_TEKSTY = {"kwota": "1926.76", "iban": IBAN, "waluta": "PLN", "okres": "2026-11"}


def test_kwota_z_opcji_daje_decimal_1926_76() -> None:
    wynik = z_tekstow(PRZELEW, PRZELEW_TEKSTY, {})

    assert isinstance(wynik, Przelew)
    assert isinstance(wynik.kwota, Decimal)
    assert wynik.kwota == Decimal("1926.76")
    assert str(wynik.kwota) == "1926.76"


def test_kwota_z_napisu_w_json_daje_ten_sam_decimal() -> None:
    tekst = teksty_z_json(PRZELEW, '{"kwota": "1926.76", "iban": "%s", "waluta": "PLN", "okres": "2026-11"}' % IBAN)
    wynik = z_tekstow(PRZELEW, tekst, {})

    assert isinstance(wynik, Przelew)
    assert str(wynik.kwota) == "1926.76"


def test_liczba_w_json_to_odmowa_z_polem_kwota() -> None:
    with pytest.raises(Odmowa) as blad:
        teksty_z_json(PRZELEW, '{"kwota": 1926.76}')

    assert blad.value.pole == "kwota"


def test_brak_iban_i_waluta_daje_dwie_odmowy_z_tymi_polami() -> None:
    wynik = z_tekstow(PRZELEW, {"kwota": "1926.76", "okres": "2026-11"}, {})

    assert isinstance(wynik, tuple)
    assert [odmowa.pole for odmowa in wynik] == ["iban", "waluta"]
    assert all(odmowa.kod == "operacje.brak_pola" for odmowa in wynik)


def test_miesiac_2026_11_daje_caly_listopad() -> None:
    wynik = z_tekstow(PRZELEW, PRZELEW_TEKSTY, {})

    assert isinstance(wynik, Przelew)
    assert wynik.okres == Okres(date(2026, 11, 1), date(2026, 11, 30))


def test_zakup_z_pozycja_bez_stawki_daje_jedna_odmowe_z_polem_pozycje_1_stawka() -> None:
    teksty = {
        "nip": "1234563218",
        "okres": "2026-11",
        "pozycje.0.nazwa": "Usługa",
        "pozycje.0.netto": "100",
        "pozycje.0.stawka": "PODSTAWOWA",
        "pozycje.1.nazwa": "Materiał",
        "pozycje.1.netto": "50",
    }
    wynik = z_tekstow(ZAKUP, teksty, {})

    assert isinstance(wynik, tuple)
    assert len(wynik) == 1
    assert wynik[0].pole == "pozycje.1.stawka"


def test_luka_w_numerach_pozycji_to_odmowa() -> None:
    teksty = {
        "nip": "1234563218",
        "okres": "2026-11",
        "pozycje.0.nazwa": "Usługa",
        "pozycje.0.netto": "100",
        "pozycje.0.stawka": "PODSTAWOWA",
        "pozycje.2.nazwa": "Materiał",
        "pozycje.2.netto": "50",
        "pozycje.2.stawka": "ZERO",
    }
    wynik = z_tekstow(ZAKUP, teksty, {})

    assert isinstance(wynik, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in wynik] == [("operacje.luka_w_pozycjach", "pozycje.1")]


def test_odliczenie_u_czynnego_jest_wymagane() -> None:
    zakup = Zakup("1234563218", Okres.miesiac(2026, 11), (Pozycja("Usługa", Decimal("100"), Stawka.PODSTAWOWA),), None)

    bledy = sprawdz_pola(ZAKUP, zakup, CZYNNY)

    assert [(odmowa.kod, odmowa.pole) for odmowa in bledy] == [("operacje.brak_pola", "odliczenie")]


def test_odliczenie_podane_u_zwolnionego_daje_pole_nie_dotyczy() -> None:
    zakup = Zakup("1234563218", Okres.miesiac(2026, 11), (Pozycja("Usługa", Decimal("100"), Stawka.ZERO),), Odliczenie.PELNE)

    bledy = sprawdz_pola(ZAKUP, zakup, ZWOLNIONY)

    assert [(odmowa.kod, odmowa.pole) for odmowa in bledy] == [("operacje.pole_nie_dotyczy", "odliczenie")]


def test_odliczenie_pusta_u_zwolnionego_nie_jest_bledem() -> None:
    zakup = Zakup("1234563218", Okres.miesiac(2026, 11), (Pozycja("Usługa", Decimal("100"), Stawka.ZERO),), None)

    assert sprawdz_pola(ZAKUP, zakup, ZWOLNIONY) == ()


def test_plik_z_mapy_trafia_do_pola_plik() -> None:
    plik = Plik(nazwa="wyciag.csv", typ_mime="text/csv", tresc=b"data;kwota\n")

    wynik = z_tekstow(WYCIAG, {"nazwa": "Wyciąg testowy"}, {"plik": plik})

    assert wynik == Wyciag("Wyciąg testowy", plik)


def test_brak_pliku_to_odmowa_z_polem_plik() -> None:
    wynik = z_tekstow(WYCIAG, {"nazwa": "Wyciąg testowy"}, {})

    assert isinstance(wynik, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in wynik] == [("operacje.brak_pola", "plik")]


def test_nieznane_pole_to_odmowa_a_nie_cicha_strata() -> None:
    wynik = z_tekstow(PRZELEW, {**PRZELEW_TEKSTY, "nieznane": "x"}, {})

    assert isinstance(wynik, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in wynik] == [("operacje.nieznane_pole", "nieznane")]


def test_zla_data_miesiaca_to_odmowa_z_polem_okres() -> None:
    wynik = z_tekstow(PRZELEW, {**PRZELEW_TEKSTY, "okres": "2026-13"}, {})

    assert isinstance(wynik, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in wynik] == [("operacje.zla_wartosc", "okres")]


@pytest.mark.parametrize(
    ("tekst", "oczekiwany"),
    [
        ("2026-11", Okres(date(2026, 11, 1), date(2026, 11, 30))),
        ("2026", Okres(date(2026, 1, 1), date(2026, 12, 31))),
        ("2026-03-01..2026-03-31", Okres(date(2026, 3, 1), date(2026, 3, 31))),
        ("2026-03-15..2026-03-15", Okres(date(2026, 3, 15), date(2026, 3, 15))),
    ],
)
def test_okres_przyjmuje_miesiac_rok_i_zakres(tekst: str, oczekiwany: Okres) -> None:
    wynik = z_tekstow(PRZELEW, {**PRZELEW_TEKSTY, "okres": tekst}, {})

    assert isinstance(wynik, Przelew)
    assert wynik.okres == oczekiwany


@pytest.mark.parametrize(
    "tekst",
    ["2026-13", "2026-00", "0000", "0000-01", "26", "2026-03-01..", "2026-03-31..2026-03-01", "2026-02-30..2026-03-05"],
)
def test_zly_okres_to_odmowa_z_polskim_komunikatem(tekst: str) -> None:
    wynik = z_tekstow(PRZELEW, {**PRZELEW_TEKSTY, "okres": tekst}, {})

    assert isinstance(wynik, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in wynik] == [("operacje.zla_wartosc", "okres")]
    assert wynik[0].komunikat == f"„{tekst}” nie jest miesiącem, rokiem ani zakresem dat."


@dataclass(frozen=True, slots=True)
class Dzien:
    dzien: date


DZIEN = _operacja("test.dzien", Dzien, (PoleWejscia("dzien", "Dzień"),))


def test_data_strony_przyjmuje_kalendarz_i_iso() -> None:
    assert z_tekstow(DZIEN, {"dzien": "16.11.2026"}, {}, FormyDaty.KALENDARZ) == Dzien(date(2026, 11, 16))
    assert z_tekstow(DZIEN, {"dzien": "2026-11-16"}, {}, FormyDaty.KALENDARZ) == Dzien(date(2026, 11, 16))


def test_data_cli_zostaje_przy_iso() -> None:
    wynik = z_tekstow(DZIEN, {"dzien": "16.11.2026"}, {})

    assert isinstance(wynik, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in wynik] == [("operacje.zla_wartosc", "dzien")]


def test_niemozliwa_data_strony_to_odmowa_z_forma_kalendarza() -> None:
    wynik = z_tekstow(DZIEN, {"dzien": "31.02.2026"}, {}, FormyDaty.KALENDARZ)

    assert isinstance(wynik, tuple)
    assert [(odmowa.kod, odmowa.pole) for odmowa in wynik] == [("operacje.zla_wartosc", "dzien")]
    assert "DD.MM.RRRR" in wynik[0].co_dalej


def test_pozycja_bez_dataklasy_to_blad_programu() -> None:
    class Zwykla:
        pass

    with pytest.raises(ValueError, match="dataklasą"):
        _klasa(Zwykla)


def test_zly_json_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        teksty_z_json(PRZELEW, "{nie jest json")

    assert blad.value.kod == "operacje.zly_json"


def test_na_teksty_wraca_do_tego_samego_polecenia() -> None:
    zakup = Zakup(
        "1234563218",
        Okres.miesiac(2026, 11),
        (
            Pozycja("Usługa", Decimal("100"), Stawka.PODSTAWOWA),
            Pozycja("Materiał", Decimal("50.5"), Stawka.ZERO),
        ),
        Odliczenie.PELNE,
    )

    teksty = dict(na_teksty(ZAKUP, zakup))

    assert z_tekstow(ZAKUP, teksty, {}) == zakup

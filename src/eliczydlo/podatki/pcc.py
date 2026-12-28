"""Podatek od czynności cywilnoprawnych (PCC) od umowy spółki.

Stawkę trzyma rejestr reguł (`podatki.rejestr_regul`), a nie ten moduł.
Tu są tylko arytmetyka i termin, które wołają wszyscy wpisujący czynność
(umowa spółki na skrzynce, czynności JDG z `uslugi.czynnosci_cywilnoprawne`).

Podstawą jest wartość wkładu po odjęciu opłat, które notariusz albo sąd
pobiera od umowy (ustawa o PCC, art. 6 ust. 9). Podstawę i podatek zaokrągla się
do pełnych złotych tak, że końcówka poniżej 50 groszy przechodzi w dół, a 50 groszy i
więcej w górę (Ordynacja podatkowa, art. 63 § 1). Stawkę liczy się od zaokrąglonej podstawy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul

#: Termin zapłaty i deklaracji (art. 10 ust. 1 ustawy o PCC) czyta się z rejestru
#: (`PCC_ZGLOSZENIE_TERMIN_DNI`). Ten moduł daje dzień ustawowy, przesunięcie robi terminarz.


def podstawa_opodatkowania_grosze(kapital_grosze: int, oplaty_grosze: int) -> int:
    """Wartość wkładu po odjęciu opłat, w groszach. Ujemna podstawa to błąd
    wołającego, nie wynik: usługa zdejmuje ją odmową przed tym rachunkiem."""
    podstawa = kapital_grosze - oplaty_grosze
    if podstawa < 0:
        raise ValueError("podstawa PCC nie może być ujemna")
    return podstawa


def _podstawa_zl(podstawa_grosze: int) -> Decimal:
    """Podstawa opodatkowania w pełnych złotych, od której liczy się stawkę i próg zakupu.
    Ordynacja podatkowa, art. 63 § 1: „końcówki kwot wynoszące mniej niż 50 groszy pomija się, a końcówki
    kwot wynoszące 50 i więcej groszy podwyższa się do pełnych złotych”. Stawkę i próg zakupu ruchomości liczy się od tej podstawy."""
    return (Decimal(podstawa_grosze) / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _kwota_zl(kwota_grosze: int) -> Decimal:
    """Kwota w złotych z groszami, bez zaokrąglenia. Próg zwolnienia pożyczki to „nie przekracza 1000 zł”
    (art. 9 pkt 10 lit. d), więc 1000,01 zł jest już ponad próg, a zaokrąglenie by to zatarło."""
    return Decimal(kwota_grosze) / Decimal(100)


def podatek_od_umowy_spolki(kapital_grosze: int, oplaty_grosze: int, na_dzien: date) -> int:
    """Podatek w pełnych złotych od umowy spółki zawartej `na_dzien`. Stawka idzie od podstawy
    zaokrąglonej do złotych: 3899,99 zł to 3900 zł, 3900 × 0,5 % = 19,50 zł, czyli 20 zł."""
    podstawa_zl = _podstawa_zl(podstawa_opodatkowania_grosze(kapital_grosze, oplaty_grosze))
    stawka = rejestr_regul.wartosc(rejestr_regul.PCC_UMOWA_SPOLKI_STAWKA, na_dzien)
    kwota_zl = podstawa_zl * stawka
    return int(kwota_zl.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


#: Pożyczka od wspólnika: wspólnik pożycza spółce.
POZYCZKA_OD_WSPOLNIKA = "od_wspolnika"
#: Pożyczka dla wspólnika: spółka pożycza wspólnikowi.
POZYCZKA_DLA_WSPOLNIKA = "dla_wspolnika"


@dataclass(frozen=True)
class RozstrzygniecieUmowyPozyczki:
    """Co PCC mówi o pożyczce z udziałem wspólnika: czy spółka ma pozycję i kto płaci."""

    #: Pożyczka od wspólnika jest zwolniona (ustawa o PCC, art. 9 pkt 10 lit. i). `None`, gdy data pożyczki jest sprzed
    #: okna progu zwolnienia z rejestru, więc program nie rozstrzyga zwolnienia dla tej daty.
    zwolniona: bool | None
    #: Kto płaci 0,5 % (art. 4 pkt 7), gdy nie jest zwolniona; `None` przy zwolnieniu.
    platnik: str | None
    #: Zdanie dla wpisującego, które mówi, czego spółka nie wpisuje w deklaracji.
    komunikat: str


def rozstrzygnij_pozyczke_wspolnika(
    kierunek: str,
    wartosc_grosze: int | None = None,
    na_dzien: date | None = None,
    *,
    oprocentowana: bool | None = None,
) -> RozstrzygniecieUmowyPozyczki:
    """Rozstrzygnięcie dla umowy pożyczki, w której jedną stroną jest wspólnik.

    Pożyczka spółki wspólnikowi to czynność cywilnoprawna poza PCC, gdy jest opodatkowana VAT albo
    zwolniona z VAT z tytułu tej czynności (art. 2 pkt 4 lit. a i b ustawy o PCC). Odpłatna pożyczka
    (oprocentowana) jest usługą zwolnioną z VAT (art. 43 ust. 1 pkt 38 ustawy o VAT). To zwolnienie
    przedmiotowe, więc status VAT spółki nie ma znaczenia.

    Nieoprocentowana pożyczka spółki wspólnikowi nie przekraczająca progu z rejestru (art. 9 pkt 10
    lit. d) jest zwolniona. Próg zna tylko rozstrzygnięcie z kwotą i dniem umowy, więc bez nich zostaje
    rozstrzygnięcie bez progu. Odmowa, gdy przy pożyczce dla wspólnika nie wiadomo, czy jest
    oprocentowana, albo gdy kierunek nie jest jednym z dwóch znanych: program nie zgaduje."""
    if kierunek == POZYCZKA_DLA_WSPOLNIKA:
        if oprocentowana is None:
            raise ValueError(
                "Pożyczka dla wspólnika wymaga wiedzy, czy jest oprocentowana (art. 2 pkt 4 ustawy o PCC)."
            )
        if oprocentowana:
            return RozstrzygniecieUmowyPozyczki(
                zwolniona=True,
                platnik=None,
                komunikat=(
                    "Pożyczka dla wspólnika jest oprocentowana: to usługa zwolniona z VAT (art. 43 ust. 1 "
                    "pkt 38 ustawy o VAT), więc nie podlega PCC (art. 2 pkt 4 lit. b ustawy o PCC). "
                    "Spółka nie wpisuje pozycji PCC, a wspólnik nie płaci podatku od tej pożyczki."
                ),
            )
    if kierunek == POZYCZKA_DLA_WSPOLNIKA and wartosc_grosze is not None and na_dzien is not None:
        if not rejestr_regul.obowiazuje_klucz(rejestr_regul.PCC_POZYCZKA_PROG_ZWOLNIENIA, na_dzien):
            # Okno progu zaczyna się 1.01.2026, a wcześniejsze czynności nie były sprawdzone (patrz rejestr). Zapis
            # idzie z tym komunikatem, a nie z odmową: wpis pożyczki nie tworzy kwoty PCC ani terminu, a rozstrzygnięcie
            # zostaje dla człowieka.
            return RozstrzygniecieUmowyPozyczki(
                zwolniona=None,
                platnik=None,
                komunikat=(
                    f"Pożyczka dla wspólnika z dnia {na_dzien.isoformat()} jest sprzed okna progu zwolnienia (art. 9 pkt 10 "
                    "lit. d ustawy o PCC, od 1.01.2026): program nie rozstrzyga, czy pożyczka jest zwolniona z PCC "
                    "ani kto płaci podatek. Ustal to przed wpisem do deklaracji."
                ),
            )
        prog = rejestr_regul.wartosc(rejestr_regul.PCC_POZYCZKA_PROG_ZWOLNIENIA, na_dzien)
        if _kwota_zl(wartosc_grosze) <= prog:
            return RozstrzygniecieUmowyPozyczki(
                zwolniona=True,
                platnik=None,
                komunikat=(
                    f"Pożyczka dla wspólnika nie przekracza {prog:f} zł, więc jest zwolniona z PCC "
                    "(art. 9 pkt 10 lit. d ustawy o PCC): spółka nie wpisuje pozycji, a wspólnik "
                    "nie płaci podatku od tej pożyczki."
                ),
            )
    if kierunek == POZYCZKA_OD_WSPOLNIKA:
        return RozstrzygniecieUmowyPozyczki(
            zwolniona=True,
            platnik=None,
            komunikat=(
                "Pożyczka od wspólnika jest zwolniona z PCC (art. 9 pkt 10 lit. i ustawy o PCC): "
                "spółka nie wpisuje pozycji."
            ),
        )
    if kierunek == POZYCZKA_DLA_WSPOLNIKA:
        return RozstrzygniecieUmowyPozyczki(
            zwolniona=False,
            platnik="wspólnik",
            komunikat=(
                "Pożyczka dla wspólnika: spółka nie ma pozycji PCC, a podatek od tej pożyczki "
                "płaci wspólnik (art. 4 pkt 7 ustawy o PCC)."
            ),
        )
    raise ValueError(f"nieznany kierunek pożyczki: {kierunek!r}")


def termin_zaplaty(data_powstania: date) -> date:
    """Dzień ustawowy zapłaty (przed przesunięciem na dzień roboczy)."""
    dni = rejestr_regul.wartosc(rejestr_regul.PCC_ZGLOSZENIE_TERMIN_DNI, data_powstania)
    return data_powstania + timedelta(days=int(dni))


#: Czynności cywilnoprawne JDG, które wpisuje człowiek. Podatek płaci strona
#: wskazana w przepisie: kupujący rzeczy ruchomych (art. 4 pkt 1), biorący
#: pożyczkę (art. 4 pkt 7). Pożyczka udzielona przez JDG nie ma podatku.
ZAKUP_RUCHOMOSCI = "zakup_od_osoby_prywatnej"
POZYCZKA_ZACIAGNIETA = "pozyczka_zaciagnieta"
POZYCZKA_UDZIELONA = "pozyczka_udzielona"


#: Pożyczka zaciągnięta od wspólnika spółki cywilnej (art. 1 ust. 3 pkt 1 ustawy o PCC). To zmiana
#: umowy spółki, a nie umowa pożyczki: nie ma progu z art. 9 pkt 10 lit. d ani zwolnienia z I grupy.
#: Różni się od `POZYCZKA_OD_WSPOLNIKA` (zwolnionej, spółka kapitałowa) i od pożyczki spoza spółki.
POZYCZKODAWCA_WSPOLNIK = "wspolnik"


def podatek_od_pozyczki_wspolnika(wartosc_grosze: int, na_dzien: date) -> int:
    """Podatek w pełnych złotych od pożyczki wspólnika spółki cywilnej: 0,5 % od całej kwoty
    (art. 6 ust. 1 pkt 8 lit. d i art. 7 ust. 1 pkt 9 ustawy o PCC), bez progu i bez zwolnienia.
    Płacą go wspólnicy solidarnie (art. 4 pkt 9 i art. 5 ust. 2).

    Podstawa jest zaokrąglana do pełnych złotych przed stawką, a podatek do pełnych złotych
    (art. 63 § 1 Ordynacji podatkowej: końcówka 50 groszy i więcej w górę). Przykład: 1099,99 zł
    to podstawa 1100 zł, 1100 × 0,5 % = 5,50 zł, czyli 6 zł."""
    stawka = rejestr_regul.wartosc(rejestr_regul.PCC_UMOWA_SPOLKI_STAWKA, na_dzien)
    podstawa_zl = _podstawa_zl(wartosc_grosze)
    return int((podstawa_zl * stawka).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def podatek_od_czynnosci(
    rodzaj: str, wartosc_grosze: int, na_dzien: date, pozyczkodawca: str | None = None
) -> int:
    """Podatek w pełnych złotych od czynności zawartej `na_dzien`. Zero znaczy
    zwolnienie albo brak obowiązku: wołający nie tworzy wtedy pozycji.

    Zwolnienie: ruchomości liczy się od podstawy zaokrąglonej, pożyczka od kwoty z groszami, a w obu przypadkach
    kwota NIE PRZEKRACZAJĄCA progu z rejestru jest jeszcze zwolniona. Pożyczka od wspólnika nie ma progu."""
    if rodzaj == POZYCZKA_UDZIELONA:
        return 0
    if rodzaj == POZYCZKA_ZACIAGNIETA and pozyczkodawca == POZYCZKODAWCA_WSPOLNIK:
        return podatek_od_pozyczki_wspolnika(wartosc_grosze, na_dzien)
    if rodzaj == ZAKUP_RUCHOMOSCI:
        prog = rejestr_regul.wartosc(rejestr_regul.PCC_RUCHOMOSCI_PROG_ZWOLNIENIA, na_dzien)
        stawka = rejestr_regul.wartosc(rejestr_regul.PCC_RUCHOMOSCI_STAWKA, na_dzien)
        # Próg z art. 9 pkt 6 dotyczy podstawy opodatkowania, więc porównuje się podstawę zaokrągloną.
        porownanie_zl = _podstawa_zl(wartosc_grosze)
    elif rodzaj == POZYCZKA_ZACIAGNIETA:
        prog = rejestr_regul.wartosc(rejestr_regul.PCC_POZYCZKA_PROG_ZWOLNIENIA, na_dzien)
        stawka = rejestr_regul.wartosc(rejestr_regul.PCC_POZYCZKA_STAWKA, na_dzien)
        # Próg z art. 9 pkt 10 lit. d porównuje kwotę z groszami: 1000,01 zł jest już ponad próg. Podatek liczy
        # się od podstawy zaokrąglonej (art. 63 § 1 OP): 1000,49 zł to podstawa 1000 zł, czyli 5 zł.
        porownanie_zl = _kwota_zl(wartosc_grosze)
    else:
        raise ValueError(f"nieznany rodzaj czynności PCC: {rodzaj!r}")
    if porownanie_zl <= prog:
        return 0
    podatek = _podstawa_zl(wartosc_grosze) * stawka
    return int(podatek.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

#: Kto pożycza, tylko przy pożyczce zaciągniętej. `i_grupa` jest w wyborze, żeby odmowa
#: mówiła wprost, dlaczego program takiej pożyczki nie liczy. `wspolnik` jest tylko przy spółce
#: cywilnej: wybór dla JDG daje `pozyczkodawcy_dla`, a usługa odmawia, gdyby wpisano go mimo to.
POZYCZKODAWCY: dict[str, str] = {
    "inny": "osoba niebędąca wspólnikiem, spoza I grupy podatkowej",
    "i_grupa": "osoba niebędąca wspólnikiem, z I grupy podatkowej",
    POZYCZKODAWCA_WSPOLNIK: "wspólnik spółki cywilnej (zmiana umowy spółki, 0,5 % od całej kwoty)",
}

#: Kierunki, które wpisuje człowiek. Opis idzie do okna, strony i pomocy CLI.
KIERUNKI: dict[str, str] = {
    POZYCZKA_OD_WSPOLNIKA: "wspólnik pożycza spółce (zwolnienie z PCC)",
    POZYCZKA_DLA_WSPOLNIKA: "spółka pożycza wspólnikowi (PCC zależy od oprocentowania)",
}

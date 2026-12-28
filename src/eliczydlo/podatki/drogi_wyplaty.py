"""Rachunek dróg wypłaty zysku spółki z o.o. na zwykłym CIT i porównanie ze spółką.

Kwota to zysk przed tą wypłatą i przed CIT. Każda droga daje kwotę na rękę za rok, liczoną
ze stawek rejestru reguł na ten rok. Brak reguły potrzebnej całej drodze to odmowa wyjątkiem.
Brak reguły potrzebnej tylko jednemu wierszowi (składka zdrowotna JDG) daje pusty wiersz z powodem,
a pozostałe wiersze liczą się dalej.

Rachunek nie zaokrągla po drodze. Zaokrągla tylko `na_reke`, raz, na końcu. Skala podatkowa
zaokrągla podstawę do pełnych złotych przed progami (art. 63 § 1 Ordynacji), więc wynik może różnić
się o złotówkę od zeznania.

Moduł zwraca liczby i powody. Zastrzeżenie „to nie jest porada” dołącza ekran przy wyświetlaniu
wyniku (`karty_sytuacji.zastrzezenie`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.podatki import obliczenia
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.podatki import skladki_spoleczne
from eliczydlo.podatki.skutek_kwoty import danina

__all__ = [
    "KOD_BRAK_ZYSKU",
    "KOD_ESTONSKI",
    "KOD_STAWKA_CIT",
    "TEKST_ESTONSKI",
    "DrogaWyplaty",
    "PelnyZus",
    "drogi_wyplaty",
    "pelny_zus_roczny",
    "porownanie_spolki",
]

KOD_BRAK_ZYSKU = "sytuacje.brak_zysku"
KOD_ESTONSKI = "sytuacje.estonski_cit"
KOD_STAWKA_CIT = "podatki.stawka_cit_spoza_rejestru"
KOD_BRAK_REGULY = "podatki.brak_reguly"

TEKST_ESTONSKI = "Ten rachunek dotyczy zwykłego CIT. Drogi na estońskim opisuje karta D09."
TEKST_BRAK_ZYSKU = "Nie ma zysku do wypłaty."
POWOD_BRAK_INNYCH_DOCHODOW = "Podaj inne dochody na skali. Gdy ich nie masz, wpisz 0."
POWOD_BRAK_STAWKI = "Podaj stawkę ryczałtu."
POWOD_BRAK_ODPOWIEDZI_O_SKLADKACH = "Odpowiedz, czy płacisz już składki z innych klientów."

ZALOZENIE_DYWIDENDA = "Uchwała wspólników po zatwierdzeniu sprawozdania"
ZALOZENIE_POWOLANIE = "Naprawdę pełnisz funkcję w zarządzie"
ZALOZENIE_MIESZANKA = "Pensja do progu skali, reszta dywidendą"
ZALOZENIE_NAJEM = "Spółka używa Twojej rzeczy, a czynsz jest rynkowy"
ZALOZENIE_FAKTURA = "Prawdziwa usługa po cenie rynkowej"
ZALOZENIE_DWOCH_WSPOLNIKOW = "Kwota dla dwóch osób razem; obie pełnią funkcję i nie mają innych dochodów na skali"
ZALOZENIE_JEDYNEGO_WSPOLNIKA = "Pensja do progu skali, reszta dywidendą; bez innych dochodów na skali"

_ZERO = Decimal("0")
_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")


@dataclass(frozen=True)
class DrogaWyplaty:
    kod: str
    nazwa: str
    cit: Decimal | None
    pit: Decimal | None
    skladka_zdrowotna: Decimal | None
    spoleczne: Decimal | None
    na_reke: Decimal | None
    zalozenie: str
    powod: str = ""


@dataclass(frozen=True)
class PelnyZus:
    spoleczne: Decimal
    fundusz_pracy: Decimal


def _zloty(kwota: Decimal) -> Decimal:
    return kwota.quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _brak(kod: str, nazwa: str, zalozenie: str, powod: str) -> DrogaWyplaty:
    return DrogaWyplaty(kod, nazwa, None, None, None, None, None, zalozenie, powod)


def _koszt_roczny(rok: int) -> Decimal:
    """Koszt podstawowy z art. 22 ust. 1 pkt 1 PIT: 12 miesięcy po KUP z rejestru."""
    return 12 * rr.wartosc(rr.KUP_PODSTAWOWE, date(rok, 1, 1))


def _prog_pensji(rok: int) -> Decimal:
    """Pensja, do której spółka płaci wspólnikowi bez pozycji w PIT ponad próg: próg skali plus koszt podstawowy."""
    return rr.wartosc(rr.PIT_SKALA_PROG, date(rok, 1, 1)) + _koszt_roczny(rok)


def _stawka_zdrowotnej(rok: int) -> Decimal:
    return rr.wartosc(rr.SKLADKA_ZDROWOTNA_STAWKA_OGOLNA, date(rok, 1, 1))


def _stawka_dywidendy(rok: int) -> Decimal:
    return rr.wartosc(rr.DYWIDENDA_PIT_STAWKA, date(rok, 1, 1))


def _wymagaj_stawki_cit(stawka_cit: Decimal, rok: int) -> None:
    """Stawka CIT musi być jedną ze stawek z rejestru na rok, a brak którejś reguły to odmowa."""
    dzien = date(rok, 1, 1)
    dopuszczalne = (rr.wartosc(rr.CIT_STAWKA_PODSTAWOWA, dzien), rr.wartosc(rr.CIT_STAWKA_OBNIZONA, dzien))
    if stawka_cit not in dopuszczalne:
        raise PodatkiError(
            f"Stawka CIT {podatki_ryczalt.stawka_procent_tekst(stawka_cit)}% nie jest stawką z rejestru na {rok}.",
            kod=KOD_STAWKA_CIT,
        )


def _pit_skali(dochod: Decimal, rok: int) -> Decimal:
    dzien = date(rok, 1, 1)
    return obliczenia.podatek_skali_z_groszami(
        dochod,
        stawka_i=rr.wartosc(rr.PIT_SKALA_STAWKA_I, dzien),
        stawka_ii=rr.wartosc(rr.PIT_SKALA_STAWKA_II, dzien),
        prog=rr.wartosc(rr.PIT_SKALA_PROG, dzien),
        kwota_zmniejszajaca_roczna=rr.wartosc(rr.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, dzien),
    )


def _pit_z_danina(dochod: Decimal, rok: int) -> Decimal:
    return _pit_skali(dochod, rok) + danina(dochod, rok)


def _powolanie(pensja: Decimal, rok: int, inne: Decimal) -> tuple[Decimal, Decimal]:
    """Składka zdrowotna 9 % i PIT z daniną od pensji z powołania przy innych dochodach na skali.

    Koszt podstawowy nie przekracza pensji. PIT to podatek od sumy minus podatek od samych innych dochodów,
    więc pensja nie płaci podatku od tego, co już było na skali."""
    koszt = min(_koszt_roczny(rok), pensja)
    dochod = pensja - koszt + inne
    pit = _pit_z_danina(dochod, rok) - _pit_z_danina(inne, rok)
    skladka = pensja * _stawka_zdrowotnej(rok)
    return skladka, pit


def _najem_powyzej_progu(rok: int, podmiot_powiazany: bool) -> Decimal:
    """Stawka najmu od nadwyżki ponad próg: 15 % dla podmiotu powiązanego od 1.01.2027, w pozostałych przypadkach 12,5 %."""
    dzien = date(rok, 1, 1)
    if podmiot_powiazany:
        try:
            return rr.wartosc(rr.RYCZALT_STAWKA_PKT_4_POWIAZANY, dzien)
        except PodatkiError as blad:
            if blad.kod != KOD_BRAK_REGULY:
                raise
            # Stawka dla podmiotu powiązanego nie obowiązuje przed 1.01.2027: obowiązuje wtedy zwykła stawka wyższa.
    return rr.wartosc(rr.RYCZALT_STAWKA_PKT_4_WYSOKA, dzien)


def _dywidenda(kwota: Decimal, stawka_cit: Decimal, rok: int) -> DrogaWyplaty:
    cit = kwota * stawka_cit
    pit = (kwota - cit) * _stawka_dywidendy(rok)
    return DrogaWyplaty(
        "dywidenda",
        "Dywidenda",
        cit=cit,
        pit=pit,
        skladka_zdrowotna=_ZERO,
        spoleczne=_ZERO,
        na_reke=_zloty(kwota - cit - pit),
        zalozenie=ZALOZENIE_DYWIDENDA,
    )


def _powolanie_wiersz(kwota: Decimal, rok: int, inne: Decimal) -> DrogaWyplaty:
    skladka, pit = _powolanie(kwota, rok, inne)
    return DrogaWyplaty(
        "powolanie",
        "Pensja z powołania",
        cit=_ZERO,
        pit=pit,
        skladka_zdrowotna=skladka,
        spoleczne=_ZERO,
        na_reke=_zloty(kwota - skladka - pit),
        zalozenie=ZALOZENIE_POWOLANIE,
    )


def _mieszanka(kwota: Decimal, stawka_cit: Decimal, rok: int, inne: Decimal) -> DrogaWyplaty:
    """Pensja z powołania do progu skali, reszta zysku jako dywidenda z CIT spółki."""
    pensja = min(kwota, max(_ZERO, rr.wartosc(rr.PIT_SKALA_PROG, date(rok, 1, 1)) - inne + _koszt_roczny(rok)))
    skladka, pit_pensji = _powolanie(pensja, rok, inne)
    reszta = kwota - pensja
    cit = reszta * stawka_cit
    pit_dywidendy = (reszta - cit) * _stawka_dywidendy(rok)
    netto = (pensja - skladka - pit_pensji) + (reszta - cit - pit_dywidendy)
    return DrogaWyplaty(
        "mieszanka",
        "Pensja do progu i dywidenda",
        cit=cit,
        pit=pit_pensji + pit_dywidendy,
        skladka_zdrowotna=skladka,
        spoleczne=_ZERO,
        na_reke=_zloty(netto),
        zalozenie=ZALOZENIE_MIESZANKA,
    )


def _najem(kwota: Decimal, rok: int, podmiot_powiazany: bool) -> DrogaWyplaty:
    dzien = date(rok, 1, 1)
    prog = rr.wartosc(rr.RYCZALT_PROG_PKT_4, dzien)
    niska = rr.wartosc(rr.RYCZALT_STAWKA_PKT_4_NISKA, dzien)
    wysoka = _najem_powyzej_progu(rok, podmiot_powiazany)
    pit = min(kwota, prog) * niska + max(kwota - prog, _ZERO) * wysoka
    return DrogaWyplaty(
        "najem",
        "Najem od spółki",
        cit=_ZERO,
        pit=pit,
        skladka_zdrowotna=_ZERO,
        spoleczne=_ZERO,
        na_reke=_zloty(kwota - pit),
        zalozenie=ZALOZENIE_NAJEM,
    )


def _faktura_jdg(
    kwota: Decimal,
    rok: int,
    stawka: Decimal | None,
    skladka_ustalona: bool | None,
    spoleczne: Decimal,
    fundusz_pracy: Decimal,
) -> DrogaWyplaty:
    """Faktura z JDG na ryczałcie: składki zależą od tego, czy JDG płaci je już z innych klientów."""
    nazwa = "Faktura z JDG na ryczałcie"
    if stawka is None:
        return _brak("faktura_jdg", nazwa, ZALOZENIE_FAKTURA, POWOD_BRAK_STAWKI)
    if skladka_ustalona is None:
        return _brak("faktura_jdg", nazwa, ZALOZENIE_FAKTURA, POWOD_BRAK_ODPOWIEDZI_O_SKLADKACH)
    if skladka_ustalona:
        podatek = kwota * stawka
        return DrogaWyplaty(
            "faktura_jdg",
            nazwa,
            cit=_ZERO,
            pit=podatek,
            skladka_zdrowotna=_ZERO,
            spoleczne=_ZERO,
            na_reke=_zloty(kwota - podatek),
            zalozenie=ZALOZENIE_FAKTURA,
        )
    podstawa_skladki = kwota - (spoleczne - fundusz_pracy)
    try:
        zdrowotna = 12 * podatki_ryczalt.skladka_zdrowotna_ryczalt_miesieczna(rok, podstawa_skladki)
    except PodatkiError as blad:
        if blad.kod != KOD_BRAK_REGULY:
            raise
        return _brak(
            "faktura_jdg",
            nazwa,
            ZALOZENIE_FAKTURA,
            f"Program nie zna jeszcze składki zdrowotnej na {rok}.",
        )
    udzial = rr.wartosc(rr.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, date(rok, 1, 1))
    podstawa = kwota - zdrowotna * udzial - (spoleczne - fundusz_pracy)
    podatek = max(stawka * podstawa, _ZERO)
    return DrogaWyplaty(
        "faktura_jdg",
        nazwa,
        cit=_ZERO,
        pit=podatek,
        skladka_zdrowotna=zdrowotna,
        spoleczne=spoleczne,
        na_reke=_zloty(kwota - podatek - spoleczne - zdrowotna),
        zalozenie=ZALOZENIE_FAKTURA,
    )


def _posortuj(drogi: list[DrogaWyplaty]) -> tuple[DrogaWyplaty, ...]:
    """Malejąco po kwocie na rękę; wiersze bez kwoty na końcu, w kolejności podanej."""
    return tuple(sorted(drogi, key=lambda droga: (droga.na_reke is None, -(droga.na_reke or _ZERO))))


def _sprawdz_zysk(kwota: Decimal, estonski_cit: bool) -> None:
    if estonski_cit:
        raise PodatkiError(TEKST_ESTONSKI, kod=KOD_ESTONSKI)
    if kwota <= 0:
        raise NieprawidloweDaneError(TEKST_BRAK_ZYSKU, kod=KOD_BRAK_ZYSKU)


def pelny_zus_roczny(rok: int) -> PelnyZus:
    """Pełny ZUS spółki za rok: emerytalna, rentowa, wypadkowa i Fundusz Pracy (z FS), bez chorobowego.

    Podstawa to dolna granica pełnego ZUS z `skladki_spoleczne`. Każda składka liczona jest do grosza,
    a FP i FS jedną kwotą sumy stóp, jak w składkach płatnika. Wypadkowa to ta sama stopa co przy płatniku
    do dziewięciu ubezpieczonych."""
    dzien = date(rok, 1, 1)
    podstawa = skladki_spoleczne.dolna_granica_pelnego_zus(dzien)
    emerytalna = _grosz(podstawa * rr.wartosc(rr.ZUS_STAWKA_EMERYTALNA, dzien))
    rentowa = _grosz(podstawa * rr.wartosc(rr.ZUS_STAWKA_RENTOWA, dzien))
    wypadkowa = _grosz(podstawa * skladki_spoleczne.stopa_wypadkowa_do_dziewieciu(dzien))
    fundusz = _grosz(podstawa * (rr.wartosc(rr.FP_STAWKA, dzien) + rr.wartosc(rr.FS_STAWKA, dzien)))
    miesiac = emerytalna + rentowa + wypadkowa + fundusz
    return PelnyZus(spoleczne=12 * miesiac, fundusz_pracy=12 * fundusz)


def drogi_wyplaty(
    *,
    kwota: Decimal,
    stawka_cit: Decimal,
    rok: int,
    inne_dochody_skala: Decimal | None = None,
    stawka_ryczaltu_jdg: Decimal | None = None,
    skladka_jdg_ustalona: bool | None = None,
    spoleczne_jdg: Decimal = _ZERO,
    fundusz_pracy_jdg: Decimal = _ZERO,
    podmiot_powiazany: bool = True,
    estonski_cit: bool = False,
) -> tuple[DrogaWyplaty, ...]:
    """Drogi wypłaty zysku spółki z o.o. na zwykłym CIT, malejąco po kwocie na rękę.

    `kwota` to zysk przed wypłatą i przed CIT. `inne_dochody_skala` to dochody na skali poza tą spółką; `None`
    zostawia puste powołanie i mieszankę z powodem. `skladka_jdg_ustalona` mówi, czy JDG płaci składki z innych
    klientów (`True` daje składki 0, `False` liczy składki od przychodu), a `None` to brak odpowiedzi.
    `spoleczne_jdg` to pełna suma składek społecznych JDG razem z Funduszem Pracy, `fundusz_pracy_jdg` to jego część.
    Estoński CIT i zysk niedodatni to odmowa całości."""
    _sprawdz_zysk(kwota, estonski_cit)
    _wymagaj_stawki_cit(stawka_cit, rok)

    drogi: list[DrogaWyplaty] = [_dywidenda(kwota, stawka_cit, rok)]
    if inne_dochody_skala is None:
        drogi.append(_brak("powolanie", "Pensja z powołania", ZALOZENIE_POWOLANIE, POWOD_BRAK_INNYCH_DOCHODOW))
        drogi.append(_brak("mieszanka", "Pensja do progu i dywidenda", ZALOZENIE_MIESZANKA, POWOD_BRAK_INNYCH_DOCHODOW))
    else:
        drogi.append(_powolanie_wiersz(kwota, rok, inne_dochody_skala))
        drogi.append(_mieszanka(kwota, stawka_cit, rok, inne_dochody_skala))
    drogi.append(_najem(kwota, rok, podmiot_powiazany))
    drogi.append(
        _faktura_jdg(kwota, rok, stawka_ryczaltu_jdg, skladka_jdg_ustalona, spoleczne_jdg, fundusz_pracy_jdg)
    )
    return _posortuj(drogi)


def porownanie_spolki(
    *,
    zysk: Decimal,
    ksiegowosc_spolki: Decimal,
    stawka_cit: Decimal,
    spoleczne: Decimal,
    fundusz_pracy: Decimal,
    zdrowotna_wspolnika: Decimal | None,
    rok: int,
) -> tuple[DrogaWyplaty, ...]:
    """Porównanie spółki z dwoma wspólnikami i z jedynym wspólnikiem, malejąco po kwocie na rękę.

    Y to zysk minus księgowość spółki. Dwóch wspólników każdy bierze pensję z powołania min(Y / 2; próg),
    a reszta idzie dywidendą. Jedyny wspólnik bierze pensję B = min(Y; próg + składki społeczne bez FP),
    od której odejmuje składki społeczne i składkę zdrowotną wspólnika za rok. `zdrowotna_wspolnika` to `None`
    daje pusty wiersz jedynego wspólnika z powodem; wiersz dwóch wspólników liczy się dalej."""
    y = zysk - ksiegowosc_spolki
    if y <= 0:
        raise NieprawidloweDaneError(TEKST_BRAK_ZYSKU, kod=KOD_BRAK_ZYSKU)
    _wymagaj_stawki_cit(stawka_cit, rok)
    stawka_dyw = _stawka_dywidendy(rok)

    pensja = min(y / 2, _prog_pensji(rok))
    skladka_dwoch, pit_dwoch = _powolanie(pensja, rok, _ZERO)
    reszta_dwoch = y - 2 * pensja
    cit_dwoch = reszta_dwoch * stawka_cit
    pit_dywidendy_dwoch = (reszta_dwoch - cit_dwoch) * stawka_dyw
    netto_dwoch = 2 * (pensja - skladka_dwoch - pit_dwoch) + (reszta_dwoch - cit_dwoch - pit_dywidendy_dwoch)
    wiersz_dwoch = DrogaWyplaty(
        "dwoch_wspolnikow",
        "Dwóch wspólników: pensje z powołania",
        cit=cit_dwoch,
        pit=2 * pit_dwoch + pit_dywidendy_dwoch,
        skladka_zdrowotna=2 * skladka_dwoch,
        spoleczne=_ZERO,
        na_reke=_zloty(netto_dwoch),
        zalozenie=ZALOZENIE_DWOCH_WSPOLNIKOW,
    )

    spoleczne_bez_fp = spoleczne - fundusz_pracy
    if zdrowotna_wspolnika is None:
        wiersz_jedyny = _brak(
            "jedyny_wspolnik",
            "Jedyny wspólnik: pensja i dywidenda",
            ZALOZENIE_JEDYNEGO_WSPOLNIKA,
            f"Program nie zna jeszcze składki zdrowotnej na {rok}.",
        )
    else:
        b = min(y, _prog_pensji(rok) + spoleczne_bez_fp)
        skladka = b * _stawka_zdrowotnej(rok)
        koszt = min(_koszt_roczny(rok), b)
        pit = _pit_z_danina(b - koszt - spoleczne_bez_fp, rok)
        reszta = y - b
        cit = reszta * stawka_cit
        pit_dywidendy = (reszta - cit) * stawka_dyw
        netto = (b - skladka - pit) + (reszta - cit - pit_dywidendy) - spoleczne - zdrowotna_wspolnika
        wiersz_jedyny = DrogaWyplaty(
            "jedyny_wspolnik",
            "Jedyny wspólnik: pensja i dywidenda",
            cit=cit,
            pit=pit + pit_dywidendy,
            skladka_zdrowotna=skladka + zdrowotna_wspolnika,
            spoleczne=spoleczne,
            na_reke=_zloty(netto),
            zalozenie=ZALOZENIE_JEDYNEGO_WSPOLNIKA,
        )
    return _posortuj([wiersz_dwoch, wiersz_jedyny])

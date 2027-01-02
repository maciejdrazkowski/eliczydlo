"""Reguły ulgi na złe długi CIT (art. 18f): wynik roku i zaliczki z pozycji rozrachunków, powrotów i reszt."""

from __future__ import annotations

from dataclasses import dataclass

from eliczydlo.moduly.cit.dane_zle_dlugi import (
    DaneZlychDlugow,
    PowrotZlegoDlugu,
    PozycjaZlegoDlugu,
    ResztaZlegoDlugu,
    StronaDlugu,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_18F_1_1,
    CIT_18F_1_2,
    CIT_18F_3,
    CIT_18F_8,
    CIT_18F_10_1,
    CIT_18F_10_2,
    CIT_18F_10_3,
    CIT_18F_11,
    CIT_18F_13,
    CIT_18F_17,
    CIT_18F_18,
    CIT_25_19_1,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.zly_dlug_brak_odpowiedzi",)


@dataclass(frozen=True, slots=True)
class _Stale:
    # Liczby dni i lat z przepisów czyta się raz, bo drugi odczyt tego samego faktu wymagałby klucza `jako`.
    dni: Kwota
    lata_odliczenia: Kwota
    lata_od_faktury: Kwota


def _stale(r: Rachunek) -> _Stale:
    return _Stale(
        dni=r.przepis("cit.zle_dlugi_dni"),
        lata_odliczenia=r.przepis("cit.zle_dlugi_lata_odliczenia"),
        lata_od_faktury=r.przepis("cit.zle_dlugi_lata_od_faktury"),
    )


def _sprawdz_odpowiedzi(i: int, p: PozycjaZlegoDlugu) -> None:
    # Brak odpowiedzi to odmowa ze wskazaniem pola, program nie zgaduje, czy warunek jest spełniony.
    pola: tuple[tuple[bool | None, str], ...] = (
        (p.powiazany, "powiazany"),
        (p.postepowanie, "postepowanie"),
        (p.opodatkowana_w_polsce, "opodatkowana_w_polsce"),
    )
    for wartosc, nazwa in pola:
        if wartosc is None:
            raise Odmowa(
                kod="cit.zly_dlug_brak_odpowiedzi",
                komunikat="Brakuje odpowiedzi potrzebnej do ulgi na złe długi.",
                co_dalej="Uzupełnij wskazane pole.",
                pole=f"pozycje.{i}.{nazwa}",
            )


def _kwota_pozycji(r: Rachunek, i: int, p: PozycjaZlegoDlugu, d: DaneZlychDlugow, st: _Stale) -> Kwota:
    klucz = f"kwota.{i}"
    # Wierzyciel może zmniejszyć podstawę tylko, gdy wybrał ulgę. Bez wyboru pytań się nie zadaje.
    if p.strona is StronaDlugu.WIERZYCIEL and not p.wybrana:
        return r.zero(klucz, "Zmniejszenie podstawy", "wierzyciel nie wybrał ulgi", (CIT_25_19_1,))
    _sprawdz_odpowiedzi(i, p)
    if p.powiazany:
        return r.zero(klucz, "Kontrahent powiązany", "kontrahent jest powiązany", (CIT_18F_18,))
    if p.strona is StronaDlugu.DLUZNIK and p.postepowanie:
        return r.zero(klucz, "Postępowanie dłużnika", "dłużnik jest w postępowaniu", (CIT_18F_10_1,))
    if not p.opodatkowana_w_polsce:
        return r.zero(klucz, "Brak opodatkowania w Polsce", "wierzytelność nie jest opodatkowana w Polsce", (CIT_18F_10_3,))
    if p.strona is StronaDlugu.WIERZYCIEL and p.w_kosztach_inaczej:
        return r.zero(klucz, "Wierzytelność w kosztach inaczej", "ujęta w kosztach inaczej", (CIT_18F_13,))

    dzien_90 = r.przesun(f"dzien_90.{i}", "Dzień 90. dnia od terminu", p.termin, st.dni, (CIT_18F_1_1, CIT_18F_1_2, CIT_18F_11))
    w_poczatku = r.porownaj_dni(
        f"po_poczatku.{i}", "Dzień 90. nie wcześniej niż początek roku", dzien_90, Relacja.NIE_MNIEJSZE, d.poczatek_roku, (CIT_18F_1_1,)
    )
    przed_koncem = r.porownaj_dni(
        f"przed_koncem.{i}", "Dzień 90. nie później niż koniec okresu", dzien_90, Relacja.NIE_WIEKSZE, d.koniec_okresu, (CIT_18F_1_2,)
    )
    if not (w_poczatku and przed_koncem):
        return r.zero(klucz, "Dzień 90. poza okresem", "dzień 90. nie przypada w okresie", (CIT_18F_1_1,))

    # Dwa lata od końca roku wystawienia faktury: wierzyciel sprawdza dzień oceny, dłużnik dzień 90.
    koniec_roku = r.koniec_roku(f"koniec_roku_dokumentu.{i}", "Koniec roku wystawienia faktury", p.data_dokumentu, (CIT_18F_10_2,))
    granica = r.przesun(f"granica_dokumentu.{i}", "Granica dwóch lat od faktury", koniec_roku, st.lata_od_faktury, (CIT_18F_10_2,))
    dzien_porownania = d.dzien_oceny if p.strona is StronaDlugu.WIERZYCIEL else dzien_90
    if not r.porownaj_dni(
        f"w_granicy.{i}", "Dzień porównania nie później niż granica", dzien_porownania, Relacja.NIE_WIEKSZE, granica, (CIT_18F_10_2,)
    ):
        return r.zero(klucz, "Dokument starszy niż dwa lata", "minęły dwa lata od faktury", (CIT_18F_10_2,))

    ujeta = r.dana(f"ujeta.{i}", "Kwota ujęta", p.kwota_ujeta, Jednostka.ZL)
    nieuregulowane = r.dana(f"nieuregulowane.{i}", "Kwota nieuregulowana", p.nieuregulowane, Jednostka.ZL)
    transakcja = r.dana(f"transakcja.{i}", "Kwota transakcji", p.kwota_transakcji, Jednostka.ZL)
    surowa = r.proporcja(
        f"kwota_surowa.{i}", "Część wierzytelności w zmniejszeniu", ujeta, nieuregulowane, transakcja, (CIT_18F_17,)
    )
    return r.zaokraglij(klucz, "Kwota zmniejszenia albo zwiększenia", surowa, Zaokraglenie.GROSZ_OD_POLOWY, ())


def _powrot(r: Rachunek, j: int, p: PowrotZlegoDlugu) -> Kwota:
    klucz = f"powrot.{j}"
    skorygowano = r.dana(f"skorygowano.{j}", "Kwota odliczona w roku korekty", p.skorygowano, Jednostka.ZL)
    uregulowano = r.dana(f"uregulowano.{j}", "Część uregulowana w roku", p.uregulowano, Jednostka.ZL)
    podstawa = r.dana(f"podstawa.{j}", "Nieuregulowana podstawa korekty", p.podstawa_korekty, Jednostka.ZL)
    if p.podstawa_korekty == 0:
        return r.zero(klucz, "Powrót po zapłacie", "brak nieuregulowanej podstawy", ())
    surowa = r.proporcja(f"powrot_surowy.{j}", "Powrót przed zaokrągleniem", skorygowano, uregulowano, podstawa)
    return r.zaokraglij(klucz, "Powrót po zapłacie", surowa, Zaokraglenie.GROSZ_OD_POLOWY, ())


def _reszta(r: Rachunek, j: int, p: ResztaZlegoDlugu, d: DaneZlychDlugow, st: _Stale) -> Kwota:
    klucz = f"reszta_z_lat.{j}"
    granica = r.przesun(f"granica_reszty.{j}", "Koniec trzech lat od końca roku powstania", p.koniec_roku_powstania, st.lata_odliczenia, (CIT_18F_3,))
    if not r.porownaj_dni(f"reszta_czynna.{j}", "Reszta wciąż do odliczenia", granica, Relacja.NIE_MNIEJSZE, d.koniec_okresu, (CIT_18F_3,)):
        return r.zero(klucz, "Reszta wygasła", "minęły trzy lata od końca roku powstania", (CIT_18F_3,))
    reszta = r.dana(f"reszta.{j}", "Reszta z lat poprzednich", p.reszta, Jednostka.ZL)
    if p.strona is StronaDlugu.DLUZNIK:
        # Ustawa nie wymaga dla dłużnika braku zapłaty, więc cała reszta wchodzi do odliczenia.
        return r.suma(klucz, "Reszta dłużnika w całości", reszta, przepisy=(CIT_18F_8,))
    if p.podstawa_korekty == 0:
        return r.zero(klucz, "Reszta wierzyciela", "brak nieuregulowanej podstawy", (CIT_18F_3,))
    nieuregulowane = r.dana(f"reszta_nieuregulowane.{j}", "Nieuregulowana podstawa reszty", p.nieuregulowane, Jednostka.ZL)
    podstawa = r.dana(f"reszta_podstawa.{j}", "Podstawa korekty reszty", p.podstawa_korekty, Jednostka.ZL)
    surowa = r.proporcja(f"reszta_surowa.{j}", "Reszta przed zaokrągleniem", reszta, nieuregulowane, podstawa, (CIT_18F_3,))
    return r.zaokraglij(klucz, "Reszta wierzyciela w tym roku", surowa, Zaokraglenie.GROSZ_OD_POLOWY, ())


def _wynik(r: Rachunek, d: DaneZlychDlugow, z_latami: bool) -> Obliczenie:
    st = _stale(r)
    zmniejszenia: list[Kwota] = []
    zwiekszenia: list[Kwota] = []
    for i, p in enumerate(d.pozycje):
        kwota = _kwota_pozycji(r, i, p, d, st)
        (zmniejszenia if p.strona is StronaDlugu.WIERZYCIEL else zwiekszenia).append(kwota)
    powroty_wierzyciela: list[Kwota] = []
    powroty_dluznika: list[Kwota] = []
    for j, powrot in enumerate(d.powroty):
        kwota = _powrot(r, j, powrot)
        (powroty_wierzyciela if powrot.strona is StronaDlugu.WIERZYCIEL else powroty_dluznika).append(kwota)
    wyniki = [
        r.suma("zmniejszenie", "Zmniejszenie podstawy", *zmniejszenia),
        r.suma("zwiekszenie", "Zwiększenie podstawy", *zwiekszenia),
        r.suma("powrot_wierzyciela", "Powrót wierzyciela", *powroty_wierzyciela),
        r.suma("powrot_dluznika", "Powrót dłużnika", *powroty_dluznika),
    ]
    if z_latami:
        reszty = [_reszta(r, j, reszta, d, st) for j, reszta in enumerate(d.reszty)]
        wyniki.append(r.suma("zmniejszenie_z_lat", "Zmniejszenie z reszt z lat poprzednich", *reszty))
    return r.wynik(*wyniki)


def zle_dlugi_rok(r: Rachunek, d: DaneZlychDlugow) -> Obliczenie:
    """Wynik roku: zmniejszenie, zwiększenie, powroty i reszty z lat poprzednich, na koniec roku podatkowego."""
    return _wynik(r, d, z_latami=True)


def zle_dlugi_zaliczka(r: Rachunek, d: DaneZlychDlugow) -> Obliczenie:
    """Zaliczka: ten sam wzór narastająco od początku roku, bez reszt z lat poprzednich."""
    return _wynik(r, d, z_latami=False)


_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)

WYBOR_ZLE_DLUGI_ROK: Wybor[DaneZlychDlugow] = Wybor(
    klucz="cit.zle_dlugi_rok",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=zle_dlugi_rok, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_ZLE_DLUGI_ZALICZKA: Wybor[DaneZlychDlugow] = Wybor(
    klucz="cit.zle_dlugi_zaliczka",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=zle_dlugi_zaliczka, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneZlychDlugow], ...] = (WYBOR_ZLE_DLUGI_ROK, WYBOR_ZLE_DLUGI_ZALICZKA)

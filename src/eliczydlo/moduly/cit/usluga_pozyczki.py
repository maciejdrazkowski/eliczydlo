"""Usługa pożyczek ze wspólnikiem: zapis, wycofanie, lista i uwaga o ukrytym zysku w spółce z o.o."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import baza_pozyczki as baza
from eliczydlo.moduly.cit.dane_pozyczki import (
    DodajPozyczke,
    KierunekPozyczki,
    ListaPozyczek,
    PodgladWycofaniaPozyczki,
    PokazPozyczki,
    PozyczkaWspolnika,
    WycofajPozyczke,
    WynikPozyczki,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "cit.pozyczka_tylko_spolka",
    "cit.pozyczka_brak_wspolnika",
    "cit.pozyczka_kwota",
    "cit.pozyczka_z_przyszlosci",
    "cit.pozyczka_nieznana",
    "cit.pozyczka_brak_powodu",
)

_TABELA = "pozyczka_wspolnika"
_GROSZ = Decimal("0.01")
# Ta sama uwaga przy zapisie i w liście. Program nie zapisuje pozycji w ryczałcie sam, więc odsyła do operacji.
_UWAGA_UKRYTY_ZYSK = (
    "Ta pożyczka to ukryty zysk. Zapisz ją też w ryczałcie od dochodów spółek. "
    "Operacja: cit.estonski_ukryty_zysk (CIT art. 28m ust. 3 pkt 1)."
)


def odmowa_tylko_spolki() -> Odmowa:
    # Jedno miejsce z treścią odmowy: usługa ją rzuca, a dostępność operacji zamienia ją na opis.
    return Odmowa(
        "cit.pozyczka_tylko_spolka",
        "Ten rejestr dotyczy spółki z o.o.",
        "Pożyczkę w spółce cywilnej zapisz w czynnościach PCC.",
    )


def dodaj_pozyczke(k: Kontekst, p: DodajPozyczke) -> WynikPozyczki:
    _sprawdz_dodanie(k, p)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        pozyczka_id = baza.dodaj(k.conn, p, teraz)
        dziennik.zapisz(k, "cit.pozyczka_dodaj", _TABELA, pozyczka_id, None, p)
    pozyczka = PozyczkaWspolnika(
        id=pozyczka_id,
        kierunek=p.kierunek,
        wspolnik_nazwa=p.wspolnik_nazwa,
        data=p.data,
        kwota=p.kwota,
        oprocentowana=p.oprocentowana,
    )
    uwagi = (_UWAGA_UKRYTY_ZYSK,) if _ukryty_zysk(k, pozyczka) else ()
    return WynikPozyczki(pozyczka, uwagi)


def podglad_wycofaj_pozyczke(k: Kontekst, p: WycofajPozyczke) -> PodgladWycofaniaPozyczki:
    pozyczka = _sprawdz_wycofanie(k, p)
    return PodgladWycofaniaPozyczki(
        skutki=("Pożyczka zniknie z listy i z sum.", "Zapis pożyczki zostaje w dzienniku."),
        wspolnik_nazwa=pozyczka.wspolnik_nazwa,
        data=pozyczka.data,
        kwota=pozyczka.kwota,
    )


def wycofaj_pozyczke(k: Kontekst, p: WycofajPozyczke) -> PozyczkaWspolnika:
    pozyczka = _sprawdz_wycofanie(k, p)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        baza.wycofaj(k.conn, pozyczka.id, p.powod, teraz)
        dziennik.zapisz(k, "cit.pozyczka_wycofaj", _TABELA, pozyczka.id, pozyczka, None, powod=p.powod)
    return pozyczka


def lista_pozyczek(k: Kontekst, p: PokazPozyczki) -> ListaPozyczek:
    _sprawdz_spolke(k, p.na_dzien)
    wiersze = baza.czynne(k.conn, p.na_dzien)
    razem_od = sum(
        (w.kwota for w in wiersze if w.kierunek is KierunekPozyczki.OD_WSPOLNIKA),
        Decimal("0"),
    )
    razem_dla = sum(
        (w.kwota for w in wiersze if w.kierunek is KierunekPozyczki.DLA_WSPOLNIKA),
        Decimal("0"),
    )
    uwagi = (_UWAGA_UKRYTY_ZYSK,) if any(_ukryty_zysk(k, w) for w in wiersze) else ()
    return ListaPozyczek(wiersze, uwagi, razem_od, razem_dla)


def pozyczki_wspolnika(k: Kontekst, dzien: date) -> tuple[PozyczkaWspolnika, ...]:
    # Doradca pyta o pożyczki już zapisane, więc forma firmy nie jest tu sprawdzana: bez spółki wierszy nie ma.
    return baza.czynne(k.conn, dzien)


def _sprawdz_spolke(k: Kontekst, dzien: date) -> None:
    if k.firma.na_dzien(dzien).forma is not Forma.SPOLKA_ZOO:
        raise odmowa_tylko_spolki()


def _sprawdz_dodanie(k: Kontekst, p: DodajPozyczke) -> None:
    _sprawdz_spolke(k, p.data)
    if not p.wspolnik_nazwa.strip():
        raise Odmowa(
            "cit.pozyczka_brak_wspolnika",
            "Nie podano wspólnika.",
            "Wpisz imię i nazwisko albo nazwę.",
            pole="wspolnik_nazwa",
        )
    if p.kwota <= 0 or p.kwota != p.kwota.quantize(_GROSZ):
        raise Odmowa(
            "cit.pozyczka_kwota",
            "Kwota musi być większa od zera i mieć pełne grosze.",
            "Popraw kwotę.",
            pole="kwota",
        )
    if p.data > k.zegar.dzis():
        raise Odmowa(
            "cit.pozyczka_z_przyszlosci",
            "Ta data jeszcze nie nastąpiła.",
            "Wpisz dzień zawarcia umowy.",
            pole="data",
        )


def _sprawdz_wycofanie(k: Kontekst, p: WycofajPozyczke) -> PozyczkaWspolnika:
    _sprawdz_spolke(k, k.zegar.dzis())
    pozyczka = baza.wczytaj_czynna(k.conn, p.id)
    if pozyczka is None:
        raise Odmowa(
            "cit.pozyczka_nieznana",
            "Nie ma czynnej pożyczki o tym numerze.",
            "Wybierz pożyczkę z listy.",
            pole="id",
        )
    if not p.powod.strip():
        raise Odmowa("cit.pozyczka_brak_powodu", "Nie podano powodu.", "Wpisz jedno zdanie.", pole="powod")
    return pozyczka


def _ukryty_zysk(k: Kontekst, pozyczka: PozyczkaWspolnika) -> bool:
    # Ukryty zysk dotyczy pożyczki dla wspólnika w spółce na ryczałcie od dochodów spółek, według cech z dnia pożyczki.
    if pozyczka.kierunek is not KierunekPozyczki.DLA_WSPOLNIKA:
        return False
    return k.firma.na_dzien(pozyczka.data).opodatkowanie is Opodatkowanie.CIT_ESTONSKI

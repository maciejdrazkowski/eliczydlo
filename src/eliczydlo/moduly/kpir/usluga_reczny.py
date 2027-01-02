"""Usługa ręcznego wpisu KPiR: wpis z dowodem wewnętrznym, odjęcie VAT należnego od brutto i lista pracodawców.

Funkcje zapisu wymagają otwartej transakcji, którą otwiera operacja. Ten plik nie importuje `usluga_obowiazek`
ani `vat`: VAT woła `kpir`, więc import w drugą stronę zamknąłby pętlę.
"""

from __future__ import annotations

import re
from datetime import date

from eliczydlo.moduly.kpir import usluga_wpis
from eliczydlo.moduly.kpir.dane_reczny import OdejmijVatNalezny, UstawPracodawcow, WpisReczny
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    RodzajDowodu,
    WynikWpisu,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.silnik.firma import Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "kpir.brak_kodu_dowodu",
    "kpir.zbycie_osobno",
    "kpir.skladki_zla_kolumna",
    "kpir.natura_zla_kolumna",
    "kpir.pracodawca_bez_potwierdzenia",
    "kpir.zly_nip",
    "kpir.vat_nalezny_ujemny",
    "kpir.vat_zwolniony",
    "kpir.brak_liniowego",
)

KLUCZ_DOWODU_WEWNETRZNEGO = "kpir.dowod_wewnetrzny_wydatki"
KLUCZ_NIP_PRACODAWCOW = "kpir.nip_pracodawcow"

# Odmowy w postaci krotek (kod, komunikat, co dalej). Operacja dostępności i usługa biorą je stąd samo.
ODMOWA_VAT_ZWOLNIONY: tuple[str, str, str] = (
    "kpir.vat_zwolniony",
    "Firma zwolniona z VAT nie odlicza VAT należnego od brutto w księdze.",
    "Zapisz przychód w pełnej kwocie, bez odejmowania VAT.",
)
ODMOWA_BRAK_LINIOWEGO: tuple[str, str, str] = (
    "kpir.brak_liniowego",
    "Lista pracodawców dotyczy tylko podatku liniowego.",
    "Sprawdź formę opodatkowania właściciela i wspólników.",
)

KOLUMNY_WYDATKU = frozenset(
    {
        KolumnaKpir.ZAKUP_TOWAROW,
        KolumnaKpir.KOSZTY_UBOCZNE,
        KolumnaKpir.WYNAGRODZENIA,
        KolumnaKpir.POZOSTALE_WYDATKI,
        KolumnaKpir.BADANIA_ROZWOJ,
    }
)
KOLUMNY_PRZYCHODU = frozenset({KolumnaKpir.SPRZEDAZ, KolumnaKpir.POZOSTALE_PRZYCHODY})
# Składki właściciela księguje się tylko w pozostałych wydatkach, bo tam są odliczane.
_SKLADKI_WLASCICIELA = frozenset(
    {OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA, OznaczenieWpisu.SKLADKA_ZDROWOTNA_WLASCICIELA}
)
_NIP = re.compile(r"[0-9]{10}")


def czy_liniowy(k: Kontekst, dzien: date) -> bool:
    """Podatek liniowy właściciela albo choć jednego wspólnika spółki cywilnej na dzień."""
    if k.firma.na_dzien(dzien).opodatkowanie is Opodatkowanie.LINIOWY:
        return True
    for wspolnik in k.firma.wspolnicy:
        if not wspolnik.okno.zawiera(dzien):
            continue
        if k.firma.cechy_wspolnika(wspolnik.id, dzien).opodatkowanie is Opodatkowanie.LINIOWY:
            return True
    return False


def lista_pracodawcow(k: Kontekst, dzien: date) -> tuple[str, ...] | None:
    """Numery z listy pracodawców na dzień. `None` znaczy, że listy nie podano, a `()`, że podano pustą."""
    wartosc = usluga_zapisy.ustawienie_na(k, KLUCZ_NIP_PRACODAWCOW, dzien)
    if wartosc is None:
        return None
    return tuple(numer.strip() for numer in wartosc.split(",") if numer.strip())


def zapisz_reczny(k: Kontekst, p: WpisReczny) -> WynikWpisu:
    """Wpis ręczny w kolumnie z polecenia. Źródło to `RECZNY`, więc numer zdarzenia nie jest potrzebny."""
    _sprawdz_kolumne(p)
    uwagi = _uwagi(k, p)
    if p.kolumna in KOLUMNY_PRZYCHODU and _brak(p.numer_ksef):
        ostrzezenie_o_pracodawcy(k, p.kontrahent_identyfikator, p.data_ujecia, p.potwierdzono_pracodawce)
    wpis = ZapiszWpis(
        data_ujecia=p.data_ujecia,
        opis=p.opis,
        kwoty=(KwotaWpisu(p.kolumna, p.kwota),),
        numer_ksef=p.numer_ksef,
        numer_dowodu=p.numer_dowodu,
        kontrahent_identyfikator=p.kontrahent_identyfikator,
        kontrahent_nazwa=p.kontrahent_nazwa,
        kontrahent_adres=p.kontrahent_adres,
        w_tym_natura=p.w_tym_natura,
        opis_br=None,
        uwagi=uwagi,
        oznaczenie=p.oznaczenie,
        rodzaj_dowodu=p.rodzaj_dowodu,
        zrodlo=ZrodloWpisu.RECZNY,
        zrodlo_id=None,
    )
    return usluga_wpis.wynik_wpisu(k.conn, usluga_wpis.dopisz_wpis(k, wpis))


def ostrzezenie_o_pracodawcy(k: Kontekst, nip: str | None, dzien: date, potwierdzono: bool) -> None:
    """Odmowa, gdy przychód jest od pracodawcy z listy, firma ma podatek liniowy i użytkownik nie potwierdził.

    Brak listy i pusta lista nie odmawiają: formularz wtedy nie pyta o potwierdzenie albo pyta bez skutku.
    """
    if nip is None or potwierdzono or not czy_liniowy(k, dzien):
        return
    numery = {_nip_do_porownania(numer) for numer in lista_pracodawcow(k, dzien) or ()}
    if _nip_do_porownania(nip) in numery:
        raise Odmowa(*usluga_wpis.ODMOWA_PRACODAWCA, pole="potwierdzono_pracodawce")


def odejmij_vat_nalezny(k: Kontekst, p: OdejmijVatNalezny) -> int:
    """Wpis ujemny w sprzedaży na ostatni dzień miesiąca: VAT należny wpisany w przychodzie brutto."""
    wymagaj_aktywnej(k.conn, "kpir.odejmij_vat_nalezny")
    dzien = p.miesiac.do
    if k.firma.na_dzien(dzien).vat is not StatusVat.CZYNNY:
        raise Odmowa(*ODMOWA_VAT_ZWOLNIONY)
    if p.vat_nalezny < 0:
        raise Odmowa(
            "kpir.vat_nalezny_ujemny",
            "VAT należny nie może być ujemny.",
            "Wpisz kwotę równą zero albo większą.",
            pole="vat_nalezny",
        )
    wpis = ZapiszWpis(
        data_ujecia=dzien,
        opis=f"VAT należny od brutto za {p.miesiac.od:%m.%Y}",
        kwoty=(KwotaWpisu(KolumnaKpir.SPRZEDAZ, -p.vat_nalezny),),
        numer_ksef=None,
        numer_dowodu=None,
        kontrahent_identyfikator=None,
        kontrahent_nazwa=None,
        kontrahent_adres=None,
        w_tym_natura=None,
        opis_br=None,
        uwagi=None,
        oznaczenie=OznaczenieWpisu.ZWYKLY,
        rodzaj_dowodu=RodzajDowodu.DOWOD_WEWNETRZNY,
        zrodlo=ZrodloWpisu.VAT_OD_BRUTTO,
        # Źródło VAT od brutto ma jeden wpis na miesiąc, więc numer to rok i miesiąc w postaci RRRRMM.
        zrodlo_id=int(f"{p.miesiac.od:%Y%m}"),
    )
    return usluga_wpis.dopisz_wpis(k, wpis)


def ustaw_pracodawcow(k: Kontekst, p: UstawPracodawcow) -> int:
    """Zapisuje listę pracodawców od dnia `od`. Pusty napis zapisuje listę podaną i pustą."""
    numery = _numery_listy(p.nipy)
    return usluga_zapisy.zmien_ustawienie(k, KLUCZ_NIP_PRACODAWCOW, ",".join(numery), p.od)


def _sprawdz_kolumne(p: WpisReczny) -> None:
    if p.oznaczenie is OznaczenieWpisu.ZBYCIE_SKLADNIKA:
        raise Odmowa(
            "kpir.zbycie_osobno",
            "Sprzedaż składnika zapisuje się osobno.",
            "Użyj operacji zbycia składnika.",
            pole="oznaczenie",
        )
    if p.oznaczenie in _SKLADKI_WLASCICIELA and p.kolumna is not KolumnaKpir.POZOSTALE_WYDATKI:
        raise Odmowa(
            "kpir.skladki_zla_kolumna",
            "Składki właściciela wpisuje się w pozostałych wydatkach.",
            "Wybierz pozostałe wydatki.",
            pole="kolumna",
        )
    if p.w_tym_natura is not None and p.kolumna is not KolumnaKpir.WYNAGRODZENIA:
        raise Odmowa(
            "kpir.natura_zla_kolumna",
            "Część w naturze dotyczy tylko wynagrodzeń.",
            "Usuń kwotę albo wybierz wynagrodzenia.",
            pole="w_tym_natura",
        )


def _uwagi(k: Kontekst, p: WpisReczny) -> str | None:
    uwagi = _tekst(p.uwagi)
    wymaga_kodu = p.rodzaj_dowodu is RodzajDowodu.DOWOD_WEWNETRZNY and p.kolumna in KOLUMNY_WYDATKU
    if wymaga_kodu and p.kod_dowodu_wewnetrznego is None:
        raise _brak_kodu()
    if not wymaga_kodu and p.kod_dowodu_wewnetrznego is not None:
        raise _brak_kodu()
    if p.kod_dowodu_wewnetrznego is None:
        return uwagi
    tabela = k.przepisy.tabela(KLUCZ_DOWODU_WEWNETRZNEGO, p.data_ujecia)
    try:
        wiersz = tabela.dla_kodu(p.kod_dowodu_wewnetrznego)
    except KeyError as blad:
        # Formularz podaje tylko kody z tabeli, więc obcy kod to błąd wołającego, nie danych firmy.
        raise ValueError(f"Tabela dowodów nie ma kodu {p.kod_dowodu_wewnetrznego}. To błąd wołającego.") from blad
    dopisek = f"dowód wewnętrzny: {wiersz.nazwa}"
    return dopisek if uwagi is None else f"{uwagi}; {dopisek}"


def _brak_kodu() -> Odmowa:
    return Odmowa(
        "kpir.brak_kodu_dowodu",
        "Dowód wewnętrzny wydatku dotyczy tylko wydatków z listy.",
        "Wybierz rodzaj wydatku albo inny dowód.",
        pole="kod_dowodu_wewnetrznego",
    )


def _numery_listy(nipy: str) -> tuple[str, ...]:
    if not nipy.strip():
        return ()
    numery: list[str] = []
    for kawalek in nipy.split(","):
        numer = kawalek.strip()
        if _NIP.fullmatch(numer) is None:
            raise Odmowa(
                "kpir.zly_nip",
                f"NIP musi mieć dziesięć cyfr: {numer}.",
                "Popraw numer.",
                pole="nipy",
            )
        numery.append(numer)
    return tuple(numery)


def _nip_do_porownania(tekst: str) -> str:
    # Spacje, kreski i przedrostek PL nie zmieniają numeru, więc porównujemy same cyfry.
    return re.sub(r"[\s\-]", "", tekst).upper().removeprefix("PL")


def _brak(tekst: str | None) -> bool:
    return tekst is None or not tekst.strip()


def _tekst(tekst: str | None) -> str | None:
    # Pusty napis nie jest wartością, bo brak wartości to NULL.
    if tekst is None:
        return None
    return tekst.strip() or None

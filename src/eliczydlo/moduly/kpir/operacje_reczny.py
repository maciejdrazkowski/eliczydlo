"""Operacje ręcznego wpisu KPiR: wpis, odjęcie VAT należnego i lista pracodawców. Bez reguł i SQL."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Never

from eliczydlo.moduly.kpir import usluga_reczny, usluga_wpis
from eliczydlo.moduly.kpir.dane_reczny import OdejmijVatNalezny, UstawPracodawcow, WpisReczny
from eliczydlo.moduly.kpir.dane_wpis import KolumnaKpir, OznaczenieWpisu, RodzajDowodu, WynikWpisu
from eliczydlo.moduly.kpir.usluga_obowiazek import dostepnosc_ksiegi
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc, Stan

_NAZWY_KOLUMNY: tuple[tuple[Enum, str], ...] = (
    (KolumnaKpir.SPRZEDAZ, "Sprzedaż towarów i usług"),
    (KolumnaKpir.POZOSTALE_PRZYCHODY, "Pozostałe przychody"),
    (KolumnaKpir.ZAKUP_TOWAROW, "Zakup towarów handlowych i materiałów"),
    (KolumnaKpir.KOSZTY_UBOCZNE, "Koszty uboczne zakupu"),
    (KolumnaKpir.WYNAGRODZENIA, "Wynagrodzenia w gotówce i w naturze"),
    (KolumnaKpir.POZOSTALE_WYDATKI, "Pozostałe wydatki"),
    (KolumnaKpir.INNE, "Inne zdarzenia"),
    (KolumnaKpir.BADANIA_ROZWOJ, "Koszty badań i rozwoju"),
)
_NAZWY_OZNACZENIA: tuple[tuple[Enum, str], ...] = (
    (OznaczenieWpisu.ZWYKLY, "Nie"),
    (OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA, "Społeczne"),
    (OznaczenieWpisu.SKLADKA_ZDROWOTNA_WLASCICIELA, "Zdrowotna"),
    (OznaczenieWpisu.ZBYCIE_SKLADNIKA, "Sprzedaż składnika"),
)
_NAZWY_RODZAJU_DOWODU: tuple[tuple[Enum, str], ...] = (
    (RodzajDowodu.FAKTURA, "Faktura"),
    (RodzajDowodu.RAPORT_FISKALNY, "Raport fiskalny"),
    (RodzajDowodu.DOWOD_WEWNETRZNY, "Dowód wewnętrzny"),
    (RodzajDowodu.OPIS_DOSTAWY, "Opis dostawy"),
    (RodzajDowodu.ZMNIEJSZENIE_22P, "Zmniejszenie z art. 22p"),
    (RodzajDowodu.INNY, "Inny dowód"),
)


def _zapisz(k: Kontekst, p: WpisReczny) -> WynikWpisu:
    with transakcja(k.conn):
        return usluga_reczny.zapisz_reczny(k, p)


def _odejmij(k: Kontekst, p: OdejmijVatNalezny) -> WynikWpisu:
    with transakcja(k.conn):
        wpis_id = usluga_reczny.odejmij_vat_nalezny(k, p)
        return usluga_wpis.wynik_wpisu(k.conn, wpis_id)


def _ustaw_pracodawcow(k: Kontekst, p: UstawPracodawcow) -> int:
    with transakcja(k.conn):
        return usluga_reczny.ustaw_pracodawcow(k, p)


def _wybory_dowodu(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    tabela = k.przepisy.tabela(usluga_reczny.KLUCZ_DOWODU_WEWNETRZNEGO, dzien)
    return tuple((wiersz.kod, wiersz.nazwa) for wiersz in tabela.wiersze)


def _dostepnosc_odjecia(k: Kontekst, dzien: date) -> Dostepnosc:
    ksiega = dostepnosc_ksiegi(k, dzien)
    if ksiega.stan is not Stan.LICZY:
        return ksiega
    if k.firma.na_dzien(dzien).vat is StatusVat.CZYNNY:
        return ksiega
    return Dostepnosc(Stan.NIE_DOTYCZY, Odmowa(*usluga_reczny.ODMOWA_VAT_ZWOLNIONY).opis())


def _dostepnosc_liniowego(k: Kontekst, dzien: date) -> Dostepnosc:
    if usluga_reczny.czy_liniowy(k, dzien):
        return Dostepnosc(Stan.LICZY, None)
    return Dostepnosc(Stan.NIE_DOTYCZY, Odmowa(*usluga_reczny.ODMOWA_BRAK_LINIOWEGO).opis())


type OperacjaReczna = (
    Operacja[WpisReczny, WynikWpisu, Never, Never]
    | Operacja[OdejmijVatNalezny, WynikWpisu, Never, Never]
    | Operacja[UstawPracodawcow, int, Never, Never]
)

OPERACJE: tuple[OperacjaReczna, ...] = (
    Operacja(
        klucz="kpir.zapisz_wpis",
        nazwa="Nowy wpis KPiR",
        opis="Wpis ręczny w kolumnie księgi. Poprawa to storno i nowy wpis.",
        skutek=Skutek.ZAPIS,
        polecenie=WpisReczny,
        wykonaj=_zapisz,
        pola=(
            PoleWejscia("data_ujecia", "Dzień zdarzenia"),
            PoleWejscia("opis", "Opis zdarzenia"),
            PoleWejscia("kolumna", "Kolumna", nazwy=_NAZWY_KOLUMNY),
            PoleWejscia("kwota", "Kwota"),
            PoleWejscia("w_tym_natura", "W tym w naturze", nieobowiazkowe=True),
            PoleWejscia(
                "oznaczenie",
                "Czy to Twoje własne składki ZUS?",
                nazwy=_NAZWY_OZNACZENIA,
                podpowiedz="Odpowiedź „nie” dla zwykłego wpisu.",
            ),
            PoleWejscia("rodzaj_dowodu", "Rodzaj dowodu", nazwy=_NAZWY_RODZAJU_DOWODU),
            PoleWejscia(
                "kod_dowodu_wewnetrznego",
                "Dowód wewnętrzny wydatku",
                nieobowiazkowe=True,
                wybory=_wybory_dowodu,
            ),
            PoleWejscia("numer_ksef", "Numer KSeF", nieobowiazkowe=True),
            PoleWejscia("numer_dowodu", "Numer dowodu", nieobowiazkowe=True),
            PoleWejscia("kontrahent_identyfikator", "Identyfikator podatkowy kontrahenta", nieobowiazkowe=True),
            PoleWejscia("kontrahent_nazwa", "Nazwa kontrahenta", nieobowiazkowe=True),
            PoleWejscia("kontrahent_adres", "Adres kontrahenta", nieobowiazkowe=True),
            PoleWejscia("uwagi", "Uwagi", nieobowiazkowe=True),
            PoleWejscia("potwierdzono_pracodawce", "Potwierdzam, że nie wykonuję tych czynności dla pracodawcy"),
        ),
        wynik=WynikKarta(lambda w: f"Wpis zapisano jako pozycję {w.lp} z {w.rok}."),
        cofniecie="Wpis poprawisz stornem.",
        dzien=lambda p: p.data_ujecia,
        dostepnosc=dostepnosc_ksiegi,
        ekran="/ksiega/nowy-wpis",
    ),
    Operacja(
        klucz="kpir.odejmij_vat_nalezny",
        nazwa="Odejmij VAT należny",
        opis=(
            "VAT należny z przychodu brutto odejmuje się wpisem ujemnym w sprzedaży na ostatni dzień miesiąca. "
            "Dotyczy tylko firmy czynnej na VAT."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=OdejmijVatNalezny,
        wykonaj=_odejmij,
        pola=(
            PoleWejscia("miesiac", "Miesiąc przychodu"),
            PoleWejscia("vat_nalezny", "VAT należny w miesiącu"),
        ),
        wynik=WynikKarta(lambda w: f"Odjęcie VAT zapisano jako pozycję {w.lp} z {w.rok}."),
        cofniecie="Wpis poprawisz stornem.",
        dzien=lambda p: p.miesiac.do,
        dostepnosc=_dostepnosc_odjecia,
    ),
    Operacja(
        klucz="kpir.pracodawcy_ustaw",
        nazwa="Pracodawcy przy podatku liniowym",
        opis=(
            "NIP-y pracodawców, których przychód wymaga potwierdzenia na podatku liniowym. "
            "Pusta lista oznacza, że nie ma takich pracodawców."
        ),
        skutek=Skutek.ZAPIS,
        polecenie=UstawPracodawcow,
        wykonaj=_ustaw_pracodawcow,
        pola=(
            PoleWejscia("nipy", "NIP-y pracodawców, oddzielone przecinkami", nieobowiazkowe=True),
            PoleWejscia("od", "Obowiązuje od"),
        ),
        wynik=WynikKarta(lambda _: "Listę pracodawców zapisano."),
        cofniecie="Zapisz listę jeszcze raz.",
        dzien=lambda p: p.od,
        dostepnosc=_dostepnosc_liniowego,
    ),
)

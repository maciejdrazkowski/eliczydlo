"""Operacje końca działalności: zakończenie, podgląd końca, przywrócenie i sprzedaż po likwidacji."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_koniec
from eliczydlo.moduly.rdzen.dane_koniec import (
    CzynnoscKoncowa,
    PokazKoniec,
    PowodKonca,
    Przywroc,
    SprawdzZbycie,
    Zakoncz,
    Zakonczenie,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Nazwy,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_POWODU: Nazwy = (
    (PowodKonca.ZAPRZESTANIE, "Zaprzestanie wykonywania działalności"),
    (PowodKonca.ROZWIAZANIE_SPOLKI_CYWILNEJ, "Rozwiązanie spółki cywilnej"),
    (PowodKonca.WYKRESLENIE_Z_KRS, "Wykreślenie spółki z o.o. z KRS"),
    (PowodKonca.PRZEKSZTALCENIE, "Przekształcenie w spółkę"),
)

_NAZWY_CZYNNOSCI: Nazwy = (
    (CzynnoscKoncowa.WNIOSEK_CEIDG, "Wniosek do CEIDG"),
    (CzynnoscKoncowa.SPIS_KPIR, "Spis z natury"),
    (CzynnoscKoncowa.WYKAZ_MAJATKU, "Wykaz majątku"),
    (CzynnoscKoncowa.VAT, "VAT"),
    (CzynnoscKoncowa.ZUS, "ZUS"),
    (CzynnoscKoncowa.OSTATNIE_ROZLICZENIA, "Ostatnie rozliczenia"),
    (CzynnoscKoncowa.MIEJSCE_KSIAG, "Miejsce ksiąg"),
)

_KOLUMNY_CZYNNOSCI: tuple[KolumnaWyniku, ...] = (
    KolumnaWyniku("czynnosc", "Czynność", nazwy=_NAZWY_CZYNNOSCI),
    KolumnaWyniku("opis", "Co zrobić"),
    KolumnaWyniku("operacja", "Operacja", brak="brak"),
)

# Bez jawnego typu mypy nie wnioskuje typu operacji, których R albo P zostaje Never.
type OperacjaKonca = (
    Operacja[Zakoncz, Zakonczenie, Never, Zakonczenie]
    | Operacja[PokazKoniec, Zakonczenie, Never, Never]
    | Operacja[Przywroc, None, Never, Never]
    | Operacja[SprawdzZbycie, Obliczenie, Never, Never]
)


def _zdanie_zbycia(o: Obliczenie) -> str:
    if o.ustalenie("przychod_z_dzialalnosci").wartosc is True:
        return "Sprzedaż jest przychodem z działalności."
    return "Sprzedaż nie jest przychodem z działalności."


OPERACJE_KONCA: tuple[OperacjaKonca, ...] = (
    Operacja(
        klucz="rdzen.dzialalnosc_zakoncz",
        nazwa="Zakończ działalność",
        opis="Zapisuje koniec działalności i pokazuje czynności, które zostają po końcu.",
        skutek=Skutek.ZAPIS,
        polecenie=Zakoncz,
        wykonaj=usluga_koniec.zakoncz,
        pola=(
            PoleWejscia("dzien", "Ostatni dzień działalności"),
            PoleWejscia("powod", "Powód końca", nazwy=_NAZWY_POWODU),
        ),
        wynik=WynikLista(kolumny=_KOLUMNY_CZYNNOSCI, pusto="Nie ma czynności po końcu działalności."),
        cofniecie="Użyj polecenia: przywróć działalność.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_koniec.podglad_zakoncz,
            pytanie=lambda p: f"Zakończyć działalność z dniem {p.dzien:%d.%m.%Y}?",
            dane=(KolumnaWyniku("dzien", "Dzień końca"),),
            przycisk="Zakończ działalność",
        ),
        dzien=lambda p: p.dzien,
    ),
    Operacja(
        klucz="rdzen.koniec_pokaz",
        nazwa="Koniec działalności",
        opis="Pokazuje zapisany koniec działalności i czynności, które zostają po nim.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazKoniec,
        wykonaj=usluga_koniec.koniec_pokaz,
        pola=(),
        wynik=WynikLista(kolumny=_KOLUMNY_CZYNNOSCI, pusto="Nie ma czynności po końcu działalności."),
        menu=Menu("Firma", 40),
    ),
    Operacja(
        klucz="rdzen.dzialalnosc_przywroc",
        nazwa="Przywróć działalność",
        opis="Kasuje zapisany koniec działalności. Powód zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=Przywroc,
        wykonaj=usluga_koniec.przywroc,
        pola=(PoleWejscia("powod", "Powód przywrócenia"),),
        wynik=WynikKarta(zdanie=lambda _wynik: "Działalność jest znów prowadzona."),
        cofniecie="Zapisz zakończenie jeszcze raz.",
    ),
    Operacja(
        klucz="rdzen.zbycie_sprawdz",
        nazwa="Sprzedaż po likwidacji",
        opis="Sprawdza, czy sprzedaż składnika po likwidacji jest przychodem z działalności.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZbycie,
        wykonaj=usluga_koniec.sprawdz_zbycie,
        pola=(
            PoleWejscia("dzien_likwidacji", "Dzień likwidacji"),
            PoleWejscia("dzien_zbycia", "Dzień sprzedaży"),
            PoleWejscia("w_dzialalnosci", "Sprzedaż w wykonaniu działalności"),
        ),
        dzien=lambda p: p.dzien_zbycia,
        wynik=WynikKarta(zdanie=_zdanie_zbycia),
    ),
)

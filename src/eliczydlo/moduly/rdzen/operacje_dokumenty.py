"""Operacje dokumentów: skan z datą, przypięcie, odpięcie, wycofanie, lista części i szukanie wpisu. Bez reguł i SQL.

Ekran i menu dokumentów dokłada krok 38, więc tu są tylko deklaracje operacji.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen import usluga_dokument_szukaj, usluga_dokumenty
from eliczydlo.moduly.rdzen.dane_dokumenty import (
    CelDokumentu,
    CzescDokumentow,
    Dokument,
    DodajDokument,
    ListaDokumentow,
    ListaTrafien,
    OdepnijDokument,
    PokazDokumenty,
    PrzypnijDokument,
    RodzajDokumentu,
    SzukajWpisu,
    UstawDateDokumentu,
    WierszTrafienia,
    WycofajDokument,
    WynikDokumentu,
)
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)

_NAZWY_CELU: tuple[tuple[CelDokumentu, str], ...] = (
    (CelDokumentu.FAKTURA_SPRZEDAZY, "Faktura sprzedaży"),
    (CelDokumentu.FAKTURA_ZAKUPU, "Faktura zakupu"),
    (CelDokumentu.WYCIAG, "Pozycja wyciągu"),
    (CelDokumentu.SRODEK_TRWALY, "Środek trwały"),
    (CelDokumentu.WPLATA, "Wpłata podatku"),
    (CelDokumentu.UMOWA, "Umowa albo polisa"),
)
_NAZWY_RODZAJU: tuple[tuple[RodzajDokumentu, str], ...] = (
    (RodzajDokumentu.FAKTURA_SPRZEDAZY, "Faktura sprzedaży"),
    (RodzajDokumentu.FAKTURA_ZAKUPU, "Faktura zakupu"),
    (RodzajDokumentu.WYCIAG_BANKOWY, "Wyciąg bankowy"),
    (RodzajDokumentu.UPO, "UPO"),
    (RodzajDokumentu.INNY, "Inny dokument"),
)
_NAZWY_CZESCI: tuple[tuple[CzescDokumentow, str], ...] = (
    (CzescDokumentow.BEZ_DATY, "Bez daty"),
    (CzescDokumentow.BEZ_WPISU, "Bez wpisu"),
    (CzescDokumentow.PRZYPISANE, "Przypisane"),
)
_ROZSZERZENIA_SKANU: tuple[str, ...] = (".pdf", ".jpg", ".jpeg", ".png", ".xml")
_LIMIT_SKANU_BAJTOW = 20_000_000


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaDokumentow = (
    Operacja[PokazDokumenty, ListaDokumentow, Dokument, Never]
    | Operacja[DodajDokument, WynikDokumentu, Never, Never]
    | Operacja[UstawDateDokumentu, None, Never, Never]
    | Operacja[PrzypnijDokument, None, Never, Never]
    | Operacja[OdepnijDokument, None, Never, Never]
    | Operacja[WycofajDokument, None, Never, Never]
    | Operacja[SzukajWpisu, ListaTrafien, WierszTrafienia, Never]
)

OPERACJE_DOKUMENTOW: tuple[OperacjaDokumentow, ...] = (
    Operacja(
        klucz="rdzen.dokumenty",
        nazwa="Dokumenty",
        opis="Skany, które czekają na datę albo na wpis, i skany przypięte do wpisu.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazDokumenty,
        wykonaj=usluga_dokumenty.dokumenty,
        pola=(PoleWejscia("czesc", "Część listy", nazwy=_NAZWY_CZESCI),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("nazwa_pliku", "Plik"),
                KolumnaWyniku("rodzaj", "Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku("numer_dokumentu", "Numer"),
                KolumnaWyniku("data_dokumentu", "Data"),
                KolumnaWyniku("kwota_brutto", "Kwota brutto"),
            ),
            pusto="Nie ma dokumentów w tej części.",
        ),
    ),
    Operacja(
        klucz="rdzen.dokument_dodaj",
        nazwa="Dodaj dokument",
        opis="Zapisuje skan z numerem, NIP-em, datą i kwotą. Dokument można od razu przypiąć do wpisu.",
        skutek=Skutek.ZAPIS,
        polecenie=DodajDokument,
        wykonaj=usluga_dokumenty.dodaj_dokument,
        pola=(
            PoleWejscia(
                "plik",
                "Plik",
                "PDF, JPG, PNG albo XML, najwyżej 20 MB.",
                limit_bajtow=_LIMIT_SKANU_BAJTOW,
                rozszerzenia=_ROZSZERZENIA_SKANU,
            ),
            PoleWejscia("rodzaj", "Rodzaj dokumentu", nazwy=_NAZWY_RODZAJU),
            PoleWejscia("numer", "Numer dokumentu", nieobowiazkowe=True),
            PoleWejscia("kontrahent_nip", "NIP kontrahenta", "Dziesięć cyfr.", nieobowiazkowe=True),
            PoleWejscia("data_dokumentu", "Data dokumentu", nieobowiazkowe=True),
            PoleWejscia("kwota_brutto", "Kwota brutto", "Kwota w złotych z groszami.", nieobowiazkowe=True),
            PoleWejscia("cel", "Rodzaj wpisu", nazwy=_NAZWY_CELU, nieobowiazkowe=True),
            PoleWejscia(
                "wiersz_id",
                "Wpis",
                "Wybierz wpis z wyszukiwania. Rodzaj wpisu wypełnij razem z nim.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=lambda _wynik: "Dokument został zapisany."),
        cofniecie="Wycofaj dokument na liście.",
    ),
    Operacja(
        klucz="rdzen.dokument_data",
        nazwa="Ustaw datę dokumentu",
        opis="Zmienia datę dokumentu. Dokument przypięty do zaksięgowanego wpisu zostaje bez zmian.",
        skutek=Skutek.ZAPIS,
        polecenie=UstawDateDokumentu,
        wykonaj=usluga_dokumenty.ustaw_date,
        pola=(
            PoleWejscia("dokument_id", "Numer dokumentu"),
            PoleWejscia("data_dokumentu", "Data dokumentu"),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Data dokumentu została zapisana."),
        cofniecie="Ustaw poprzednią datę.",
    ),
    Operacja(
        klucz="rdzen.dokument_przypnij",
        nazwa="Przypnij dokument",
        opis="Przypina nieprzypięty dokument do wpisu, np. skan faktury do faktury w księgach.",
        skutek=Skutek.ZAPIS,
        polecenie=PrzypnijDokument,
        wykonaj=usluga_dokumenty.przypnij,
        pola=(
            PoleWejscia("dokument_id", "Numer dokumentu"),
            PoleWejscia("cel", "Rodzaj wpisu", nazwy=_NAZWY_CELU),
            PoleWejscia("wiersz_id", "Wpis", "Wybierz wpis z wyszukiwania."),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Dokument został przypięty."),
        cofniecie="Odepnij dokument.",
    ),
    Operacja(
        klucz="rdzen.dokument_odepnij",
        nazwa="Odepnij dokument",
        opis="Odpina dokument od wpisu. Powód zapisuje się w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=OdepnijDokument,
        wykonaj=usluga_dokumenty.odepnij,
        pola=(
            PoleWejscia("dokument_id", "Numer dokumentu"),
            PoleWejscia("powod", "Powód odpięcia", "Np. wpisano zły wpis."),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Dokument został odpięty."),
        cofniecie="Przypnij dokument jeszcze raz.",
    ),
    Operacja(
        klucz="rdzen.dokument_wycofaj",
        nazwa="Wycofaj dokument",
        opis="Wycofuje nieprzypięty dokument dodany ręcznie albo z importu. Powód zapisuje się w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajDokument,
        wykonaj=usluga_dokumenty.wycofaj,
        pola=(
            PoleWejscia("dokument_id", "Numer dokumentu"),
            PoleWejscia("powod", "Powód wycofania", "Np. zły plik."),
        ),
        wynik=WynikKarta(zdanie=lambda _nic: "Dokument został wycofany."),
        cofniecie="Dodaj ten sam plik jeszcze raz.",
    ),
    Operacja(
        klucz="rdzen.wpis_szukaj",
        nazwa="Szukaj wpisu dla dokumentu",
        opis="Szuka wpisu, do którego można przypiąć dokument, po numerze, kwocie albo dacie.",
        skutek=Skutek.ODCZYT,
        polecenie=SzukajWpisu,
        wykonaj=usluga_dokument_szukaj.wpis_szukaj,
        pola=(
            PoleWejscia("cel", "Rodzaj wpisu", nazwy=_NAZWY_CELU),
            PoleWejscia("tekst", "Numer albo tekst", nieobowiazkowe=True),
            PoleWejscia("kwota", "Kwota", "Kwota w złotych z groszami.", nieobowiazkowe=True),
            PoleWejscia("dzien", "Dzień", nieobowiazkowe=True),
            PoleWejscia("limit", "Najwyżej wyników", ukryte=True),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("numer", "Numer"),
                KolumnaWyniku("opis", "Opis"),
                KolumnaWyniku("dzien", "Dzień"),
                KolumnaWyniku("kwota", "Kwota"),
                KolumnaWyniku("zaksiegowany", "W księdze"),
            ),
            pusto="Nie ma pasujących wpisów.",
        ),
    ),
)

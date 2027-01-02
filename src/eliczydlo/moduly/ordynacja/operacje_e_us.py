"""Operacje pism automatycznych w e-US, wpłat i korekt bez odsetek, żądania JPK i potwierdzeń monitoringu. Bez reguł i SQL."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_e_us as usluga
from eliczydlo.moduly.ordynacja.dane_e_us import (
    DaneKorektyOrganu,
    DanePismaAutomatycznego,
    DaneWplatyPoAkceptacji,
    DaneZadaniaJpk,
    DokumentZadany,
    PotwierdzMonitoring,
    PotwierdzonyMonitoring,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie, Ustalenie

_NAZWY_DOKUMENTU: tuple[tuple[Enum, str], ...] = (
    (DokumentZadany.KSIEGA, "Księga"),
    (DokumentZadany.FAKTURA_KSEF, "Faktura w KSeF"),
    (DokumentZadany.FAKTURA_POZA_KSEF, "Faktura poza KSeF"),
    (DokumentZadany.DOKUMENT_MAGAZYNOWY, "Dokument magazynowy"),
)


def _data(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _ustalenie(w: Obliczenie, klucz: str) -> Ustalenie | None:
    # Ustalenie może nie wystąpić, np. uwaga przy odrzuconym piśmie, więc brak klucza nie jest błędem.
    return next((u for u in w.ustalenia if u.klucz == klucz), None)


def _data_z(w: Obliczenie, klucz: str) -> date | None:
    ustalenie = _ustalenie(w, klucz)
    if ustalenie is None:
        return None
    if not isinstance(ustalenie.wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą.")
    return ustalenie.wartosc


def _czy(w: Obliczenie, klucz: str) -> bool:
    ustalenie = _ustalenie(w, klucz)
    return ustalenie is not None and ustalenie.wartosc is True


def _zdanie_pisma(w: Obliczenie) -> str:
    uwaga = _ustalenie(w, "uwaga")
    tekst_uwagi = uwaga.wartosc if uwaga is not None and isinstance(uwaga.wartosc, str) else ""
    if not _czy(w, "zaakceptowane"):
        return tekst_uwagi or "Pismo nie zostanie złożone automatycznie."
    zlozone = _data_z(w, "zlozone_dnia")
    zdanie = f"Pismo złożono {_data(zlozone)}." if zlozone is not None else "Pismo zaakceptowane."
    # Uwaga przy zaakceptowanym piśmie dotyczy odrzucenia, które nie wstrzymało akceptacji.
    return f"{zdanie} {tekst_uwagi}" if tekst_uwagi else zdanie


def _zdanie_wplaty(w: Obliczenie) -> str:
    zdania = []
    informacja = _data_z(w, "informacja_do")
    if informacja is not None:
        zdania.append(f"Informacja o wpłacie do {_data(informacja)}.")
    zaplac_do = _data_z(w, "zaplac_do")
    if zaplac_do is not None:
        zdania.append(f"Zapłata bez odsetek do {_data(zaplac_do)}.")
    zdania.append(_zdanie_okresu(w))
    return " ".join(zdania)


def _zdanie_okresu(w: Obliczenie) -> str:
    if not _czy(w, "bez_odsetek"):
        return "Okres bez odsetek nie wystąpił."
    od = _data_z(w, "bez_odsetek_od")
    do = _data_z(w, "bez_odsetek_do")
    if od is None or do is None:
        raise ValueError("Okres bez odsetek bez dat.")
    return f"Okres bez odsetek od {_data(od)} do {_data(do)}. Odsetki policz w ordynacja.odsetki."


def _zdanie_jpk(w: Obliczenie) -> str:
    if _czy(w, "moze_zadac"):
        return "Organ może żądać dokumentu w JPK."
    return "Organ nie może żądać tego dokumentu w JPK."


def _zdanie_monitoringu(w: PotwierdzonyMonitoring) -> str:
    return f"Potwierdzono monitoring {w.identyfikator} za {w.rok}."


type OperacjaEUs = (
    Operacja[DanePismaAutomatycznego, Obliczenie, Never, Never]
    | Operacja[DaneWplatyPoAkceptacji, Obliczenie, Never, Never]
    | Operacja[DaneKorektyOrganu, Obliczenie, Never, Never]
    | Operacja[DaneZadaniaJpk, Obliczenie, Never, Never]
    | Operacja[PotwierdzMonitoring, PotwierdzonyMonitoring, Never, Never]
)

OPERACJE_E_US: tuple[OperacjaEUs, ...] = (
    Operacja(
        klucz="ordynacja.pismo_automatyczne",
        nazwa="Pismo automatyczne w e-US",
        opis="Liczy dzień złożenia pisma udostępnionego na koncie w e-Urzędzie Skarbowym i czy zostało zaakceptowane.",
        skutek=Skutek.ODCZYT,
        polecenie=DanePismaAutomatycznego,
        wykonaj=usluga.pismo_automatyczne,
        pola=(
            PoleWejscia(nazwa="termin_zlozenia", etykieta="Termin złożenia pisma"),
            PoleWejscia(nazwa="pelne_dane", etykieta="Pismo ma wszystkie dane"),
            PoleWejscia(
                nazwa="zatwierdzono", etykieta="Dzień zatwierdzenia przez podatnika",
                podpowiedz="Zostaw puste, jeżeli pismo nie zostało zatwierdzone.", nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="odrzucono", etykieta="Pismo odrzucono na koncie"),
            PoleWejscia(nazwa="zlozono_inaczej", etykieta="Pismo złożono w inny sposób"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_pisma),
    ),
    Operacja(
        klucz="ordynacja.wplata_po_akceptacji",
        nazwa="Wpłata po akceptacji pisma",
        opis="Liczy termin informacji o wpłacie i czy wpłata po automatycznej akceptacji pisma jest bez odsetek.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneWplatyPoAkceptacji,
        wykonaj=usluga.wplata_po_akceptacji,
        pola=(
            PoleWejscia(nazwa="termin_platnosci", etykieta="Termin płatności podatku"),
            PoleWejscia(
                nazwa="zaakceptowane_automatycznie",
                etykieta="Pismo zaakceptowane automatycznie, bez zatwierdzenia przez podatnika",
            ),
            PoleWejscia(
                nazwa="doreczono_informacje", etykieta="Dzień doręczenia informacji o wpłacie",
                podpowiedz="Zostaw puste, jeżeli informacja jeszcze nie przyszła.", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zaplacono", etykieta="Dzień zapłaty",
                podpowiedz="Zostaw puste, jeżeli podatek jeszcze nie został zapłacony.", nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wplaty),
    ),
    Operacja(
        klucz="ordynacja.korekta_organu",
        nazwa="Korekta organu bez odsetek",
        opis="Liczy okres bez odsetek przy korekcie pisma doręczonej przez organ albo własnej korekcie.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneKorektyOrganu,
        wykonaj=usluga.korekta_organu,
        pola=(
            PoleWejscia(nazwa="termin_platnosci", etykieta="Termin płatności podatku"),
            PoleWejscia(
                nazwa="doreczono_korekte", etykieta="Dzień doręczenia informacji o korekcie",
                podpowiedz="Zostaw puste, jeżeli korekty organu nie było.", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wlasna_korekta", etykieta="Dzień własnej korekty",
                podpowiedz="Zostaw puste, jeżeli nie składano własnej korekty.", nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="korekta_poprawia_blad_organu",
                etykieta="Korekta poprawia błąd urzędu w piśmie z e-US",
                podpowiedz="Nie, gdy podatnik sam poprawia własny błąd, np. pominięty przychód.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_okresu),
    ),
    Operacja(
        klucz="ordynacja.zadanie_jpk",
        nazwa="Żądanie JPK",
        opis="Pokazuje, czy organ może żądać dokumentu w JPK.",
        skutek=Skutek.ODCZYT,
        polecenie=DaneZadaniaJpk,
        wykonaj=usluga.zadanie_jpk,
        pola=(
            PoleWejscia(nazwa="dzien", etykieta="Dzień żądania"),
            PoleWejscia(nazwa="dokument", etykieta="Rodzaj dokumentu", nazwy=_NAZWY_DOKUMENTU),
            PoleWejscia(nazwa="prowadzone_programem", etykieta="Dokument prowadzony w tym programie"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_jpk),
    ),
    Operacja(
        klucz="ordynacja.monitoring_potwierdz",
        nazwa="Potwierdź monitoring",
        opis="Zapisuje potwierdzenie monitoringu publikacji za wskazany rok.",
        skutek=Skutek.ZAPIS,
        polecenie=PotwierdzMonitoring,
        wykonaj=usluga.potwierdz_monitoring,
        pola=(
            PoleWejscia(nazwa="identyfikator", etykieta="Identyfikator publikacji"),
            PoleWejscia(nazwa="rok", etykieta="Rok"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_monitoringu),
    ),
)
